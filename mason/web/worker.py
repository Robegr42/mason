"""One-shot application worker for the local web transport.

The HTTP process never imports model adapters. Each request invokes one
allowlisted application operation in a separate, offline subprocess.
"""
from __future__ import annotations

import base64
import dataclasses
import enum
import importlib
import inspect
import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from .catalog import operation_by_id


MAX_REQUEST_BYTES = 1_048_576
MAX_RESULT_DEPTH = 25
_PATH_NAMES = frozenset({
    "database", "path", "root", "directory", "manifest_directory", "model_path",
    "base_model", "lora_adapter", "output_dir", "output_path", "file_path", "input_path",
    "checkpoint_path", "adapter_path", "package_path", "source_path", "target_path",
})


def guarded_path(value: str | Path, root: Path, *, must_exist: bool = False) -> Path:
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError("a local path is required")
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve(strict=False)
    if not resolved.is_relative_to(root):
        raise ValueError("path is outside the configured local root")
    if must_exist and not resolved.exists():
        raise ValueError("local path does not exist")
    return resolved


def guard_named_paths(values: dict[str, Any], root: Path, *, model_paths: bool = False) -> dict[str, Any]:
    def scan(value: Any, name: str = "", depth: int = 0) -> Any:
        if depth > MAX_RESULT_DEPTH:
            raise ValueError("JSON nesting exceeds the local limit")
        if value is None or value == "":
            return value
        if name in _PATH_NAMES or name.endswith(("_path", "_directory", "_dir")):
            if not isinstance(value, (str, Path)):
                raise ValueError(f"{name} must be a local path")
            required = model_paths and name in {"model_path", "base_model", "lora_adapter"}
            return str(guarded_path(value, root, must_exist=required))
        if isinstance(value, dict):
            return {key: scan(item, key, depth + 1) for key, item in value.items()}
        if isinstance(value, list):
            return [scan(item, "", depth + 1) for item in value]
        return value

    return scan(values)


@lru_cache(maxsize=1)
def _model_classes() -> dict[str, type]:
    """Only validation models and inert dataclasses can be constructed from JSON."""
    base = Path(__file__).resolve().parents[1]
    files = [*base.glob("contracts/*.py"), *base.glob("constitution/**/models.py"),
             base / "constitution/governance/artifacts.py",
             base / "constitution/sources/bridge.py",
             base / "constitution/inference/ports.py",
             base / "constitution/inference/budget.py",
             base / "constitution/providers/fake.py",
             base / "constitution/providers/ports.py"]
    result: dict[str, type] = {}
    for path in files:
        if not path.is_file() or path.name.startswith("_"):
            continue
        module_name = ".".join(path.relative_to(base.parent).with_suffix("").parts)
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        for name, cls in vars(module).items():
            if not inspect.isclass(cls) or cls.__module__ != module_name:
                continue
            if dataclasses.is_dataclass(cls) or (issubclass(cls, enum.Enum) and cls is not enum.Enum):
                result[f"{module_name}.{name}"] = cls
    return result


def _class(name: str) -> type:
    cls = _model_classes().get(name)
    if cls is None:
        raise ValueError("model class is not in the local data contract catalog")
    return cls


def _record(data: dict[str, Any]) -> Any:
    if not isinstance(data, dict) or not isinstance(data.get("record_type"), str):
        raise ValueError("$record needs canonical object with record_type")
    matches = [cls for cls in _model_classes().values()
               if getattr(cls, "RECORD_TYPE", None) == data["record_type"] and hasattr(cls, "from_dict")]
    if len(matches) != 1:
        raise ValueError("record type is unknown or ambiguous; use $class")
    return matches[0].from_dict(data)


class _MemoryReader:
    def __init__(self, documents: list[Any]) -> None:
        self._documents = {(doc.project_id, doc.revision.document_id, doc.revision.revision_id): doc
                           for doc in documents}

    def get_document(self, project_id: str, document_id: str, revision_id: str) -> Any:
        return self._documents.get((project_id, document_id, revision_id))


