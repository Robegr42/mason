"""Bounded, ephemeral HTTP transport jobs for existing Mason operations."""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .catalog import operation_by_id
from mason.chat_profiles import worker_environment
from .worker import guard_named_paths, guarded_path


MAX_OUTPUT_BYTES = 524_288
MAX_ACTIVE_JOBS = 2
MAX_SAVED_JOBS = 30
MAX_JOB_SECONDS = 7_200


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    raise ValueError("command parameters must be text, numbers or booleans")


def command_argv(identifier: str, values: dict[str, Any], root: Path,
                 *, database: str | None = None, project: str | None = None,
                 actor: str | None = None) -> list[str]:
    operation = operation_by_id(identifier)
    if operation["kind"] != "cli" or not operation["available"]:
        raise ValueError("CLI command is unavailable in the web adapter")
    if not isinstance(values, dict):
        raise ValueError("command values must be a JSON object")
    params = operation["params"]
    allowed = {item["name"] for item in params}
    if set(values) - allowed:
        raise ValueError("unexpected CLI parameters")
    selected = dict(values)
    for name, fallback in (("database", database), ("project", project), ("actor", actor)):
        if name in allowed and selected.get(name) in (None, "") and fallback not in (None, ""):
            selected[name] = fallback
    selected = guard_named_paths(selected, root, model_paths=identifier in ("cli:chat", "cli:merge"))
    options: list[str] = []
    arguments: list[str] = []
    for item in params:
        name = item["name"]
        value = selected.get(name)
        if value is None or value == "":
            if item["required"]:
                raise ValueError(f"required CLI parameter missing: {name}")
            continue
        if item["kind"] == "argument":
            if isinstance(value, list):
                if item["nargs"] == 1:
                    raise ValueError(f"{name} expects one value")
                arguments.extend(_text(part) for part in value)
            else:
                arguments.append(_text(value))
            continue
        long_options = [opt for opt in item["opts"] if opt.startswith("--")]
        option = long_options[0] if long_options else item["opts"][0]
        if item["is_flag"]:
            if not isinstance(value, bool):
                raise ValueError(f"{name} must be boolean")
            if value:
                options.append(option)
            elif item["secondary_opts"]:
                options.append(item["secondary_opts"][0])
            continue
        if item["multiple"]:
            if not isinstance(value, list):
                raise ValueError(f"{name} must be an array")
            for part in value:
                options.extend((option, _text(part)))
        else:
            options.extend((option, _text(value)))
    return [sys.executable, "-m", "mason.cli", *operation["path"], *options,
            *(["--"] if arguments else []), *arguments]


@dataclass(slots=True)
class Job:
    job_id: str
    operation: str
    kind: str
    created_at: float
    context: dict = field(default_factory=dict)
    status: str = "running"
    finished_at: float | None = None
    exit_code: int | None = None
    output: str = ""
    truncated: bool = False
    process: subprocess.Popen[bytes] | None = field(default=None, repr=False)

    def public(self) -> dict[str, Any]:
        return {"context": self.context, "job_id": self.job_id, "operation": self.operation, "kind": self.kind,
                "created_at": self.created_at, "finished_at": self.finished_at,
                "status": self.status, "exit_code": self.exit_code,
                "output": self.output, "truncated": self.truncated}


