"""Extracción, verificación y vacíos constitucionales (CAI-05/CAI-06).

La carga es diferida para que la persistencia pueda importar los contratos de
``models`` sin ejecutar el harness de extracción ni cargar proveedores.
"""

from __future__ import annotations

from importlib import import_module

_EXPORTS = {
    "BlockOutcome": "manifest",
    "ExtractionError": "explicit",
    "ExtractionManifest": "manifest",
    "extract_explicit": "explicit",
    "load_manifest": "manifest",
    "load_run_manifest": "explicit",
    "save_manifest": "manifest",
    "EvidenceAssessment": "models",
    "GapSuggestion": "models",
    "AssessmentVerdict": "models",
    "AssessmentMethod": "models",
    "CheckOutcome": "models",
    "CheckResults": "models",
    "SpanReference": "models",
    "GapCoverage": "models",
    "GapSource": "models",
    "VerificationError": "verification",
    "verify_candidate": "verification",
    "deterministic_checks": "verification",
    "ProposalError": "implicit",
    "ProposalOutcome": "implicit",
    "ProposalResult": "implicit",
    "extract_implicit": "implicit",
    "extract_values": "values",
    "GapError": "gaps",
    "GapTopicRequest": "gaps",
    "GapResult": "gaps",
    "suggest_gaps": "gaps",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str):
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = import_module(f"{__name__}.{module_name}")
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_EXPORTS))
