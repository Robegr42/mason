"""Normalización conservadora por bloque y revisión derivada."""
from .report import (NORMALIZATION_REPORT_SCHEMA_VERSION,
                     NormalizationBlockProfile, NormalizationChange,
                     NormalizationReport, NormalizationResult)
from .rules import (CONSERVATIVE_PROFILE, NORMALIZATION_RULES,
                    NORMALIZATION_VERSION, SUPPORTED_PROFILES,
                    profile_for_kind, rules_digest, rules_metadata)
from .service import normalize_document

__all__ = [
    "NORMALIZATION_REPORT_SCHEMA_VERSION", "NormalizationBlockProfile",
    "NormalizationChange", "NormalizationReport", "NormalizationResult",
    "CONSERVATIVE_PROFILE", "NORMALIZATION_RULES", "NORMALIZATION_VERSION",
    "SUPPORTED_PROFILES", "profile_for_kind", "rules_digest",
    "rules_metadata", "normalize_document",
]
