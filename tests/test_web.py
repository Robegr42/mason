"""Local web transport and application boundary regressions."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from mason.web.catalog import all_operations, command_catalog, operation_by_id, repository_catalog, service_catalog
from mason.web.jobs import JobManager, command_argv
from mason.web.server import LocalWebServer
from mason.web.worker import decode, guard_named_paths, guarded_path, invoke
from tests.constitution.test_review_ux import ReviewUXBase
from tests.constitution.fixtures import PROJECT_ID


class CatalogTests(unittest.TestCase):
    def test_catalog_tracks_commands_and_services_without_raw_repository_access(self):
        operations = all_operations()
        identifiers = [item["id"] for item in operations]
        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertIn("cli:constitution/review/decide", identifiers)
        self.assertIn("service:evaluation.splits.read_split", identifiers)
        self.assertIn("service:modules.service.compose_project_modules", identifiers)
        self.assertGreaterEqual(len(command_catalog()), 45)
        self.assertGreaterEqual(len(service_catalog()), 200)
        self.assertTrue(all(not item["available"] for item in repository_catalog()))
        self.assertFalse(operation_by_id("cli:export")["available"])
        self.assertFalse(operation_by_id("cli:web")["available"])
        self.assertFalse(operation_by_id("cli:constitution/review/guide")["available"])
        with self.assertRaises(ValueError):
            operation_by_id("service:os.system")

    def test_command_paths_and_argument_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            model = root / "model"
            model.mkdir()
            argv = command_argv("cli:chat", {"model_path": "model", "prompt": "--sneaky"}, root)
            self.assertEqual(argv[-3:], ["--", str(model), "--sneaky"])
            with self.assertRaises(ValueError):
                command_argv("cli:chat", {"model_path": "absent", "prompt": "hi"}, root)
            with self.assertRaises(ValueError):
                guarded_path("../outside", root)
            with self.assertRaises(ValueError):
                guard_named_paths({"nested": {"output_path": "../outside"}}, root)
            with self.assertRaises(ValueError):
                guard_named_paths({"nested": [[{"output_path": "../outside"}]]}, root)

    def test_import_does_not_load_model_runtime(self):
        process = subprocess.run([sys.executable, "-c",
            "import mason.web.server, sys; assert 'torch' not in sys.modules; "
            "assert 'transformers' not in sys.modules"], check=False, capture_output=True)
        self.assertEqual(process.returncode, 0, process.stderr.decode())

    def test_worker_only_invokes_registered_application_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            request = {"operation": "service:evaluation.metrics.compute_comparison_metrics",
                       "params": {"comparisons": []}, "root": folder}
            self.assertIsNotNone(invoke(request))
            with self.assertRaises(ValueError):
                invoke({**request, "operation": "repository:list_projects", "database": "db.sqlite"})
            with self.assertRaises(ValueError):
                invoke({**request, "operation": "service:os.system"})
            self.assertEqual(decode({"$tuple": [1, 2]}), (1, 2))


class TransportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = LocalWebServer(self.root, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def request(self, method, path, *, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=20)
        request_headers = {"Host": f"127.0.0.1:{self.server.server_port}", **(headers or {})}
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            request_headers["Content-Type"] = "application/json"
        connection.request(method, path, body=data, headers=request_headers)
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def auth(self):
        status, _, data = self.request("GET", "/api/session")
        self.assertEqual(status, 200)
        return {"X-Mason-CSRF": json.loads(data)["csrf"]}

    def test_local_binding_assets_and_catalog(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, headers, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Saltar al contenido", data)
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        for asset in ("/app.js", "/style.css"):
            status, _, data = self.request("GET", asset)
            self.assertEqual(status, 200)
            self.assertGreater(len(data), 100)
        status, _, data = self.request("GET", "/api/catalog", headers=self.auth())
        self.assertEqual(status, 200)
        self.assertGreater(len(json.loads(data)["operations"]), 300)

    def test_host_origin_csrf_and_confirmation(self):
        token = self.auth()
        self.assertEqual(self.request("GET", "/api/session", headers={"Host": "evil.test"})[0], 403)
        self.assertEqual(self.request("GET", "/api/session", headers={"Origin": "https://evil.test"})[0], 403)
        self.assertEqual(self.request("GET", "/api/catalog")[0], 403)
        self.assertEqual(self.request("POST", "/api/jobs", body={}, headers=token)[0], 403)
        headers = {**token, "Origin": self.server.origin}
        payload = {"operation": "repository:list_projects", "params": {},
                   "database": "db.sqlite", "confirmed": True}
        status, _, data = self.request("POST", "/api/jobs", body=payload, headers=headers)
        self.assertEqual(status, 400)
        self.assertFalse(json.loads(data)["ok"])
        payload["operation"] = "service:evaluation.metrics.compute_comparison_metrics"
        payload.pop("database")
        payload["confirmed"] = False
        self.assertEqual(self.request("POST", "/api/jobs", body=payload, headers=headers)[0], 400)
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=20)
        try:
            connection.putrequest("POST", "/api/jobs")
            connection.putheader("Origin", self.server.origin)
            connection.putheader("X-Mason-CSRF", token["X-Mason-CSRF"])
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", "1048577")
            connection.endheaders()
            response = connection.getresponse()
            self.assertEqual(response.status, 413)
            response.read()
        finally:
            connection.close()

    def test_service_job_finishes_outside_http_request(self):
        headers = {**self.auth(), "Origin": self.server.origin}
        payload = {"operation": "service:evaluation.metrics.compute_comparison_metrics",
                   "params": {"comparisons": []}, "confirmed": True}
        status, _, data = self.request("POST", "/api/jobs", body=payload, headers=headers)
        self.assertEqual(status, 202)
        job_id = json.loads(data)["job"]["job_id"]
        for _ in range(60):
            status, _, data = self.request("GET", f"/api/jobs/{job_id}", headers=headers)
            job = json.loads(data)["job"]
            if job["status"] != "running":
                break
            threading.Event().wait(0.1)
        self.assertEqual(status, 200)
        self.assertEqual(job["status"], "completed")
        self.assertIn('"ok": true', job["output"])


class JobBoundaryTests(unittest.TestCase):
    def test_manager_requires_confirmation_and_rejects_repository(self):
        with tempfile.TemporaryDirectory() as folder:
            manager = JobManager(Path(folder))
            with self.assertRaises(ValueError):
                manager.submit({"operation": "service:evaluation.metrics.compute_comparison_metrics", "params": {}})
            with self.assertRaises(ValueError):
                manager.submit({"operation": "repository:list_projects", "params": {},
                                "database": "db.sqlite", "confirmed": True})
            self.assertEqual(manager.list(), [])


class ReviewTransportTests(ReviewUXBase):
    def setUp(self):
        super().setUp()
        self.candidate_task()
        self.server = LocalWebServer(self.path.parent, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def get(self, path, token):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=20)
        connection.request("GET", path, headers={"X-Mason-CSRF": token})
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    def test_review_endpoint_uses_cai25_policy_and_does_not_mutate(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=20)
        connection.request("GET", "/api/session")
        response = connection.getresponse()
        token = json.loads(response.read())["csrf"]
        connection.close()
        state = self.store.get_state(PROJECT_ID)
        base = f"?database={self.path.name}&project={PROJECT_ID}&actor=reviewer"
        status, payload = self.get("/api/review" + base, token)
        self.assertEqual(status, 200)
        self.assertEqual(payload["tasks"][0]["task_id"], "task-1")
        status, payload = self.get("/api/review/task-1" + base, token)
        self.assertEqual(status, 200)
        self.assertEqual(payload["detail"]["task"]["task_id"], "task-1")
        self.assertEqual(self.store.get_state(PROJECT_ID).revision, state.revision)
        status, payload = self.get("/api/review" + base.replace("reviewer", "outsider"), token)
        self.assertEqual(status, 400)
        self.assertFalse(payload["ok"])

    def test_cli_review_list_runs_against_existing_store(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=20)
        connection.request("GET", "/api/session")
        token = json.loads(connection.getresponse().read())["csrf"]
        connection.close()
        headers = {"Origin": self.server.origin, "X-Mason-CSRF": token,
                   "Content-Type": "application/json"}
        payload = {"operation": "cli:constitution/review/list", "params": {},
                   "database": self.path.name, "project": PROJECT_ID, "actor": "reviewer",
                   "confirmed": True}
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=20)
        connection.request("POST", "/api/jobs", body=json.dumps(payload).encode(), headers=headers)
        response = connection.getresponse()
        self.assertEqual(response.status, 202)
        job_id = json.loads(response.read())["job"]["job_id"]
        connection.close()
        for _ in range(60):
            job = self.server.jobs.get(job_id)
            if job["status"] != "running":
                break
            threading.Event().wait(0.1)
        self.assertEqual(job["status"], "completed", job["output"])
        self.assertIn("task-1", job["output"])
