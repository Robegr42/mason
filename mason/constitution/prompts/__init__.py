"""Plantillas versionadas del subsistema constitucional (CAI-04/CAI-06)."""

from .templates import (
    DEFAULT_TEMPLATES,
    EXTRACTION_RESPONSE_SCHEMA,
    PROPOSAL_RESPONSE_SCHEMA,
    T_EXT_01,
    T_IMPLICIT_01,
    T_VALUE_01,
    T_VERIFY_01,
    VERIFICATION_RESPONSE_SCHEMA,
    PromptTemplate,
    extraction_response_schema,
    get_template,
    proposal_response_schema,
    verification_response_schema,
)

__all__ = [
    "DEFAULT_TEMPLATES",
    "EXTRACTION_RESPONSE_SCHEMA",
    "PROPOSAL_RESPONSE_SCHEMA",
    "PromptTemplate",
    "T_EXT_01",
    "T_IMPLICIT_01",
    "T_VALUE_01",
    "T_VERIFY_01",
    "VERIFICATION_RESPONSE_SCHEMA",
    "extraction_response_schema",
    "get_template",
    "proposal_response_schema",
    "verification_response_schema",
]
