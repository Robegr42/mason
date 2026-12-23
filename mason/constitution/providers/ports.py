"""Puerto mínimo de proveedor generativo y tipos de mensajes (CAI-04).

No se asume ninguna API concreta de ``lingo-ai`` ni de otro SDK. Un proveedor
solo devuelve datos; la aplicación valida el JSON, aplica permisos y decide
qué se persiste. ``embed`` queda fuera del puerto hasta que exista consumidor.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from ..core.diagnostics import ValidationError
from ..core.fields import (
    require_enum,
    require_int,
    require_text,
    require_token,
)
from .errors import ProviderError, ProviderErrorCode

MAX_MESSAGE_CHARS = 500_000
MAX_RAW_RESPONSE_CHARS = 1_000_000


def _validation_error(exc: ValidationError) -> ProviderError:
    return ProviderError(
        ProviderErrorCode.INVALID_REQUEST,
        "; ".join(f"{item.code}: {item.message}" for item in exc.diagnostics),
    )


def _require_non_negative_int(value: object, field_name: str) -> int:
    if type(value) is not int or value < 0:
        raise ProviderError(
            ProviderErrorCode.INVALID_REQUEST,
            f"{field_name} must be a non-negative integer",
        )
    return value


class MessageRole(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, kw_only=True, slots=True)
class ProviderMessage:
    role: MessageRole
    content: str

    def __post_init__(self) -> None:
        try:
            require_enum(self.role, MessageRole, "role")
            require_text(self.content, "content", max_length=MAX_MESSAGE_CHARS)
        except ValidationError as exc:
            raise _validation_error(exc) from exc


@dataclass(frozen=True, kw_only=True, slots=True)
class ProviderDescriptor:
    """Identidad del proveedor/modelo; revisión desconocida es explícita."""

    provider_id: str
    model_id: str
    model_revision: str = "unknown"

    def __post_init__(self) -> None:
        try:
            require_token(self.provider_id, "provider_id")
            require_token(self.model_id, "model_id")
            require_token(self.model_revision, "model_revision")
        except ValidationError as exc:
            raise _validation_error(exc) from exc

    def to_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "model_revision": self.model_revision,
        }


@dataclass(frozen=True, kw_only=True, slots=True)
class ProviderUsage:
    """Uso reportado por una respuesta; ``cost_micros=None`` es desconocido."""

    calls: int = 1
    input_tokens: int = 0
    output_tokens: int = 0
    cost_micros: int | None = None

    def __post_init__(self) -> None:
        _require_non_negative_int(self.calls, "calls")
        _require_non_negative_int(self.input_tokens, "input_tokens")
        _require_non_negative_int(self.output_tokens, "output_tokens")
        if self.cost_micros is not None:
            _require_non_negative_int(self.cost_micros, "cost_micros")

    def to_dict(self) -> dict[str, object]:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_micros": self.cost_micros,
        }


@dataclass(frozen=True, kw_only=True, slots=True)
class ProviderResponse:
    """Respuesta cruda del proveedor; todavía no es un objeto normativo."""

    text: str
    usage: ProviderUsage = ProviderUsage()

    def __post_init__(self) -> None:
        if type(self.text) is not str:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "response text must be a string",
            )
        if len(self.text) > MAX_RAW_RESPONSE_CHARS:
            raise ProviderError(
                ProviderErrorCode.INVALID_SCHEMA,
                "provider response exceeds maximum raw size",
            )
        try:
            self.text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ProviderError(
                ProviderErrorCode.INVALID_SCHEMA,
                "provider response is not valid UTF-8",
            ) from exc
        if not isinstance(self.usage, ProviderUsage):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "response usage must be ProviderUsage",
            )


class Provider(Protocol):
    """Contrato mínimo: datos de entrada/salida tipados, sin autoridad."""

    @property
    def descriptor(self) -> ProviderDescriptor: ...

    def generate(
        self,
        messages: tuple[ProviderMessage, ...],
        response_schema: dict[str, object],
        settings: dict[str, object],
    ) -> ProviderResponse: ...
