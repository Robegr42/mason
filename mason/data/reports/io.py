"""Utilidades internas para JSON canónico atómico y validación estricta."""
from __future__ import annotations

from pathlib import Path, PurePosixPath
import os
import tempfile

from mason.contracts import (ContractError, canonical_json_bytes, parse_json_object,
                             sha256_bytes)
from mason.contracts.validation import require_hash, require_id, require_token


def fail(code: str, message: str) -> None:
    raise ContractError(code, message)


def json_file_bytes(value: object) -> bytes:
    return canonical_json_bytes(value) + b"\n"


def write_bytes_atomic(path: str | Path, raw: bytes) -> str:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
        _sync_dir(target.parent)
    except BaseException:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    return sha256_bytes(raw)


def write_json_atomic(path: str | Path, value: object) -> str:
    return write_bytes_atomic(path, json_file_bytes(value))


def _sync_dir(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def read_json_object(path: str | Path) -> dict:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        fail("INVALID_MANIFEST", f"cannot read manifest: {exc}")
    try:
        return parse_json_object(raw)
    except ContractError as exc:
        fail("INVALID_MANIFEST", f"invalid JSON manifest: {exc.message}")


def require_mapping(value: object, field: str, expected: set[str]) -> dict:
    if type(value) is not dict or set(value) != expected:
        fail("INVALID_MANIFEST", f"{field} has missing or unknown fields")
    return value


def require_rel_path(value: object, field: str, *, allow_parent: bool = False) -> str:
    if type(value) is not str or not value or "\\" in value or "\x00" in value:
        fail("INVALID_MANIFEST", f"{field} must be a relative POSIX path")
    path = PurePosixPath(value)
    forbidden = {"", "."} if allow_parent else {"", ".", ".."}
    if path.is_absolute() or any(part in forbidden for part in path.parts) or str(path) != value:
        fail("INVALID_MANIFEST", f"{field} must be normalized and relative")
    if any(ord(ch) < 32 for ch in value):
        fail("INVALID_MANIFEST", f"{field} contains control characters")
    return value


def require_counts(value: object, field: str, keys: set[str]) -> dict[str, int]:
    if type(value) is not dict or set(value) != keys:
        fail("INVALID_MANIFEST", f"{field} has missing or unknown counters")
    result = {}
    for key, item in value.items():
        if type(item) is not int or item < 0:
            fail("INVALID_MANIFEST", f"{field}.{key} must be a non-negative integer")
        result[key] = item
    return result


def require_artifact_ref(value: object, field: str, *, allow_null: bool = False,
                         allow_parent: bool = False):
    if allow_null and value is None:
        return None
    data = require_mapping(value, field, {"path", "file_sha256"})
    require_rel_path(data["path"], f"{field}.path", allow_parent=allow_parent)
    require_hash(data["file_sha256"], f"{field}.file_sha256")
    return {"path": data["path"], "file_sha256": data["file_sha256"]}


def require_pipeline_identity(value: object, field: str) -> dict[str, str]:
    data = require_mapping(value, field, {"name", "version"})
    require_token(data["name"], f"{field}.name")
    require_token(data["version"], f"{field}.version")
    return {"name": data["name"], "version": data["version"]}


def require_project_run(data: dict, field: str) -> tuple[str, str]:
    project_id = require_id(data.get("project_id"), f"{field}.project_id")
    run_id = require_id(data.get("run_id"), f"{field}.run_id")
    return project_id, run_id
