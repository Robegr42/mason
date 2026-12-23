from __future__ import annotations

import hashlib
import json
import math
from typing import TypeAlias

from .errors import ContractError

SCHEMA_VERSION = "1.0"

JsonValue: TypeAlias = (
    None
    | bool
    | int
    | float
    | str
    | list["JsonValue"]
    | dict[str, "JsonValue"]
)


def _reject_constant(name: str) -> None:
    raise ContractError(
        "INVALID_JSON_CONSTANT",
        f"JSON constant {name!r} is not allowed",
    )


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise ContractError(
                "DUPLICATE_JSON_KEY",
                f"duplicate JSON object key {key!r}",
            )
        obj[key] = value
    return obj


def parse_json(raw: str | bytes) -> object:
    """Parse strict JSON, rejecting duplicate keys and NaN/Infinity."""

    if type(raw) is bytes:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ContractError("INVALID_UTF8", "input is not valid UTF-8") from exc
    elif type(raw) is str:
        text = raw
    else:
        raise ContractError(
            "INVALID_JSON_INPUT",
            "JSON input must be str or bytes",
        )
    if text.startswith("\ufeff"):
        raise ContractError("INVALID_JSON", "UTF-8 BOM is not allowed")
    try:
        return json.loads(
            text,
            parse_constant=_reject_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except ContractError:
        raise
    except json.JSONDecodeError as exc:
        raise ContractError("INVALID_JSON", str(exc)) from exc


def parse_json_object(raw: str | bytes) -> dict[str, object]:
    value = parse_json(raw)
    if type(value) is not dict:
        raise ContractError("JSON_ROOT_NOT_OBJECT", "JSON root must be an object")
    return value


def _normalize_value(value: object, *, path: str) -> JsonValue:
    if value is None or type(value) is bool:
        return value
    if type(value) is int:
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ContractError(
                "NON_FINITE_NUMBER",
                f"non-finite number at {path}",
            )
        return value
    if type(value) is str:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ContractError(
                "INVALID_UNICODE",
                f"invalid Unicode surrogate at {path}",
            ) from exc
        return value
    if type(value) is list or type(value) is tuple:
        return [
            _normalize_value(item, path=f"{path}[{index}]")
            for index, item in enumerate(value)
        ]
    if type(value) is dict:
        for key in value:
            if type(key) is not str:
                raise ContractError(
                    "INVALID_JSON_KEY",
                    f"object key at {path} must be a string",
                )
        return {
            key: _normalize_value(value[key], path=f"{path}.{key}")
            for key in sorted(value)
        }
    raise ContractError(
        "UNSUPPORTED_JSON_TYPE",
        f"type {type(value).__name__} is not a canonical JSON value at {path}",
    )


def canonical_json_text(value: object) -> str:
    """Return canonical JSON text without any Unicode normalization."""

    normalized = _normalize_value(value, path="$")
    try:
        text = json.dumps(
            normalized,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        text.encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise ContractError("SERIALIZATION_ERROR", str(exc)) from exc
    return text


def canonical_json_bytes(value: object) -> bytes:
    return canonical_json_text(value).encode("utf-8")


def sha256_bytes(data: bytes | bytearray | memoryview) -> str:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ContractError("INVALID_HASH_INPUT", "hash input must be bytes-like")
    return hashlib.sha256(bytes(data)).hexdigest()


def canonical_sha256(value: object) -> str:
    return sha256_bytes(canonical_json_bytes(value))


def exact_text_sha256(text: str) -> str:
    if type(text) is not str:
        raise ContractError("INVALID_TYPE", "text hash input must be str")
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ContractError(
            "INVALID_UNICODE",
            "text contains an invalid Unicode surrogate",
        ) from exc
    return sha256_bytes(encoded)
