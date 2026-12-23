from __future__ import annotations

import dataclasses
import re
from datetime import date, datetime
from enum import Enum
from typing import TypeVar

from .canonical import SCHEMA_VERSION
from .errors import ContractError

E = TypeVar("E", bound=Enum)

ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
LANGUAGE_PATTERN = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$")
ENTITY_SCHEMA_PATTERN = re.compile(r"^[0-9]+(?:\.[0-9]+)+$")
TIMESTAMP_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z$"
)
DATE_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
CODE_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
CONTROL_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
WHITESPACE_PATTERN = re.compile(r"\s")


def _error(code: str, message: str, field: str) -> ContractError:
    return ContractError(code, message, field=field)


def require_schema_version(value: object) -> str:
    if type(value) is not str:
        raise _error(
            "UNSUPPORTED_SCHEMA_VERSION",
            "schema_version must be a string",
            "schema_version",
        )
    if value != SCHEMA_VERSION:
        raise _error(
            "UNSUPPORTED_SCHEMA_VERSION",
            f"unsupported schema_version {value!r}; expected {SCHEMA_VERSION!r}",
            "schema_version",
        )
    return value


def require_enum(value: object, enum_cls: type[E], field: str) -> E:
    if not isinstance(value, enum_cls):
        allowed = ", ".join(item.value for item in enum_cls)
        raise _error(
            "INVALID_ENUM",
            f"expected one of [{allowed}]",
            field,
        )
    return value


def require_bool(value: object, field: str) -> bool:
    if type(value) is not bool:
        raise _error("INVALID_TYPE", "expected bool", field)
    return value


def require_int(value: object, field: str) -> int:
    if type(value) is not int:
        raise _error("INVALID_TYPE", "expected int", field)
    return value


def require_id(value: object, field: str) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not ID_PATTERN.fullmatch(value):
        raise _error("INVALID_ID", f"invalid identifier {value!r}", field)
    return value


def require_optional_id(value: object, field: str) -> str | None:
    if value is None:
        return None
    return require_id(value, field)


def require_hash(value: object, field: str) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not HASH_PATTERN.fullmatch(value):
        raise _error(
            "INVALID_HASH",
            "expected 64 lowercase hexadecimal characters",
            field,
        )
    return value


def require_optional_hash(value: object, field: str) -> str | None:
    if value is None:
        return None
    return require_hash(value, field)


def require_token(value: object, field: str) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not TOKEN_PATTERN.fullmatch(value):
        raise _error("INVALID_TOKEN", f"invalid token {value!r}", field)
    return value


def require_optional_token(value: object, field: str) -> str | None:
    if value is None:
        return None
    return require_token(value, field)


def require_language_tag(value: object, field: str) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not LANGUAGE_PATTERN.fullmatch(value):
        raise _error("INVALID_LANGUAGE", f"invalid language tag {value!r}", field)
    return value


def require_optional_language_tag(value: object, field: str) -> str | None:
    if value is None:
        return None
    return require_language_tag(value, field)


def require_text(value: object, field: str, *, max_length: int = 20_000) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not value.strip():
        raise _error("INVALID_VALUE", "text must not be empty or whitespace", field)
    if len(value) > max_length:
        raise _error(
            "INVALID_VALUE",
            f"text exceeds maximum length of {max_length} characters",
            field,
        )
    if CONTROL_PATTERN.search(value):
        raise _error(
            "INVALID_VALUE",
            "text contains disallowed control characters",
            field,
        )
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise _error("INVALID_VALUE", "text contains invalid Unicode", field) from exc
    return value


def require_optional_text(
    value: object,
    field: str,
    *,
    max_length: int = 20_000,
) -> str | None:
    if value is None:
        return None
    return require_text(value, field, max_length=max_length)


def require_reference_text(value: object, field: str, *, max_length: int = 2048) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not value.strip():
        raise _error("INVALID_VALUE", "reference must not be empty", field)
    if len(value) > max_length:
        raise _error(
            "INVALID_VALUE",
            f"reference exceeds maximum length of {max_length} characters",
            field,
        )
    if CONTROL_PATTERN.search(value) or WHITESPACE_PATTERN.search(value):
        raise _error(
            "INVALID_VALUE",
            "reference must not contain whitespace or control characters",
            field,
        )
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise _error("INVALID_VALUE", "reference contains invalid Unicode", field) from exc
    return value


def require_optional_reference_text(
    value: object,
    field: str,
    *,
    max_length: int = 2048,
) -> str | None:
    if value is None:
        return None
    return require_reference_text(value, field, max_length=max_length)


