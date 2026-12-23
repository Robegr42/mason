"""Plantillas versionadas del subsistema constitucional (CAI-04)."""

from .templates import (
    DEFAULT_TEMPLATES,
    EXTRACTION_RESPONSE_SCHEMA,
    T_EXT_01,
    PromptTemplate,
    extraction_response_schema,
    get_template,
)

__all__ = [
    "DEFAULT_TEMPLATES",
    "EXTRACTION_RESPONSE_SCHEMA",
    "PromptTemplate",
    "T_EXT_01",
    "extraction_response_schema",
    "get_template",
]
