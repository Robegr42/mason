"""Previsualización conservadora de una ablación; no autoriza evaluación."""
from __future__ import annotations

from copy import deepcopy
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_id, require_text
from ..inference.selection import _extract_entries, _extract_relations, CLOSURE_RELATION_KINDS


def preview_omission(snapshot: dict[str, object], *, revision_id: str, reason: str) -> dict[str, object]:
    """Preview removal of an isolated, non-hard rule from an immutable snapshot.

    This is not an approved AblationSpec or an executable prompt. Linked rules,
    hard constraints and rules containing exceptions fail closed.
    """
    require_id(revision_id, 'revision_id')
    require_text(reason, 'reason', max_length=2000)
    source_digest = canonical_sha256(snapshot)
    entries, _ = _extract_entries(snapshot)
    entry = next((item for item in entries if item.revision_id == revision_id), None)
    if entry is None:
        raise ValueError('revision is not an approved entry of the snapshot')
    if entry.content_type == 'hard_constraint' or entry.exceptions:
        raise ValueError('hard constraints and entries with exceptions cannot be omitted')
    relations = _extract_relations(snapshot)
    if any(relation.status == 'active' and relation.kind in CLOSURE_RELATION_KINDS
           and revision_id in (relation.from_revision_id, relation.to_revision_id)
           for relation in relations):
        raise ValueError('linked rule requires reviewed dependency closure')
    variant = deepcopy(snapshot)
    for section in variant['composition']['sections']:
        section['entries'] = [item for item in section['entries']
                              if not (item.get('entry_id') == entry.entry_id and item.get('basis') == 'approved_revision')]
    return {'classification': 'preview_only', 'approved_for_evaluation': False,
            'source_snapshot_digest': source_digest, 'omitted_revision_id': revision_id,
            'omitted_revision_digest': entry.revision_digest_sha256, 'reason': reason,
            'variant_snapshot_digest': canonical_sha256(variant), 'variant_snapshot': variant}

from dataclasses import dataclass
from typing import ClassVar
import sqlite3
from ..persistence.errors import PersistenceError
from ..releases.service import get_release
from .repository import _load, _save
from .review import require_approved


@dataclass(frozen=True, slots=True, kw_only=True)
class AblationSpec:
    project_id: str
    ablation_id: str
    author_id: str
    release_id: str
    release_digest: str
    revision_id: str
    revision_digest: str
    source_snapshot_digest: str
    variant_snapshot_digest: str
    reason: str
    visibility: str = 'project'
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'ablation_spec'

    def __post_init__(self):
        from ..core.fields import require_hash
        for name in ('project_id','ablation_id','author_id','release_id','revision_id'):
            require_id(getattr(self, name), name)
        for name in ('release_digest','revision_digest','source_snapshot_digest','variant_snapshot_digest'):
            require_hash(getattr(self, name), name)
        require_text(self.reason, 'reason', max_length=2000)
        if self.visibility != 'project' or self.schema_version != '1.0':
            raise ValueError('invalid ablation scope')

    def to_dict(self):
        return {'record_type':self.RECORD_TYPE, **{name:getattr(self,name) for name in self.__dataclass_fields__ if name != 'RECORD_TYPE'}}

    @classmethod
    def from_dict(cls, data):
        fields = {'record_type','project_id','ablation_id','author_id','release_id','release_digest','revision_id',
                  'revision_digest','source_snapshot_digest','variant_snapshot_digest','reason','visibility','schema_version'}
        if type(data) is not dict or set(data) != fields or data['record_type'] != cls.RECORD_TYPE:
            raise ValueError('invalid ablation spec')
        return cls(**{key:value for key,value in data.items() if key != 'record_type'})

    @property
    def digest_sha256(self):
        return canonical_sha256(self.to_dict())


def validate_ablation(store, connection, item):
    release = get_release(store, item.project_id, item.release_id)
    if release.digest_sha256 != item.release_digest:
        raise PersistenceError('STALE_REVISION', 'release digest differs')
    if connection.execute("SELECT 1 FROM release_events WHERE project_id=? AND release_id=? AND event_type='withdrawn'", (item.project_id,item.release_id)).fetchone():
        raise PersistenceError('STALE_REVISION', 'release withdrawn')
    preview = preview_omission(release.snapshot, revision_id=item.revision_id, reason=item.reason)
    if (preview['omitted_revision_digest'] != item.revision_digest or
            preview['source_snapshot_digest'] != item.source_snapshot_digest or
            preview['variant_snapshot_digest'] != item.variant_snapshot_digest):
        raise PersistenceError('REFERENCE_MISMATCH', 'ablation view differs from frozen release')
    return preview['variant_snapshot']


def register_ablation(store, item: AblationSpec, *, expected_revision: int):
    if not isinstance(item, AblationSpec):
        raise ValueError('expected AblationSpec')
    with store._transaction() as connection:
        row = store._require_project_row(connection, item.project_id)
        store._validate_expected(connection, row, expected_revision, None)
        if not store._gov_policy(connection, item.project_id).permits(item.author_id, 'submit_evaluation', 'ablation_spec'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot submit ablation')
        validate_ablation(store, connection, item)
        try:
            _save(connection, item.project_id, item.ablation_id, item.RECORD_TYPE, item.to_dict())
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'ablation already exists') from exc
        store._gov_bump(connection, row)
    return item


def approved_ablation_snapshot(store, project_id, config, release, *, allow_paired_test=False):
    identifier = config.versions.get('ablation_spec_id')
    digest = config.versions.get('ablation_spec_digest')
    if identifier is None and digest is None:
        return release.snapshot, None
    if (config.split != 'dev' and not (config.split == 'test' and allow_paired_test)) or type(identifier) is not str or type(digest) is not str:
        raise PersistenceError('SPLIT_ACCESS_DENIED', 'ablations require an approved specification and a paired gate for test')
    with store._read_transaction() as connection:
        item = _load(connection, project_id, identifier, 'ablation_spec')
        if item.digest_sha256 != digest or item.release_id != release.release_id or item.release_digest != release.digest_sha256:
            raise PersistenceError('REFERENCE_MISMATCH', 'ablation does not match release and configuration')
        require_approved(store, connection, project_id, identifier, digest, 'ablation_spec')
        return validate_ablation(store, connection, item), item
