"""Contratos neutrales compartidos por Data Curation y Constitutional AI.

Este paquete depende solo de la biblioteca estándar y no importa
``mason.data``, ``mason.constitution`` ni la CLI.
"""

from .canonical import (
    SCHEMA_VERSION,
    canonical_json_bytes,
    canonical_json_text,
    canonical_sha256,
    exact_text_sha256,
    parse_json,
    parse_json_object,
    sha256_bytes,
)
from .errors import ContractError
from .models import (
    DocumentRevision,
    EvidenceSpan,
    PermissionPurpose,
    PermissionStatus,
    SourcePermission,
    SourceRecord,
    SourceStatus,
    SpanCoverage,
)

__all__ = [
    "ContractError",
    "DocumentRevision",
    "EvidenceSpan",
    "PermissionPurpose",
    "PermissionStatus",
    "SCHEMA_VERSION",
    "SourcePermission",
    "SourceRecord",
    "SourceStatus",
    "SpanCoverage",
    "canonical_json_bytes",
    "canonical_json_text",
    "canonical_sha256",
    "exact_text_sha256",
    "parse_json",
    "parse_json_object",
    "sha256_bytes",
]