def require_diagnostic_code(value: object, field: str) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not CODE_PATTERN.fullmatch(value):
        raise _error(
            "INVALID_CODE",
            "expected an UPPER_SNAKE_CASE stable code",
            field,
        )
    return value


def require_timestamp(value: object, field: str) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not TIMESTAMP_PATTERN.fullmatch(value):
        raise _error(
            "INVALID_TIMESTAMP",
            "expected UTC ISO-8601 like 2026-12-22T12:00:00Z",
            field,
        )
    try:
        datetime.fromisoformat(value[:-1])
    except ValueError as exc:
        raise _error("INVALID_TIMESTAMP", "invalid calendar timestamp", field) from exc
    return value


def require_optional_timestamp(value: object, field: str) -> str | None:
    if value is None:
        return None
    return require_timestamp(value, field)


def require_date(value: object, field: str) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not DATE_PATTERN.fullmatch(value):
        raise _error("INVALID_DATE", "expected ISO date YYYY-MM-DD", field)
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise _error("INVALID_DATE", "invalid calendar date", field) from exc
    return value


def require_optional_date(value: object, field: str) -> str | None:
    if value is None:
        return None
    return require_date(value, field)


def require_entity_schema_version(value: object, field: str) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    if not ENTITY_SCHEMA_PATTERN.fullmatch(value):
        raise _error(
            "INVALID_SCHEMA_VERSION",
            "expected a dotted schema version like 1.0",
            field,
        )
    return value


def require_optional_entity_schema_version(value: object, field: str) -> str | None:
    if value is None:
        return None
    return require_entity_schema_version(value, field)


def require_tuple(value: object, field: str) -> tuple[object, ...]:
    if type(value) is not tuple:
        raise _error("INVALID_TYPE", "expected tuple", field)
    return value


def require_instance(value: object, cls: type[object], field: str) -> object:
    if not isinstance(value, cls):
        raise _error(
            "INVALID_TYPE",
            f"expected {cls.__name__}",
            field,
        )
    return value


# JSON input helpers. They only check JSON types; constructors check semantics.


def ensure_mapping(value: object, *, field: str = "root") -> dict[str, object]:
    if type(value) is not dict:
        raise _error("INVALID_TYPE", "expected JSON object", field)
    for key in value:
        if type(key) is not str:
            raise _error("INVALID_JSON_KEY", "object key must be a string", field)
    return value


def field_names(cls: type[object]) -> frozenset[str]:
    return frozenset(field.name for field in dataclasses.fields(cls)) | {"record_type"}


def ensure_exact_fields(
    data: dict[str, object],
    expected: frozenset[str],
    *,
    field: str = "root",
) -> None:
    missing = sorted(expected - data.keys())
    if missing:
        raise _error(
            "MISSING_FIELD",
            f"missing required fields: {', '.join(missing)}",
            field,
        )
    extra = sorted(data.keys() - expected)
    if extra:
        raise _error(
            "UNKNOWN_FIELD",
            f"unknown fields: {', '.join(extra)}",
            field,
        )


def check_record_type(data: dict[str, object], record_type: str) -> None:
    value = data["record_type"]
    if type(value) is not str:
        raise _error("INVALID_TYPE", "record_type must be a string", "record_type")
    if value != record_type:
        raise _error(
            "RECORD_TYPE_MISMATCH",
            f"expected record_type {record_type!r}, got {value!r}",
            "record_type",
        )


def json_str(value: object, field: str) -> str:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    return value


def json_optional_str(value: object, field: str) -> str | None:
    if value is None:
        return None
    return json_str(value, field)


def json_bool(value: object, field: str) -> bool:
    if type(value) is not bool:
        raise _error("INVALID_TYPE", "expected bool", field)
    return value


def json_int(value: object, field: str) -> int:
    if type(value) is not int:
        raise _error("INVALID_TYPE", "expected int", field)
    return value


def json_optional_int(value: object, field: str) -> int | None:
    if value is None:
        return None
    return json_int(value, field)


def json_list(value: object, field: str) -> list[object]:
    if type(value) is not list:
        raise _error("INVALID_TYPE", "expected JSON array", field)
    return value


def json_mapping(value: object, field: str) -> dict[str, object]:
    return ensure_mapping(value, field=field)


def json_enum(value: object, enum_cls: type[E], field: str) -> E:
    if type(value) is not str:
        raise _error("INVALID_TYPE", "expected str", field)
    try:
        return enum_cls(value)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in enum_cls)
        raise _error(
            "INVALID_ENUM",
            f"expected one of [{allowed}]",
            field,
        ) from exc
