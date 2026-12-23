"""Errores tipados de proveedores y ejecución generativa (CAI-04)."""

from __future__ import annotations

import re
from enum import Enum

from ..core.diagnostics import Diagnostic, DiagnosticSeverity

_SAFE_TEXT_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")


class ProviderErrorCode(str, Enum):
    INVALID_REQUEST = "INVALID_REQUEST"
    UNAUTHORIZED_TRANSMISSION = "UNAUTHORIZED_TRANSMISSION"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    INVALID_SCHEMA = "INVALID_SCHEMA"
    MISSING_EVIDENCE = "MISSING_EVIDENCE"
    INVALID_SPAN = "INVALID_SPAN"
    PROVIDER_RATE_LIMIT = "PROVIDER_RATE_LIMIT"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_CANCELLED = "PROVIDER_CANCELLED"
    UNSUPPORTED_LANGUAGE = "UNSUPPORTED_LANGUAGE"
    STALE_REVISION = "STALE_REVISION"


TRANSIENT_PROVIDER_ERRORS = frozenset(
    {
        ProviderErrorCode.PROVIDER_RATE_LIMIT,
        ProviderErrorCode.PROVIDER_TIMEOUT,
        ProviderErrorCode.PROVIDER_UNAVAILABLE,
    }
)


def safe_diagnostic_text(value: object, *, fallback: str = "provider execution failed") -> str:
    """Normaliza texto para un Diagnostic sin arrastrar contenido arbitrario."""

    if type(value) is not str:
        return fallback
    cleaned = _SAFE_TEXT_CONTROL_RE.sub(" ", value)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if not cleaned:
        return fallback
    if len(cleaned) > 500:
        cleaned = cleaned[:499] + "…"
    return cleaned


class ProviderError(Exception):
    """Error estable del contrato de proveedores.

    El mensaje se mantiene corto y sin secretos. Al registrarlo en un run se
    sanea de nuevo para cumplir las reglas de ``Diagnostic``.
    """

    def __init__(
        self,
        code: ProviderErrorCode | str,
        message: str,
        *,
        diagnostics: tuple[Diagnostic, ...] = (),
    ) -> None:
        try:
            parsed = ProviderErrorCode(code)
        except ValueError as exc:
            raise ValueError(f"unknown provider error code: {code!r}") from exc
        self.code = parsed
        self.message = safe_diagnostic_text(message)
        self.diagnostics = tuple(diagnostics)
        for item in self.diagnostics:
            if not isinstance(item, Diagnostic):
                raise TypeError("ProviderError diagnostics must be Diagnostic instances")
        super().__init__(f"{self.code.value}: {self.message}")

    @property
    def retryable(self) -> bool:
        return self.code in TRANSIENT_PROVIDER_ERRORS

    def to_diagnostic(
        self,
        *,
        target_type: str | None = None,
        target_id: str | None = None,
    ) -> Diagnostic:
        return Diagnostic(
            code=self.code.value,
            message=safe_diagnostic_text(self.message),
            severity=DiagnosticSeverity.ERROR,
            target_type=target_type,
            target_id=target_id,
        )
