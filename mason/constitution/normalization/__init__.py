"""Conservative normalization; runtime service imports are deferred."""

from __future__ import annotations

from importlib import import_module

_EXPORTS = {
    "ALGORITHM_VERSION": "lexical", "exact_fingerprint": "lexical",
    "normalize_search": "lexical", "propose_pairs": "lexical",
    "SourceRef": "models", "AssessmentRef": "models", "CandidateView": "models",
    "PairSuggestion": "models", "DuplicateCluster": "models",
    "AtomizationSuggestion": "models", "NormalizationRun": "models",
    "NormalizationError": "service", "normalize_project": "service",
    "normalization_is_current": "service",
    "load_normalization_result": "service",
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
