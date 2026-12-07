"""Persist and run local presentation jobs in submission order."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from threading import Event, Thread
from uuid import uuid4

from src.catalog import index_catalog, index_presentation, index_site, index_topics
from src.parser import parse_presentation
from src.related_reading import related_articles
from src.topic import parse_topic


MAX_PENDING = 10
MAX_ATTEMPTS = 3


class JobBusy(Exception):
    """The local queue is at capacity."""


class JobStore:
    def __init__(self, path=Path("presentation-jobs.sqlite3")):
        self.path = path
        with closing(self.connect()) as database, database:
            database.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, label TEXT NOT NULL, state TEXT NOT NULL,
                    stage TEXT, payload TEXT, request TEXT, attempts INTEGER NOT NULL DEFAULT 0
                )
            """)
            database.execute("""
                CREATE TABLE IF NOT EXISTS job_events (
                    seq INTEGER PRIMARY KEY, job_id TEXT NOT NULL, time TEXT NOT NULL, message TEXT NOT NULL
                )
            """)
            database.execute("CREATE INDEX IF NOT EXISTS job_events_by_job ON job_events(job_id, seq)")
            columns = {row["name"] for row in database.execute("PRAGMA table_info(jobs)")}
            if "request" not in columns:
                database.execute("ALTER TABLE jobs ADD COLUMN request TEXT")
            if "attempts" not in columns:
                database.execute("ALTER TABLE jobs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
            database.execute("""
                UPDATE jobs SET state = 'queued', stage = NULL
                WHERE state = 'running' AND request IS NOT NULL AND attempts < ?
            """, (MAX_ATTEMPTS,))
            database.execute("""
                UPDATE jobs SET state = 'failed', stage = NULL, payload = ?
                WHERE state = 'running'
            """, (json.dumps({"error": "Задание прервано и не может быть возобновлено."}),))

        self.wake = Event()
        self.stopping = Event()
        self.worker = Thread(target=self.run, name="presentation-worker", daemon=True)
        self.worker.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()

    def connect(self):
        database = sqlite3.connect(self.path)
        database.row_factory = sqlite3.Row
        return database

    def enqueue(self, label, request):
        job_id = uuid4().hex
        with closing(self.connect()) as database, database:
            database.execute("BEGIN IMMEDIATE")
            pending = database.execute(
                "SELECT COUNT(*) FROM jobs WHERE state IN ('queued', 'running')"
            ).fetchone()[0]
            if pending >= MAX_PENDING:
                raise JobBusy("Очередь заполнена. Дождись завершения одного из заданий.")
            database.execute(
                "INSERT INTO jobs(id, label, state, request) VALUES (?, ?, 'queued', ?)",
                (job_id, label, json.dumps(request, ensure_ascii=False)),
            )
            self.insert_event(database, job_id, "Задание добавлено в очередь.")
        self.wake.set()
        return job_id

    def retry_failed(self, job_id):
        with closing(self.connect()) as database:
            row = database.execute(
                "SELECT label, state, request FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return None
        if row["state"] != "failed" or row["request"] is None:
            raise ValueError("Это задание нельзя запустить повторно.")
        return self.enqueue(row["label"], json.loads(row["request"]))

    def claim(self):
        with closing(self.connect()) as database, database:
            database.execute("BEGIN IMMEDIATE")
            row = database.execute(
                "SELECT id, request FROM jobs WHERE state = 'queued' ORDER BY rowid LIMIT 1"
            ).fetchone()
            if row is not None:
                database.execute(
                    "UPDATE jobs SET state = 'running', stage = 'starting', attempts = attempts + 1 WHERE id = ?",
                    (row["id"],),
                )
        return row

    def run(self):
        while True:
            self.wake.clear()
            if self.stopping.is_set():
                return
            row = self.claim()
            if row is None:
                self.wake.wait()
                continue
            self.execute(row["id"], json.loads(row["request"]))

    def execute(self, job_id, request):
        def set_stage(stage):
            with closing(self.connect()) as database, database:
                database.execute("UPDATE jobs SET stage = ? WHERE id = ?", (stage, job_id))

        def log(message):
            with closing(self.connect()) as database, database:
                self.insert_event(database, job_id, message)

        log("Началась обработка задания.")
        try:
            if request["kind"] == "topic":
                payload = parse_topic(
                    request["topic"], request["limit"], progress=set_stage,
                    new_only=request.get("new_only", False), log=log,
                )
                if "results" in payload and not any("presentation" in item for item in payload["results"]):
                    log("Проверяем справочные материалы по теме.")
                    try:
                        articles = related_articles(request["topic"])
                    except (OSError, ValueError) as error:
                        log(f"Справочные материалы: {error}")
                    else:
                        if articles:
                            payload["related_articles"] = articles
                        log(f"Найдено справочных материалов: {len(articles)}.")
            elif request["kind"] == "collection":
                set_stage("collecting")
                if request.get("topics"):
                    payload = index_topics(request["topics"], request["limit"], progress=set_stage)
                else:
                    payload = index_catalog(request["limit"], request.get("topic"), skip_cached=True)
                    payload.pop("discovered", None)
            elif request["kind"] == "site":
                set_stage("collecting")
                payload = index_site(request["url"], request["limit"])
            else:
                set_stage("collecting")
                log("Проверяем ссылку и загружаем исходную презентацию.")
                payload = parse_presentation(request["url"])
                log(f"Разобрано слайдов: {len(payload['slides'])}.")
                if request.get("save"):
                    index_presentation(payload)
                    log("Презентация добавлена в локальный каталог.")
            state = "completed"
        except Exception as error:
            state = "failed"
            payload = {"error": str(error)}
        with closing(self.connect()) as database, database:
            database.execute(
                "UPDATE jobs SET state = ?, stage = NULL, payload = ? WHERE id = ?",
                (state, json.dumps(payload, ensure_ascii=False), job_id),
            )
            if state == "failed":
                self.insert_event(database, job_id, f"Задание завершилось ошибкой: {payload['error']}")
            else:
                self.insert_event(database, job_id, "Отчёт сохранён.")

    @staticmethod
    def insert_event(database, job_id, message):
        display_text = " ".join(message.split())[:600]
        database.execute("""
            INSERT INTO job_events(job_id, time, message)
            VALUES (?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), ?)
        """, (job_id, display_text))

    def get(self, job_id):
        with closing(self.connect()) as database:
            row = database.execute(
                """
                SELECT id, label, state, stage, payload,
                       state = 'failed' AND request IS NOT NULL AS retryable
                FROM jobs WHERE id = ?
                """, (job_id,)
            ).fetchone()
            if row is None:
                return None
            job = dict(row)
            events = database.execute(
                "SELECT seq, time, message FROM job_events WHERE job_id = ? ORDER BY seq", (job_id,)
            )
            job["events"] = [dict(event) for event in events]
        job["payload"] = json.loads(job["payload"]) if job["payload"] else None
        return job

    def recent(self):
        with closing(self.connect()) as database:
            rows = database.execute(
                "SELECT id, label, state FROM jobs ORDER BY rowid DESC LIMIT 10"
            )
            return [dict(row) for row in rows]
