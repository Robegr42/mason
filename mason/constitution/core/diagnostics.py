from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import ClassVar, Iterable

from mason.contracts.canonical import SCHEMA_VERSION

_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_TEXT_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_FIELD_RE = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,160}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")


class DiagnosticCode(str, Enum):
    INVALID_JSON = "INVALID_JSON"
    INVALID_TYPE = "INVALID_TYPE"
    INVALID_VALUE = "INVALID_VALUE"
    INVALID_ID = "INVALID_ID"
    INVALID_HASH = "INVALID_HASH"
    INVALID_TIMESTAMP = "INVALID_TIMESTAMP"
    INVALID_OFFSET = "INVALID_OFFSET"
    INVALID_ENUM = "INVALID_ENUM"
    INVALID_STATE = "INVALID_STATE"
    INVALID_TRANSITION = "INVALID_TRANSITION"
    INVALID_CODE = "INVALID_CODE"
    INVALID_LANGUAGE = "INVALID_LANGUAGE"
    INVALID_SCHEMA_VERSION = "INVALID_SCHEMA_VERSION"
    UNSUPPORTED_SCHEMA_VERSION = "UNSUPPORTED_SCHEMA_VERSION"
    RECORD_TYPE_MISMATCH = "RECORD_TYPE_MISMATCH"
    MISSING_FIELD = "MISSING_FIELD"
    UNKNOWN_FIELD = "UNKNOWN_FIELD"
    DUPLICATE_ITEM = "DUPLICATE_ITEM"
    MISSING_REFERENCE = "MISSING_REFERENCE"
    REVISION_MISMATCH = "REVISION_MISMATCH"
    PROJECT_MISMATCH = "PROJECT_MISMATCH"


class DiagnosticSeverity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True, kw_only=True, slots=True)
class Diagnostic:
    code: str
    message: str
    severity: DiagnosticSeverity = DiagnosticSeverity.ERROR
    target_type: str | None = None
    target_id: str | None = None
    field: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "diagnostic"

    def __post_init__(self) -> None:
        if type(self.code) is not str or not _CODE_RE.fullmatch(self.code):
            raise ValueError("Diagnostic.code must be an UPPER_SNAKE_CASE string")
        if (
            type(self.message) is not str
            or not self.message.strip()
            or len(self.message) > 2000
            or _TEXT_CONTROL_RE.search(self.message)
        ):
            raise ValueError("Diagnostic.message must be safe non-empty text")
        if not isinstance(self.severity, DiagnosticSeverity):
            raise ValueError("Diagnostic.severity must be DiagnosticSeverity")
        if self.target_type is not None:
            if (
                type(self.target_type) is not str
                or not _TOKEN_RE.fullmatch(self.target_type)
            ):
                raise ValueError("Diagnostic.target_type must be a safe token")
        if self.target_id is not None:
            if type(self.target_id) is not str or not _ID_RE.fullmatch(self.target_id):
                raise ValueError("Diagnostic.target_id must be a safe identifier")
        if self.field is not None:
            if type(self.field) is not str or not _FIELD_RE.fullmatch(self.field):
                raise ValueError("Diagnostic.field must be a safe field path")
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError("Diagnostic.schema_version is unsupported")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "code": self.code,
            "message": self.message,
            "severity": self.severity.value,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "field": self.field,
        }

    @classmethod
    def from_dict(cls, data: object) -> Diagnostic:
        from .fields import (
            check_record_type,
            ensure_exact_fields,
            ensure_mapping,
            field_names,
            json_enum,
            json_optional_str,
            json_str,
        )

        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        code = json_str(mapping["code"], "code")
        message = json_str(mapping["message"], "message")
        severity = json_enum(
            mapping["severity"],
            DiagnosticSeverity,
            "severity",
        )
        target_type = json_optional_str(mapping["target_type"], "target_type")
        target_id = json_optional_str(mapping["target_id"], "target_id")
        field = json_optional_str(mapping["field"], "field")
        schema_version = json_str(mapping["schema_version"], "schema_version")
        try:
            return cls(
                schema_version=schema_version,
                code=code,
                message=message,
                severity=severity,
                target_type=target_type,
                target_id=target_id,
                field=field,
            )
        except ValueError as exc:
            from .fields import raise_validation_error

            raise_validation_error(
                DiagnosticCode.INVALID_VALUE,
                str(exc),
                field="diagnostic",
            )


class ValidationError(ValueError):
    """Error de validación con uno o más diagnósticos estructurados."""

    def __init__(self, diagnostics: Iterable[Diagnostic]) -> None:
        self.diagnostics = tuple(diagnostics)
        if not self.diagnostics:
            raise ValueError("ValidationError requires at least one Diagnostic")
        detail = "; ".join(
            f"{item.code}: {item.message}" for item in self.diagnostics
        )
        super().__init__(detail)
