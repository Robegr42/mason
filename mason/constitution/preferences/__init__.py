"""Local, consent-aware preference capture; no training exporter."""
from .models import PreferencePair, PreferenceAnnotation, ConsentEvent, Response, PreferenceDatasetManifest

__all__ = ['PreferencePair', 'PreferenceAnnotation', 'ConsentEvent', 'Response', 'PreferenceDatasetManifest',
           'register_batch', 'record_consent', 'list_annotations', 'summary', 'import_jsonl',
           'create_dataset', 'read_split', 'PreferenceRepository', 'SplitReader']


def __getattr__(name):
    if name in {'PreferenceRepository','SplitReader'}:
        from . import ports
        return getattr(ports,name)
    if name in {'register_batch','record_consent','list_annotations','summary'}:
        from . import service
        return getattr(service,name)
    if name == 'import_jsonl':
        from .importers import import_jsonl
        return import_jsonl
    if name in {'create_dataset','read_split'}:
        from . import splits
        return getattr(splits,name)
    raise AttributeError(name)
