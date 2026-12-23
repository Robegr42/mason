from __future__ import annotations

from typing import Protocol, Self, TypeVar

from mason.contracts.canonical import (
    canonical_json_bytes,
    canonical_json_text,
    canonical_sha256,
    parse_json_object,
)
from mason.contracts.errors import ContractError

from .diagnostics import Diagnostic, DiagnosticCode, ValidationError


class Entity(Protocol):
    def to_dict(self) -> dict[str, object]: ...

    @classmethod
    def from_dict(cls, data: object) -> Self: ...


EntityT = TypeVar("EntityT", bound=Entity)


def _validation_error_from_contract(exc: ContractError) -> ValidationError:
    diagnostic = Diagnostic(
        code=exc.code if _is_diagnostic_code(exc.code) else DiagnosticCode.INVALID_JSON.value,
        message=exc.message,
        field=exc.field,
    )
    return ValidationError((diagnostic,))


def _is_diagnostic_code(code: str) -> bool:
    if not code or not code[0].isupper():
        return False
    return all(character.isupper() or character.isdigit() or character == "_" for character in code)


def to_canonical_json(entity: Entity) -> str:
    """Return canonical JSON text for any constitution entity.

    The entity's ``record_type`` and ``schema_version`` are included in the
    serialized content. Stored text is preserved byte-for-byte at the UTF-8
    level apart from JSON string escaping; no Unicode normalization is applied.
    """

    try:
        return canonical_json_text(entity.to_dict())
    except ContractError as exc:
        raise _validation_error_from_contract(exc) from exc


def to_canonical_bytes(entity: Entity) -> bytes:
    return to_canonical_json(entity).encode("utf-8")


def content_digest(entity: Entity) -> str:
    try:
        return canonical_sha256(entity.to_dict())
    except ContractError as exc:
        raise _validation_error_from_contract(exc) from exc


def load_from_json(cls: type[EntityT], raw: str | bytes) -> EntityT:
    try:
        data = parse_json_object(raw)
    except ContractError as exc:
        raise _validation_error_from_contract(exc) from exc
    return cls.from_dict(data)


def load_from_dict(cls: type[EntityT], data: object) -> EntityT:
    return cls.from_dict(data)