def decode(value: Any, *, depth: int = 0) -> Any:
    if depth > MAX_RESULT_DEPTH:
        raise ValueError("JSON nesting exceeds the local limit")
    if isinstance(value, list):
        return [decode(item, depth=depth + 1) for item in value]
    if not isinstance(value, dict):
        return value
    if len(value) == 1 and "$tuple" in value:
        if not isinstance(value["$tuple"], list):
            raise ValueError("$tuple requires an array")
        return tuple(decode(item, depth=depth + 1) for item in value["$tuple"])
    if len(value) == 1 and "$record" in value:
        return _record(value["$record"])
    if "$class" in value and set(value) == {"$class", "value"}:
        cls = _class(value["$class"])
        raw = value["value"]
        if issubclass(cls, enum.Enum):
            return cls(raw)
        if not isinstance(raw, dict):
            raise ValueError("$class value must be an object")
        return cls(**{key: decode(item, depth=depth + 1) for key, item in raw.items()})
    if len(value) == 1 and "$inference_config" in value:
        from mason.constitution.inference.models import InferenceConfig
        return InferenceConfig.from_dict(value["$inference_config"])
    if len(value) == 1 and "$fake_provider" in value:
        from mason.constitution.providers.fake import FakeProvider, FakeReply
        data = value["$fake_provider"]
        if not isinstance(data, dict):
            raise ValueError("$fake_provider needs an object")
        options = {key: data[key] for key in ("provider_id", "model_id", "model_revision") if key in data}
        if "reply" in data:
            options["default_reply"] = FakeReply(text=str(data["reply"]))
        if "script" in data:
            if not isinstance(data["script"], list):
                raise ValueError("fake provider script must be an array")
            options["script"] = tuple(FakeReply(text=str(item)) for item in data["script"])
        return FakeProvider(**options)
    if len(value) == 1 and "$fake_target" in value:
        from mason.constitution.inference.ports import FakeTargetModel, FakeTargetReply
        data = value["$fake_target"]
        if not isinstance(data, dict):
            raise ValueError("$fake_target needs an object")
        options = {key: data[key] for key in ("provider_id", "model_id", "model_revision", "latency_ms") if key in data}
        if "reply" in data:
            options["default_reply"] = FakeTargetReply(text=str(data["reply"]))
        if "script" in data:
            if not isinstance(data["script"], list):
                raise ValueError("fake target script must be an array")
            options["script"] = tuple(FakeTargetReply(text=str(item)) for item in data["script"])
        return FakeTargetModel(**options)
    if len(value) == 1 and "$token_counter" in value:
        from mason.constitution.inference.budget import ByteUpperBoundTokenCounter, HeuristicTokenCounter
        data = value["$token_counter"]
        if data == "heuristic":
            return HeuristicTokenCounter()
        if data == "byte_upper_bound":
            return ByteUpperBoundTokenCounter()
        raise ValueError("unknown token counter")
    if len(value) == 1 and "$reader" in value:
        raw = value["$reader"]
        if not isinstance(raw, list):
            raise ValueError("$reader requires an array of CuratedDocument records")
        return _MemoryReader([decode(item, depth=depth + 1) for item in raw])
    return {key: decode(item, depth=depth + 1) for key, item in value.items()}


def jsonable(value: Any, *, depth: int = 0) -> Any:
    if depth > MAX_RESULT_DEPTH:
        return "[result nesting truncated]"
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, bytes):
        return {"base64": base64.b64encode(value).decode("ascii"), "size": len(value)}
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return jsonable(value.to_dict(), depth=depth + 1)
    if dataclasses.is_dataclass(value):
        return {field.name: jsonable(getattr(value, field.name), depth=depth + 1)
                for field in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(key): jsonable(item, depth=depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(item, depth=depth + 1) for item in value]
    return repr(value)[:2000]


def invoke(request: dict[str, Any]) -> Any:
    operation = operation_by_id(request.get("operation"))
    if operation["kind"] == "cli" or not operation["available"]:
        raise ValueError("operation is not an available service operation")
    raw_params = request.get("params")
    if not isinstance(raw_params, dict) or any(not isinstance(key, str) for key in raw_params):
        raise ValueError("params must be a JSON object")
    root = Path(request["root"]).resolve(strict=True)
    params = guard_named_paths(raw_params, root)
    allowed = {item["name"] for item in operation["params"]}
    if set(params) - allowed:
        raise ValueError("unexpected operation parameters")
    missing = {item["name"] for item in operation["params"] if item["required"]} - set(params)
    if missing:
        raise ValueError("required parameters missing: " + ", ".join(sorted(missing)))
    # Derive strict counters only from the actual server-side fixture instances.
    automatic = {key for key in ("token_counter", "judge_token_counter")
                 if params.get(key) == {"$token_counter": "fixture"}}
    kwargs = {key: decode(value) for key, value in params.items() if key not in automatic}
    if automatic:
        from mason.constitution.inference.budget import synthetic_counter
        from mason.constitution.inference.ports import FakeTargetModel, TargetModelDescriptor
        from mason.constitution.providers.fake import FakeProvider
        for key in automatic:
            if key == "judge_token_counter":
                judge = kwargs.get("judge_provider")
                if not isinstance(judge, FakeProvider):
                    raise ValueError("fixture counter requires a fake judge")
                descriptor = judge.descriptor
            else:
                target = kwargs.get("target_model")
                if isinstance(target, FakeTargetModel):
                    descriptor = target.descriptor
                elif isinstance(target, TargetModelDescriptor) and target.is_fake:
                    descriptor = target
                else:
                    raise ValueError("fixture counter requires a fake target")
            kwargs[key] = synthetic_counter(descriptor)
    if operation["kind"] == "repository":
        from mason.constitution.persistence import SQLiteStore
        database = guarded_path(request.get("database", ""), root)
        with SQLiteStore(database) as store:
            return getattr(store, operation["callable"])(**kwargs)
    module = importlib.import_module(operation["module"])
    function = getattr(module, operation["callable"])
    if not inspect.isfunction(function) or function.__module__ != module.__name__:
        raise ValueError("operation no longer matches the application catalog")
    if operation["requires_database"]:
        from mason.constitution.persistence import SQLiteStore
        database = guarded_path(request.get("database", ""), root)
        with SQLiteStore(database) as store:
            signature = inspect.signature(function)
            if "store" in signature.parameters:
                kwargs["store"] = store
            if "repo" in signature.parameters:
                kwargs["repo"] = store
            return function(**kwargs)
    return function(**kwargs)


def main() -> int:
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise ValueError("request exceeds the local size limit")
        request = json.loads(raw)
        if not isinstance(request, dict):
            raise ValueError("request must be an object")
        result = invoke(request)
        print(json.dumps({"ok": True, "result": jsonable(result)}, ensure_ascii=False, allow_nan=False))
        return 0
    except Exception as exc:
        code = getattr(exc, "code", type(exc).__name__)
        if isinstance(code, enum.Enum):
            code = code.value
        message = getattr(exc, "message", None) or str(exc)
        print(json.dumps({"ok": False, "error": {"code": str(code), "message": str(message)[:1000]}},
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
