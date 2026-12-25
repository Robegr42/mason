"""Constitutional releases, comparison, ratification, and local compilation."""
from .diff import DiffChange, StructuralDiff, compare_snapshots
from .models import ConstitutionRelease, RatificationRecord

__all__ = ['DiffChange', 'StructuralDiff', 'compare_snapshots', 'ConstitutionRelease', 'RatificationRecord',
           'bind_ratification_policy', 'prepare_ratification', 'ratify', 'get_release', 'list_releases', 'list_release_events',
           'active_release', 'change_active_release', 'preview_ratification', 'release_statuses', 'compile_release', 'export_release']


def __getattr__(name: str):
    if name in {'bind_ratification_policy', 'prepare_ratification', 'ratify', 'get_release', 'list_releases', 'list_release_events',
                'active_release', 'change_active_release', 'preview_ratification', 'release_statuses'}:
        from . import service
        return getattr(service, name)
    if name in {'compile_release', 'export_release'}:
        from . import compile as compilation
        return getattr(compilation, name)
    raise AttributeError(name)
