from contextlib import closing, contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from src.web.jobs import JobBusy, JobStore


class JobStoreTest(unittest.TestCase):
    @contextmanager
    def open_store(self, path):
        jobs = JobStore(path)
        try:
            yield jobs
        finally:
            jobs.stop()
            jobs.worker.join(3)
            self.assertFalse(jobs.worker.is_alive())

    def wait_for_finish(self, jobs, job_id):
        deadline = monotonic() + 3
        while monotonic() < deadline:
            job = jobs.get(job_id)
            if job["state"] in {"completed", "failed"}:
                return job
            sleep(0.01)
        self.fail("Background job did not finish")

    def test_runs_in_order_and_preserves_reports_after_reopen(self):
        entered = Event()
        release = Event()

        def parse(topic, limit, *, progress, new_only, log):
            progress("collecting")
            log(f"Searching for {topic}")
            if topic == "First":
                entered.set()
                if not release.wait(3):
                    raise TimeoutError("test timed out")
            return {"topic": topic}

        with TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            with (
                patch("src.web.jobs.parse_topic", side_effect=parse) as mocked_parse,
                patch("src.web.jobs.MAX_PENDING", 2),
                self.open_store(path) as jobs,
            ):
                first = jobs.enqueue("First", {"kind": "topic", "topic": "First", "limit": 1})
                try:
                    self.assertTrue(entered.wait(3))
                    second = jobs.enqueue("Second", {"kind": "topic", "topic": "Second", "limit": 1})
                    self.assertEqual(jobs.get(first)["stage"], "collecting")
                    self.assertEqual(jobs.get(second)["state"], "queued")
                    with self.assertRaises(JobBusy):
                        jobs.enqueue("Extra", {"kind": "topic", "topic": "Extra", "limit": 1})
                finally:
                    release.set()
                self.assertEqual(self.wait_for_finish(jobs, second)["state"], "completed")
                self.assertEqual([call.args[0] for call in mocked_parse.call_args_list], ["First", "Second"])
            with self.open_store(path) as jobs:
                self.assertEqual(jobs.get(first)["payload"], {"topic": "First"})
                messages = [event["message"] for event in jobs.get(first)["events"]]
                self.assertIn("Searching for First", messages)
                self.assertEqual(messages[-1], "Отчёт сохранён.")
                self.assertEqual(jobs.recent()[0]["id"], second)

    def test_recovers_interrupted_and_waiting_jobs_after_reopen(self):
        request = json.dumps({"kind": "presentation", "url": "https://speakerdeck.com/demo/deck"})
        with TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            with self.open_store(path) as jobs:
                pass
            with closing(jobs.connect()) as database, database:
                database.executemany(
                    "INSERT INTO jobs(id, label, state, request, attempts) VALUES (?, ?, ?, ?, ?)",
                    [
                        ("interrupted", "Interrupted", "running", request, 1),
                        ("waiting", "Waiting", "queued", request, 0),
                        ("exhausted", "Exhausted", "running", request, 3),
                    ],
                )
            with (
                patch("src.web.jobs.parse_presentation", return_value={"slides": []}) as parse,
                self.open_store(path) as jobs,
            ):
                self.assertEqual(self.wait_for_finish(jobs, "interrupted")["state"], "completed")
                self.assertEqual(self.wait_for_finish(jobs, "waiting")["state"], "completed")
                self.assertEqual(jobs.get("exhausted")["state"], "failed")
                self.assertEqual(parse.call_count, 2)

    def test_saves_worker_failure(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            with (
                patch("src.web.jobs.parse_presentation", side_effect=OSError("network unavailable")),
                self.open_store(path) as jobs,
            ):
                identifier = jobs.enqueue(
                    "A deck", {"kind": "presentation", "url": "https://speakerdeck.com/demo/deck"}
                )
                job = self.wait_for_finish(jobs, identifier)
                self.assertEqual(job["state"], "failed")
                self.assertEqual(job["payload"], {"error": "network unavailable"})

    def test_retry_uses_the_same_request_and_keeps_failed_report(self):
        url = "https://speakerdeck.com/demo/deck"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            with (
                patch("src.web.jobs.parse_presentation", side_effect=[OSError("timeout"), {"slides": []}]) as parse,
                self.open_store(path) as jobs,
            ):
                failed = jobs.enqueue("A deck", {"kind": "presentation", "url": url})
                self.assertTrue(self.wait_for_finish(jobs, failed)["retryable"])
                retried = jobs.retry_failed(failed)
                self.assertNotEqual(failed, retried)
                self.assertEqual(self.wait_for_finish(jobs, retried)["state"], "completed")
                self.assertEqual(jobs.get(failed)["state"], "failed")
                self.assertEqual([call.args for call in parse.call_args_list], [(url,), (url,)])
                with self.assertRaises(ValueError):
                    jobs.retry_failed(retried)
