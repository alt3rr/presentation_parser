"""Run the local presentation interface with python -m src.web."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from src.catalog import cached_presentation, catalog_page, topic_terms
from src.export import to_markdown
from src.web.jobs import JobBusy, JobStore


class Handler(BaseHTTPRequestHandler):
    def send_content(self, status, content_type, body, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if filename is not None:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_content(status, "application/json; charset=utf-8", body)

    def send_markdown(self, payload):
        filename = "presentation.md" if "slides" in payload else (
            "topic-results.md" if "results" in payload else "catalog-report.md"
        )
        self.send_content(200, "text/markdown; charset=utf-8", to_markdown(payload).encode("utf-8"), filename)

    def do_GET(self):
        address = urlsplit(self.path)
        if address.path == "/api/catalog":
            query = parse_qs(address.query, keep_blank_values=True)
            try:
                offset = int(query.get("offset", ["0"])[0])
                if not 0 <= offset < 2**31:
                    raise ValueError
            except ValueError:
                self.send_json(400, {"error": "Некорректная страница каталога."})
                return
            self.send_json(200, catalog_page(offset))
        elif address.path == "/api/catalog/presentation":
            query = parse_qs(address.query)
            url = query.get("url", [""])[0]
            deck = cached_presentation(url)
            if deck is None:
                self.send_json(404, {"error": "Презентация целиком ещё не сохранена."})
            elif query.get("format") == ["markdown"]:
                self.send_markdown(deck)
            else:
                self.send_json(200, deck)
        elif self.path == "/api/jobs":
            self.send_json(200, self.server.jobs.recent())
        elif address.path.startswith("/api/jobs/"):
            job = self.server.jobs.get(address.path.removeprefix("/api/jobs/"))
            if job is None:
                self.send_json(404, {"error": "Задание не найдено."})
            elif parse_qs(address.query).get("format") == ["markdown"]:
                if job["state"] == "completed":
                    self.send_markdown(job["payload"])
                else:
                    self.send_json(409, {"error": "Отчёт ещё недоступен."})
            else:
                self.send_json(200, job)
        elif self.path == "/":
            body = Path(__file__).with_name("index.html").read_bytes()
            self.send_content(200, "text/html; charset=utf-8", body)
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path.startswith("/api/jobs/") and self.path.endswith("/retry"):
            if self.headers.get_content_type() != "application/json":
                self.send_json(415, {"error": "Ожидается JSON."})
                return
            job_id = self.path.removeprefix("/api/jobs/").removesuffix("/retry")
            try:
                new_id = self.server.jobs.retry_failed(job_id)
            except JobBusy as error:
                self.send_json(409, {"error": str(error)})
            except ValueError as error:
                self.send_json(400, {"error": str(error)})
            else:
                if new_id is None:
                    self.send_json(404, {"error": "Задание не найдено."})
                else:
                    self.send_json(202, {"id": new_id})
            return
        if self.path not in {"/api/topic", "/api/presentation", "/api/collection"}:
            self.send_error(404)
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": "Ожидается JSON."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ValueError("Недопустимый размер запроса.")
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict):
                raise ValueError("Ожидается объект JSON.")
            if self.path in {"/api/topic", "/api/collection"}:
                topic, limit = request.get("topic", ""), request.get("limit", 5)
                if not isinstance(topic, str):
                    raise ValueError("Укажи тему для поиска.")
                if type(limit) is not int or not 1 <= limit <= 20:
                    raise ValueError("Укажи число презентаций от 1 до 20.")
                topic = topic.strip()
                kind = self.path.rsplit("/", 1)[-1]
                if (kind == "topic" or topic) and not topic_terms(topic):
                    raise ValueError("Укажи тему для поиска.")
                job_id = self.server.jobs.enqueue(
                    topic or "Общий каталог",
                    {"kind": kind, "topic": topic or None, "limit": limit},
                )
            else:
                url = request.get("url")
                if not isinstance(url, str) or not url.strip():
                    raise ValueError("Укажи ссылку на презентацию.")
                save = request.get("save", False)
                if type(save) is not bool:
                    raise ValueError("Некорректный параметр сохранения.")
                job_id = self.server.jobs.enqueue(
                    url.strip(), {"kind": "presentation", "url": url.strip(), "save": save}
                )
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
        except JobBusy as error:
            self.send_json(409, {"error": str(error)})
        else:
            self.send_json(202, {"id": job_id})


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 8765), Handler) as server:
        server.jobs = JobStore()
        print("http://127.0.0.1:8765", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.jobs.stop()
