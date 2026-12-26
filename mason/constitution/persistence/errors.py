"""Errores tipados de la persistencia constitucional (CAI-02)."""

from __future__ import annotations

from enum import Enum
from typing import Iterable

from ..core.diagnostics import Diagnostic


class PersistenceErrorCode(str, Enum):
    PROJECT_NOT_FOUND = "PROJECT_NOT_FOUND"
    PROJECT_ALREADY_EXISTS = "PROJECT_ALREADY_EXISTS"
    PROJECT_MISMATCH = "PROJECT_MISMATCH"
    ENTITY_NOT_FOUND = "ENTITY_NOT_FOUND"
    DUPLICATE_ENTITY = "DUPLICATE_ENTITY"
    IMMUTABLE_ENTITY = "IMMUTABLE_ENTITY"
    STALE_REVISION = "STALE_REVISION"
    EXPECTED_REVISION_REQUIRED = "EXPECTED_REVISION_REQUIRED"
    INVALID_BATCH = "INVALID_BATCH"
    INVALID_ENTITY = "INVALID_ENTITY"
    INVALID_AGGREGATE = "INVALID_AGGREGATE"
    INVALID_TRANSITION = "INVALID_TRANSITION"
    CORRUPT_RECORD = "CORRUPT_RECORD"
    CORRUPT_STORE = "CORRUPT_STORE"
    UNSUPPORTED_STORE_SCHEMA = "UNSUPPORTED_STORE_SCHEMA"
    STORE_CLOSED = "STORE_CLOSED"
    STORE_ERROR = "STORE_ERROR"
    RUN_NOT_FOUND = "RUN_NOT_FOUND"
    RUN_ALREADY_EXISTS = "RUN_ALREADY_EXISTS"
    RUN_STALE_REVISION = "RUN_STALE_REVISION"
    RUN_INPUT_MISMATCH = "RUN_INPUT_MISMATCH"
    INVALID_RUN_STATE = "INVALID_RUN_STATE"
    INVALID_RUN_RECORD = "INVALID_RUN_RECORD"
    REFERENCE_MISMATCH = "REFERENCE_MISMATCH"
    GOVERNANCE_DENIED = "GOVERNANCE_DENIED"
    SPLIT_ACCESS_DENIED = "SPLIT_ACCESS_DENIED"


class PersistenceError(Exception):
    """Error estable de repositorio/RunStore con diagnósticos opcionales."""

    def __init__(
        self,
        code: PersistenceErrorCode | str,
        message: str,
        *,
        diagnostics: Iterable[Diagnostic] = (),
    ) -> None:
        if isinstance(code, PersistenceErrorCode):
            self.code = code.value
        else:
            self.code = str(code)
        self.message = message
        self.diagnostics = tuple(diagnostics)
        super().__init__(f"{self.code}: {message}")
