"""Read contract for consumers of frozen preference datasets."""
from typing import Protocol
from .models import PreferencePair, PreferenceAnnotation


class SplitReader(Protocol):
    def read_split(self, project_id: str, dataset_id: str, *, manifest_digest: str,
                   split: str, use: str, actor_id: str, confirmatory: bool = False, origin: str | None = None) -> tuple[tuple[PreferencePair, PreferenceAnnotation], ...]: ...


class PreferenceRepository:
    """Adapter exposing the preference services through a store-backed port."""
    def __init__(self, store):
        self.store = store

    def register_batch(self, project_id, pairs, annotations, *, consent_events=(), expected_revision=None, expected_digest=None):
        from .service import register_batch
        return register_batch(self.store, project_id, pairs, annotations, consent_events=consent_events,
                              expected_revision=expected_revision, expected_digest=expected_digest)

    def record_consent(self, event, *, expected_revision=None, expected_digest=None):
        from .service import record_consent
        return record_consent(self.store, event, expected_revision=expected_revision, expected_digest=expected_digest)

    def read_split(self, project_id, dataset_id, *, manifest_digest, split, use, actor_id, confirmatory=False, origin=None):
        from .splits import read_split
        return read_split(self.store, project_id, dataset_id, manifest_digest=manifest_digest,
                          split=split, use=use, actor_id=actor_id, confirmatory=confirmatory, origin=origin)
