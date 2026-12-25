"""Offline conflict analysis; findings and options are never decisions."""
from .models import ConflictAnalysis, ConflictRun, ResolutionSuggestion, WitnessCase, WitnessRecord

__all__ = ["ConflictAnalysis", "ConflictRun", "ResolutionSuggestion", "WitnessCase", "WitnessRecord", "analyze_project",
           "conflict_run_is_current", "load_conflict_result", "query_analyses", "verify_witness", "save_witness", "query_project_analyses"]

def __getattr__(name):
    if name in ("verify_witness", "save_witness"):
        from . import witness
        return getattr(witness, name)
    if name in __all__[5:]:
        from . import service
        return getattr(service, name)
    raise AttributeError(name)
