"""A fake Stealthbox API for the client's tests: the routes of docs/architecture.md on a local port,
with tasks that behave by script. What the message says picks the script:

    finish            done, with an answer and a file
    ask user          a question for the owner with a local link
    ask user remote   ... with a link that works anywhere
    ask user nolink   ... with no link
    ask caller        a question for the caller
    fail <why>        failed with that why
    cancel            cancelled
    work              never ends

Task states come from the real `stealthbox.tasks.log`, so the shapes are the product's own.
"""

from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from stealthbox.tasks import log

BASE_TIME = 1_700_000_000.0
TOKEN = "test-token-value"
LOCAL_CONSOLE = "http://127.0.0.1:8423/console"

READY_STATUS = {"ready": True, "browser": "Chrome/156", "model_key": True, "console_password": True,
                "share_url": None, "console_url": LOCAL_CONSOLE, "version": "2.0.0.dev0"}


class FakeTask:
    def __init__(self):
        self.entries: list[dict] = []
        self.message_ids: set[str] = set()
        self.conflicts = False


class FakeApi:
    def __init__(self):
        self.tasks: dict[str, FakeTask] = {}
        self.requests: list[dict] = []
        self.status = dict(READY_STATUS)
        self.share_url = "https://example.trycloudflare.com/console"
        self.refuse_share: tuple[int, str, str | None] | None = None
        self.logins = [{"site": "example.com", "username": "amy@example.com", "when": BASE_TIME}]
        self.smoke_runs_before_done = 0
        self.smoke_results = [{"site": "example.com", "reached": True, "screenshot": "/data/smoke/1/example.com.jpg",
                               "error": None}]
        self.wait_scale = 0.1             # a wait of 1 second holds 0.1 seconds, so tests stay quick
        self.break_with: tuple[int, bytes] | None = None
        self.link_requests: list[dict] = []
        self.delay_seconds = 0.0
        self.link_base = "http://127.0.0.1:8423"
        self.token = TOKEN
        self.changed = threading.Condition()
        self.clock = BASE_TIME
        self.smoke_polls = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler())
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True)

    def start(self) -> FakeApi:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # tasks ------------------------------------------------------------------------------------------

    def append(self, task_id: str, kind: str, sender: str, **fields) -> dict:
        with self.changed:
            task = self.tasks[task_id]
            self.clock += 10
            entry = {"seq": len(task.entries) + 1, "time": self.clock, "kind": kind, "from": sender, **fields}
            task.entries.append(entry)
            self.changed.notify_all()
            return entry

    def view(self, task_id: str, after: int | None) -> dict:
        task = self.tasks[task_id]
        entries = list(task.entries)
        return log.view(task_id, log.fold(entries), entries[after:] if after is not None else None)

    def seed(self, task_id: str, *steps: tuple) -> None:
        """A task with entries already in its log: (kind, sender, fields) for each."""
        self.tasks[task_id] = FakeTask()
        self.append(task_id, "created", "caller")
        for kind, sender, fields in steps:
            self.append(task_id, kind, sender, **fields)

    def add_message(self, task_id: str, message_id: str, text: str, answers: int | None) -> None:
        task = self.tasks[task_id]
        task.message_ids.add(message_id)
        fields = {"id": message_id, "text": text}
        if answers is not None:
            fields["answers"] = answers
        entry = self.append(task_id, "message", "caller", **fields)
        threading.Thread(target=self.run_script, args=(task_id, entry["seq"], text), daemon=True).start()

    def run_script(self, task_id: str, message: int, text: str) -> None:
        time.sleep(0.05)
        self.append(task_id, "started", "stealthbox", message=message)
        if text.startswith("work"):
            return
        time.sleep(0.05)
        if text.startswith("finish"):
            self.append(task_id, "result", "stealthbox", message=message, outcome="done", why=None,
                        text="The answer is 42.", files=["report.txt"], cost_usd=0.0123)
        elif text.startswith("ask user"):
            url = {"ask user remote": "https://example.trycloudflare.com/console#" + task_id,
                   "ask user nolink": None}.get(text, LOCAL_CONSOLE + "#" + task_id)
            self.append(task_id, "question", "stealthbox", message=message, text="Please sign in to the shop.",
                        url=url, cost_usd=0.01, **{"for": "user"})
        elif text.startswith("ask caller"):
            self.append(task_id, "question", "stealthbox", message=message, text="Which size do you want?",
                        url=None, cost_usd=0.01, **{"for": "caller"})
        elif text.startswith("fail "):
            self.append(task_id, "result", "stealthbox", message=message, outcome="failed", why=text.split()[1],
                        text="It did not work.", files=[], cost_usd=0.02)
        elif text.startswith("cancel"):
            self.append(task_id, "result", "stealthbox", message=message, outcome="cancelled", why=None,
                        text="Stopped.", files=[], cost_usd=0.0)

    # HTTP ---------------------------------------------------------------------------------------------

    def handler(self):
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *arguments):
                pass

            def respond(self, status: int, body: dict) -> None:
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def handle_request(self) -> None:
                url = urlparse(self.path)
                query = {name: values[0] for name, values in parse_qs(url.query).items()}
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                api.requests.append({"method": self.command, "path": url.path, "query": query, "body": body,
                                     "authorization": self.headers.get("Authorization")})
                time.sleep(api.delay_seconds)
                if api.break_with is not None:
                    status, payload = api.break_with
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                if self.headers.get("Authorization") != f"Bearer {api.token}":
                    self.respond(401, {"error": "the API token is wrong", "next": "stealthbox start"})
                    return
                status, answer = api.route(self.command, url.path, query, body)
                self.respond(status, answer)

            do_GET = do_PUT = do_POST = do_DELETE = handle_request

        return Handler

    def route(self, method: str, path: str, query: dict, body: dict | None) -> tuple[int, dict]:
        if (method, path) == ("GET", "/v1/status"):
            return 200, self.status
        if (method, path) == ("GET", "/v1/tasks"):
            return 200, {"tasks": [self.view(task_id, None) for task_id in reversed(list(self.tasks))]}
        match = re.fullmatch(r"/v1/tasks/([^/]+)(/[a-z]+)?", path)
        if match:
            return self.task_route(method, match.group(1), match.group(2), query, body)
        if (method, path) == ("POST", "/v1/links"):
            self.link_requests.append(body)
            return 200, {"url": f"{self.link_base}/link/code{len(self.link_requests)}",
                         "expires_in_seconds": 900}
        if (method, path) == ("GET", "/v1/logins"):
            return 200, {"logins": self.logins}
        match = re.fullmatch(r"/v1/logins/([^/]+)", path)
        if method == "DELETE" and match:
            self.logins = [login for login in self.logins if login["site"] != match.group(1)]
            return 200, {"ok": True}
        if (method, path) == ("POST", "/v1/share"):
            if self.refuse_share:
                status, message, next_step = self.refuse_share
                return status, {"error": message, "next": next_step}
            return 200, {"url": self.share_url}
        if (method, path) == ("DELETE", "/v1/share"):
            return 200, {"ok": True}
        if (method, path) == ("POST", "/v1/smoke"):
            self.smoke_polls = 0
            return 201, {"id": "smoke1"}
        if method == "GET" and path == "/v1/smoke/smoke1":
            self.smoke_polls += 1
            if self.smoke_polls <= self.smoke_runs_before_done:
                return 200, {"id": "smoke1", "state": "running", "results": []}
            return 200, {"id": "smoke1", "state": "done", "results": self.smoke_results}
        return 404, {"error": f"no route {method} {path}", "next": None}

    def task_route(self, method: str, task_id: str, action: str | None, query: dict, body: dict | None):
        if method == "PUT" and action is None:
            if task_id in self.tasks:
                return 200, self.view(task_id, None)
            self.tasks[task_id] = FakeTask()
            self.append(task_id, "created", "caller")
            self.add_message(task_id, "first", body["message"], None)
            return 201, self.view(task_id, None)
        if task_id not in self.tasks:
            return 404, {"error": f"there is no task {task_id}", "next": "stealthbox tasks"}
        task = self.tasks[task_id]
        if method == "GET" and action is None:
            return 200, self.wait_view(task_id, query)
        if method == "POST" and action == "/messages":
            if task.conflicts:
                return 409, {"error": "the question was already answered by the owner",
                             "next": f"stealthbox task {task_id}"}
            if body["id"] not in task.message_ids:
                self.add_message(task_id, body["id"], body["text"], body.get("answers"))
            return 200, self.view(task_id, None)
        if method == "POST" and action == "/stop":
            self.append(task_id, "stop", "caller")
            self.append(task_id, "result", "stealthbox", message=1, outcome="cancelled", why=None, text="Stopped.",
                        files=[], cost_usd=0.0)
            return 200, self.view(task_id, None)
        if method == "POST" and action == "/close":
            self.append(task_id, "closed", "caller")
            return 200, self.view(task_id, None)
        return 404, {"error": f"no route {method} {action}", "next": None}

    def wait_view(self, task_id: str, query: dict) -> dict:
        after = int(query.get("after", 0))
        seconds = min(float(query.get("wait", 0)), 25) * self.wait_scale
        deadline = time.monotonic() + seconds
        with self.changed:
            while len(self.tasks[task_id].entries) <= after:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.changed.wait(remaining)
        return self.view(task_id, after)
