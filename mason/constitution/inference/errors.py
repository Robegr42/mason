"""Errores tipados de compilación y evaluación de inferencia (CAI-19)."""
from __future__ import annotations

from enum import Enum


class InferenceErrorCode(str, Enum):
    INVALID_REQUEST = "INVALID_REQUEST"
    TOKEN_BUDGET_UNSATISFIABLE = "TOKEN_BUDGET_UNSATISFIABLE"
    TOKEN_COUNTER_INEXACT = "TOKEN_COUNTER_INEXACT"
    HISTORICAL_REFERENCE = "HISTORICAL_REFERENCE"
    OMITTED_EXCEPTION = "OMITTED_EXCEPTION"
    SCOPE_UNCERTAIN = "SCOPE_UNCERTAIN"
    RELATION_OUT_OF_SCOPE = "RELATION_OUT_OF_SCOPE"
    PROTOCOL_MISMATCH = "PROTOCOL_MISMATCH"
    COST_UNKNOWN = "COST_UNKNOWN"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    CANCELLED = "CANCELLED"
    INVALID_MODEL_OUTPUT = "INVALID_MODEL_OUTPUT"
    SPLIT_ACCESS_DENIED = "SPLIT_ACCESS_DENIED"


class InferenceError(Exception):
    """Error estable y acotado de CAI-19; no incluye contenido arbitrario."""

    def __init__(self, code: InferenceErrorCode | str, message: str) -> None:
        try:
            parsed = InferenceErrorCode(code)
        except ValueError as exc:
            raise ValueError(f"unknown inference error code: {code!r}") from exc
        self.code = parsed
        self.message = str(message)[:500]
        super().__init__(f"{self.code.value}: {self.message}")
