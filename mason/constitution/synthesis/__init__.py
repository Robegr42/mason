"""Deterministic constitutional synthesis and intrinsic validation (CAI-11)."""

from .models import (
    RULES_VERSION,
    AuthorityAssignment,
    AuthorityPolicy,
    AuthorityTargetType,
    CompositionBasis,
    CompositionEntry,
    CompositionRevision,
    CompositionSection,
    CoverageDimension,
    CoverageRecord,
    CoverageState,
    DraftComposition,
    ExactReference,
    FindingLevel,
    InputDigest,
    IntrinsicDiagnosticCode,
    IntrinsicFinding,
    IntrinsicValidationReport,
    ReferenceKind,
    SECTION_ORDER,
    SectionKind,
    SelectionMode,
    SourceSpanReference,
    SynthesisConfig,
    classify_content_type,
    draft_content_digest,
    draft_content_digest_from_parts,
    legacy_draft_content_digest,
    section_index,
)
_SERVICE_EXPORTS = {
    "SynthesisError",
    "SynthesisResult",
    "recover_synthesis_run",
    "recover_validation_run",
    "synthesize",
    "validate_draft_intrinsically",
}


def __getattr__(name: str):
    if name in _SERVICE_EXPORTS:
        from . import service as _service

        return getattr(_service, name)
    raise AttributeError(name)

__all__ = [
    "RULES_VERSION",
    "AuthorityAssignment",
    "AuthorityPolicy",
    "AuthorityTargetType",
    "CompositionBasis",
    "CompositionEntry",
    "CompositionRevision",
    "CompositionSection",
    "CoverageDimension",
    "CoverageRecord",
    "CoverageState",
    "DraftComposition",
    "ExactReference",
    "FindingLevel",
    "InputDigest",
    "IntrinsicDiagnosticCode",
    "IntrinsicFinding",
    "IntrinsicValidationReport",
    "ReferenceKind",
    "SECTION_ORDER",
    "SectionKind",
    "SelectionMode",
    "SourceSpanReference",
    "SynthesisConfig",
    "SynthesisError",
    "SynthesisResult",
    "classify_content_type",
    "draft_content_digest",
    "draft_content_digest_from_parts",
    "legacy_draft_content_digest",
    "recover_synthesis_run",
    "recover_validation_run",
    "section_index",
    "synthesize",
    "validate_draft_intrinsically",
]
