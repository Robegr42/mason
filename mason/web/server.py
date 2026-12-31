"""Single-operator localhost HTTP adapter for Mason application services."""
from __future__ import annotations

import hmac
import json
import secrets
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .catalog import all_operations
from .conversations import Conversations
from .jobs import JobManager
from .worker import guarded_path, jsonable


MAX_BODY_BYTES = 1_048_576
_ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
           "/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
           "/style.css": ("style.css", "text/css; charset=utf-8")}
_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class LocalWebServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, root: Path, port: int = 8765) -> None:
        if not isinstance(port, int) or not 0 <= port <= 65535:
            raise ValueError("port must be between 0 and 65535")
        self.root = Path(root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("web root must be a local directory")
        self.csrf_token = secrets.token_urlsafe(32)
        self.jobs = JobManager(self.root)
        self.chats = Conversations(self.root)
        self._stopping = threading.Event()
        super().__init__(("127.0.0.1", port), LocalHandler)

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def server_close(self) -> None:
        self.chats.shutdown()
        self.jobs.shutdown()
        self._stopping.set()
        super().server_close()


class LocalHandler(BaseHTTPRequestHandler):
    server: LocalWebServer

    def log_message(self, format: str, *args: Any) -> None:
        # URL arguments and model/source output may be private. No access logs.
        return

    def _headers(self, content_type: str, length: int | None, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if length is None:
            self.close_connection = True
            self.send_header("Connection", "close")
        else:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", _CSP)
        self.end_headers()

    def _bytes(self, payload: bytes, content_type: str, status: int = 200) -> None:
        self._headers(content_type, len(payload), status)
        self.wfile.write(payload)

    def _json(self, value: Any, status: int = 200) -> None:
        data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._bytes(data, "application/json; charset=utf-8", status)

    def _error(self, status: int, code: str, message: str) -> None:
        self._json({"ok": False, "error": {"code": code, "message": message}}, status)

    def _trusted_request(self, *, mutation: bool = False, api: bool = False) -> bool:
        expected_host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != expected_host:
            self._error(403, "HOST_DENIED", "use the 127.0.0.1 local address")
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin != self.server.origin:
            self._error(403, "ORIGIN_DENIED", "cross-origin requests are not allowed")
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            self._error(403, "ORIGIN_DENIED", "cross-site requests are not allowed")
            return False
        if mutation and origin != self.server.origin:
            self._error(403, "ORIGIN_REQUIRED", "local origin is required for mutations")
            return False
        if (mutation or api) and not hmac.compare_digest(
            self.headers.get("X-Mason-CSRF", ""), self.server.csrf_token
        ):
            self._error(403, "CSRF_DENIED", "local request token is missing or invalid")
            return False
        return True

    def _read_json(self) -> Any:
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise ValueError("application/json is required")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None or not raw_length.isdecimal():
            raise ValueError("valid Content-Length is required")
        length = int(raw_length)
        if length > MAX_BODY_BYTES:
            raise OverflowError("request exceeds the local size limit")
        data = self.rfile.read(length)
        if len(data) != length:
            raise ValueError("request body is incomplete")
        return json.loads(data)

    def _database(self, query: dict[str, list[str]]) -> Path:
        name = query.get("database", [""])[0]
        return guarded_path(name, self.server.root, must_exist=True)

    def do_GET(self) -> None:
        if not self._trusted_request():
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        if path in _ASSETS:
            filename, content_type = _ASSETS[path]
            asset = Path(__file__).with_name("assets") / filename
            self._bytes(asset.read_bytes(), content_type)
            return
        if path == "/api/session":
            self._json({"ok": True, "csrf": self.server.csrf_token,
                        "root": str(self.server.root), "mode": "local_operator",
                        "origin": self.server.origin})
            return
        if not self._trusted_request(api=True):
            return
        try:
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            if path == "/api/chat/profiles":
                from mason.chat_profiles import chat_profiles
                self._json({"ok": True, "profiles": [
                    dict(name=p.name, model=p.model, destination=p.base_url)
                    for p in chat_profiles().values()]})
                return
            if path == "/api/catalog":
                self._json({"ok": True, "operations": all_operations()})
                return
            if path == "/api/jobs":
                self._json({"ok": True, "jobs": self.server.jobs.list()})
                return
            if path.startswith("/api/jobs/"):
                self._json({"ok": True, "job": self.server.jobs.get(path.removeprefix("/api/jobs/"))})
                return
            if path == "/api/overview":
                self._json({"ok": True, **self._overview(query)})
                return
            if path == "/api/review":
                self._json({"ok": True, "tasks": self._review_listing(query)})
                return
            if path.startswith("/api/review/"):
                self._json({"ok": True, "detail": self._review_detail(path, query)})
                return
            self._error(404, "NOT_FOUND", "unknown local route")
        except (ValueError, KeyError, FileNotFoundError) as exc:
            self._error(400, type(exc).__name__, str(exc)[:500])
        except Exception as exc:
            code = getattr(exc, "code", type(exc).__name__)
            self._error(400, str(getattr(code, "value", code)), str(getattr(exc, "message", exc))[:500])

    def _overview(self, query: dict[str, list[str]]) -> dict[str, Any]:
        from mason.constitution.persistence import SQLiteStore
        actor = query.get("actor", [""])[0]
        database_name = query.get("database", [""])[0]
        if not database_name:
            return {"database_exists": False, "projects": [], "note": "Selecciona una base local."}
        database = guarded_path(database_name, self.server.root)
        if not database.is_file():
            return {"database_exists": False, "projects": [], "note": "La base aún no existe."}
        if not actor:
            return {"database_exists": True, "projects": [], "note": "Selecciona un actor local."}
        projects = []
        with SQLiteStore(database) as store:
            for project in store.list_projects():
                try:
                    policy = store.get_governance_policy(project.project_id)
                    if not policy.roles_for(actor):
                        continue
                except Exception:
                    # Legacy ungoverned projects have no actor visibility rule;
                    # this navigation view keeps them hidden by default.
                    continue
                projects.append({"project": jsonable(project), "roles": list(policy.roles_for(actor))})
        return {"database_exists": True, "projects": projects,
                "note": "Los proyectos sin política local se omiten de esta vista."}

    def _review_listing(self, query: dict[str, list[str]]) -> Any:
        from mason.constitution.governance.query import review_task_listing
        from mason.constitution.persistence import SQLiteStore
        database = self._database(query)
        project = query.get("project", [""])[0]
        actor = query.get("actor", [""])[0]
        if not project or not actor:
            raise ValueError("project and actor are required")
        with SQLiteStore(database) as store:
            return review_task_listing(store, project, actor_id=actor,
                                       state=query.get("state", [None])[0] or None)

    def _review_detail(self, path: str, query: dict[str, list[str]]) -> Any:
        from mason.constitution.governance.query import review_task_detail
        from mason.constitution.persistence import SQLiteStore
        database = self._database(query)
        project = query.get("project", [""])[0]
        actor = query.get("actor", [""])[0]
        task_id = urllib.parse.unquote(path.removeprefix("/api/review/"))
        if not project or not actor or not task_id or "/" in task_id:
            raise ValueError("project, actor and task are required")
        with SQLiteStore(database) as store:
            return review_task_detail(store, project, task_id, actor_id=actor,
                                      purpose=query.get("purpose", [None])[0] or None)

    def do_POST(self) -> None:
        if not self._trusted_request(mutation=True, api=True):
            return
        parsed = urllib.parse.urlsplit(self.path)
        try:
            if parsed.path in ("/api/chat", "/api/chat/close"):
                body = self._read_json()
                if not isinstance(body, dict):
                    raise ValueError("Expected conversation object")
                if parsed.path.endswith("/close"):
                    self.server.chats.close(body.get("session_id"))
                    self._json({"ok": True})
                    return
                turn = self.server.chats.begin(body)
                self._headers("application/x-ndjson", None, 200)

                def send(event):
                    self.wfile.write((json.dumps(event) + "\n").encode())
                    self.wfile.flush()

                self.server.chats.stream(turn, send)
                return
            if parsed.path == "/api/jobs":
                request = self._read_json()
                self._json({"ok": True, "job": self.server.jobs.submit(request)}, 202)
                return
            if parsed.path.startswith("/api/jobs/") and parsed.path.endswith("/cancel"):
                job_id = parsed.path[len("/api/jobs/"):-len("/cancel")]
                self._read_json()
                self._json({"ok": True, "job": self.server.jobs.cancel(job_id)})
                return
            self._error(404, "NOT_FOUND", "unknown local route")
        except OverflowError as exc:
            self._error(413, "BODY_TOO_LARGE", str(exc))
        except (ValueError, KeyError, FileNotFoundError, json.JSONDecodeError) as exc:
            self._error(400, type(exc).__name__, str(exc)[:500])
        except Exception as exc:
            self._error(500, "LOCAL_OPERATION_ERROR", str(exc)[:500])


def serve(*, root: str | Path | None = None, port: int = 8765,
          open_browser: bool = False) -> None:
    server = LocalWebServer(Path(root) if root is not None else Path.cwd(), port=port)
    url = server.origin
    print(f"Mason web local: {url} (root={server.root})", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