class JobManager:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve(strict=True)
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def _environment(self) -> dict[str, str]:
        environment = worker_environment()
        package_root = str(Path(__file__).resolve().parents[2])
        environment["PYTHONPATH"] = package_root + os.pathsep + environment.get("PYTHONPATH", "")
        environment.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                            "HF_DATASETS_OFFLINE": "1", "NO_COLOR": "1"})
        return environment

    def _prune(self) -> None:
        finished = sorted((job for job in self._jobs.values() if job.status != "running"),
                          key=lambda job: job.finished_at or job.created_at)
        for job in finished[:-MAX_SAVED_JOBS]:
            self._jobs.pop(job.job_id, None)

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(request, dict):
            raise ValueError("job request must be an object")
        if request.get("confirmed") is not True:
            raise ValueError("explicit execution confirmation is required")
        identifier = request.get("operation")
        operation = operation_by_id(identifier)
        if not operation["available"]:
            raise ValueError(operation.get("unavailable_reason") or "operation unavailable")
        values = request.get("params", {})
        if not isinstance(values, dict):
            raise ValueError("params must be an object")
        context = {key: request.get(key) or "" for key in ("database", "project", "actor")}
        if not all(isinstance(value, str) for value in context.values()):
            raise ValueError("invalid job context")
        for key in ("database", "project", "actor"):
            name = key if operation["kind"] == "cli" or key == "database" else key + "_id"
            if context[key] and values.get(name) not in (None, "", context[key]):
                raise ValueError("El contexto de la operación difiere del seleccionado.")
        database = request.get("database")
        if operation["requires_database"]:
            database = str(guarded_path(database, self.root))
        if operation["kind"] == "cli":
            argv = command_argv(identifier, values, self.root, database=database,
                                project=request.get("project"), actor=request.get("actor"))
            input_data = None
        else:
            argv = [sys.executable, "-m", "mason.web.worker"]
            names = {item["name"] for item in operation["params"]}
            if "actor_id" in names and "actor_id" not in values and request.get("actor"):
                values = {**values, "actor_id": request["actor"]}
            if "project_id" in names and "project_id" not in values and request.get("project"):
                values = {**values, "project_id": request["project"]}
            input_data = json.dumps({"operation": identifier, "params": values,
                                     "database": database, "root": str(self.root)},
                                    ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(input_data) > 1_048_576:
                raise ValueError("operation input exceeds the local size limit")
        with self._lock:
            if sum(job.status == "running" for job in self._jobs.values()) >= MAX_ACTIVE_JOBS:
                raise ValueError("too many active local jobs")
            job_id = secrets.token_urlsafe(18)
            job = Job(job_id=job_id, operation=identifier, kind=operation["kind"], context=context, created_at=time.time())
            self._jobs[job_id] = job
            self._prune()
        try:
            process = subprocess.Popen(argv, stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=self.root,
                                       env=self._environment(), close_fds=True)
            job.process = process
        except Exception:
            with self._lock:
                self._jobs.pop(job_id, None)
            raise

        with self._lock:
            cancelled_before_start = job.status == "cancelled"
        if cancelled_before_start:
            process.terminate()

        def collect() -> None:
            timed_out = False
            output = bytearray()

            def expire() -> None:
                nonlocal timed_out
                if process.poll() is None:
                    timed_out = True
                    process.kill()

            timer = threading.Timer(MAX_JOB_SECONDS, expire)
            timer.daemon = True
            timer.start()
            try:
                if input_data is not None and process.stdin is not None:
                    try:
                        process.stdin.write(input_data)
                        process.stdin.close()
                    except BrokenPipeError:
                        pass
                assert process.stdout is not None
                while chunk := process.stdout.read1(8192):
                    remaining = MAX_OUTPUT_BYTES + 1 - len(output)
                    if remaining > 0:
                        output.extend(chunk[:remaining])
                    with self._lock:
                        job.output = output[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
                        job.truncated = len(output) > MAX_OUTPUT_BYTES
                process.wait()
            except Exception:
                process.kill()
                process.wait()
            finally:
                timer.cancel()
                if process.stdout is not None:
                    process.stdout.close()
                with self._lock:
                    job.exit_code = process.returncode
                    job.finished_at = time.time()
                    if job.status == "running":
                        job.status = "timeout" if timed_out else "completed" if process.returncode == 0 else "failed"
                    job.process = None

        threading.Thread(target=collect, name=f"mason-web-job-{job_id[:6]}", daemon=True).start()
        return job.public()

    def get(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError("job not found")
            return job.public()

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [job.public() for job in sorted(self._jobs.values(), key=lambda item: item.created_at, reverse=True)]

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError("job not found")
            if job.status != "running":
                return job.public()
            job.status = "cancelled"
            process = job.process
        if process is not None:
            process.terminate()
        return self.get(job_id)

    def shutdown(self) -> None:
        with self._lock:
            processes = [job.process for job in self._jobs.values() if job.status == "running" and job.process]
        for process in processes:
            process.terminate()
