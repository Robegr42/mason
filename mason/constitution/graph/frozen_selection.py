"""Freeze and review a graph-selected release view before test exposure."""
from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass
import sqlite3
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_hash, require_id
from ..evaluation.repository import _load, _save
from ..evaluation.review import require_approved
from ..evaluation.splits import _read_validated
from ..evaluation.protocol import _check_prior_test_exposures
from ..inference.models import PromptSelectionPolicy
from ..persistence.errors import PersistenceError
from ..releases.service import get_release
from .selection import GraphSelectionPolicy, projection_from_splits, propose


@dataclass(frozen=True, slots=True)
class FrozenGraphSelection:
    canonical: bytes

    def __post_init__(self):
        data = parse_json_object(self.canonical)
        keys = {'record_type','schema_version','project_id','selection_id','author_id','visibility',
                'release_id','release_digest','dataset_id','dataset_digest','prompt_policy',
                'graph_policy','observations_digest','selected_refs','variant_digest','report'}
        if set(data) != keys or data['record_type'] != 'graph_selection' or data['schema_version'] != '1.0' or data['visibility'] != 'project' or canonical_json_bytes(data) != self.canonical:
            raise ValueError('invalid frozen selection')
        for k in ('project_id','selection_id','author_id','release_id','dataset_id'):
            require_id(data[k], k)
        for k in ('release_digest','dataset_digest','observations_digest','variant_digest'):
            require_hash(data[k], k)
        PromptSelectionPolicy.from_dict(data['prompt_policy'])
        GraphSelectionPolicy(**data['graph_policy'])
        refs = data['selected_refs']
        if type(refs) is not list or any(type(x) is not list or len(x) != 2 for x in refs) or len({x[0] for x in refs}) != len(refs):
            raise ValueError('invalid selected revisions')
        for rid, digest in refs:
            require_id(rid, 'revision_id'); require_hash(digest, 'revision_digest')

    @classmethod
    def from_dict(cls, data): return cls(canonical_json_bytes(data))
    def to_dict(self): return parse_json_object(self.canonical)
    @property
    def digest_sha256(self): return sha256_bytes(self.canonical)
    @property
    def author_id(self): return self.to_dict()['author_id']
    @property
    def visibility(self): return 'project'


def _variant(snapshot, selected):
    result = deepcopy(snapshot)
    for section in result['composition']['sections']:
        section['entries'] = [entry for entry in section['entries'] if entry.get('basis') != 'approved_revision' or entry.get('revision_id') in selected]
    result['relations'] = [r for r in result.get('relations', []) if r.get('from_revision_id') in selected and r.get('to_revision_id') in selected]
    return result


def _calculate(store, connection, *, project_id, release_id, release_digest, dataset_id, dataset_digest, actor_id, prompt_policy, graph_policy):
    policy = store._gov_policy(connection, project_id)
    if not policy.permits(actor_id, 'read_evaluation', 'eval_dataset'):
        raise PersistenceError('GOVERNANCE_DENIED', 'selection cannot read evaluation cases')
    release = get_release(store, project_id, release_id)
    dataset = _load(connection, project_id, dataset_id, 'eval_dataset')
    if release.digest_sha256 != release_digest or canonical_sha256(dataset) != dataset_digest or dataset['release_id'] != release_id or dataset['release_digest'] != release_digest:
        raise PersistenceError('REFERENCE_MISMATCH', 'release or dataset mismatch')
    if connection.execute("SELECT 1 FROM release_events WHERE project_id=? AND release_id=? AND event_type='withdrawn'", (project_id, release_id)).fetchone():
        raise PersistenceError('STALE_REVISION', 'release withdrawn')
    splits = [(split, _read_validated(store, connection, dataset, split)) for split in ('train','dev')]
    obs = projection_from_splits(splits, release_id=release_id, release_digest=release_digest)
    proposal = propose(release.snapshot, prompt_policy, graph_policy, obs)
    refs = [[c.revision_id,c.entry.revision_digest_sha256] for c in proposal['selection'].selected]
    return dataset, proposal['observations_digest'], refs, _variant(release.snapshot, {r[0] for r in refs}), proposal['report']


def validate_selection(store, connection, item):
    data = item.to_dict()
    dataset, digest, refs, variant, report = _calculate(store, connection, project_id=data['project_id'],
        release_id=data['release_id'], release_digest=data['release_digest'], dataset_id=data['dataset_id'],
        dataset_digest=data['dataset_digest'], actor_id=data['author_id'],
        prompt_policy=PromptSelectionPolicy.from_dict(data['prompt_policy']), graph_policy=GraphSelectionPolicy(**data['graph_policy']))
    if digest != data['observations_digest'] or refs != data['selected_refs'] or canonical_sha256(variant) != data['variant_digest'] or report != data['report']:
        raise PersistenceError('STALE_REVISION', 'selection inputs or output changed')
    return variant


def freeze_selection(store, *, project_id, selection_id, author_id, release_id, release_digest,
                     dataset_id, dataset_digest, prompt_policy, graph_policy, expected_revision):
    require_id(selection_id, 'selection_id')
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, None)
        if not store._gov_policy(connection, project_id).permits(author_id, 'submit_evaluation', 'graph_selection'):
            raise PersistenceError('GOVERNANCE_DENIED', 'selection submission denied')
        dataset, digest, refs, variant, report = _calculate(store, connection, project_id=project_id, release_id=release_id,
            release_digest=release_digest, dataset_id=dataset_id, dataset_digest=dataset_digest, actor_id=author_id,
            prompt_policy=prompt_policy, graph_policy=graph_policy)
        _check_prior_test_exposures(store, connection, project_id, author_id, (dataset,))
        item = FrozenGraphSelection.from_dict({'record_type':'graph_selection','schema_version':'1.0',
            'project_id':project_id,'selection_id':selection_id,'author_id':author_id,'visibility':'project',
            'release_id':release_id,'release_digest':release_digest,'dataset_id':dataset_id,'dataset_digest':dataset_digest,
            'prompt_policy':prompt_policy.to_dict(), 'graph_policy':{'policy_id':graph_policy.policy_id,
            'version':graph_policy.version,'max_optional':graph_policy.max_optional}, 'observations_digest':digest,
            'selected_refs':refs,'variant_digest':canonical_sha256(variant),'report':report})
        try:
            _save(connection,project_id,selection_id,'graph_selection',item.to_dict())
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY','selection already exists') from exc
        store._gov_bump(connection,row)
    return item


def approved_graph_snapshot(store, project_id, config, release, *, allow_paired_test=False):
    identifier = config.versions.get('graph_selection_id')
    digest = config.versions.get('graph_selection_digest')
    if identifier is None and digest is None:
        return release.snapshot, None
    if (config.split != 'dev' and not (config.split == 'test' and allow_paired_test)) or type(identifier) is not str or type(digest) is not str:
        raise PersistenceError('SPLIT_ACCESS_DENIED', 'graph selection requires paired test gate')
    with store._read_transaction() as connection:
        item = _load(connection, project_id, identifier, 'graph_selection')
        data = item.to_dict()
        if item.digest_sha256 != digest or data['release_id'] != config.release_id or data['release_digest'] != config.release_digest or data['dataset_id'] != config.dataset_id or data['dataset_digest'] != config.dataset_digest or data['prompt_policy'] != config.policy.to_dict():
            raise PersistenceError('REFERENCE_MISMATCH', 'selection differs from config')
        require_approved(store, connection, project_id, identifier, digest, 'graph_selection')
        return validate_selection(store, connection, item), item
