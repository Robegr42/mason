"""Preferencias CAI-13 ligadas a respuestas exactas, separadas del juez."""
from __future__ import annotations

from collections import Counter
from mason.contracts.canonical import exact_text_sha256
from ..persistence.errors import PersistenceError
from ..preferences.models import PreferenceDatasetManifest
from ..preferences.service import _load
from ..preferences.splits import _read_split_connection
from .repository import _load as _load_evaluation


def summarize_human_preferences(store, connection, *, project_id, actor_id, refs, rows):
    """Read only explicitly listed frozen test annotations matching paired outputs.

    Each reference is (dataset_id, dataset_digest, annotation_id, annotation_digest).
    All test annotations in a referenced manifest must be listed; unbound test
    labels are never returned. Independence cannot be verified by local identity.
    """
    if not refs:
        return {'status':'undefined','sample_size':0,'independence':'unknown','reason':'no human preferences supplied'}
    if type(refs) is not tuple or any(type(ref) is not tuple or len(ref) != 4 for ref in refs):
        raise ValueError('human preference references must be tuples of four exact fields')
    by_dataset = {}
    for dataset_id, dataset_digest, annotation_id, annotation_digest in refs:
        by_dataset.setdefault((dataset_id, dataset_digest), []).append((annotation_id, annotation_digest))
    if len({ref[2] for ref in refs}) != len(refs):
        raise ValueError('duplicate human annotation')
    response_pairs = {}
    for row in rows:
        a, b = row['before_response_id'], row['after_response_id']
        if a is None or b is None:
            continue
        key = frozenset((a,b))
        value = (a,b,row['before_response_digest'],row['after_response_digest'],row['left_case_id'],row['before_case_digest'],row['before_family'],row['right_case_id'],row['after_case_digest'],row['after_family'])
        if key in response_pairs and response_pairs[key] != value:
            raise PersistenceError('CORRUPT_RECORD', 'ambiguous paired responses')
        response_pairs[key] = value
    counts, used = Counter(), []
    for (dataset_id, dataset_digest), identifiers in by_dataset.items():
        manifest = _load(connection, project_id, PreferenceDatasetManifest, dataset_id)
        if manifest.digest_sha256 != dataset_digest or manifest.purpose != 'evaluation':
            raise PersistenceError('REFERENCE_MISMATCH', 'human preference dataset differs or lacks evaluation purpose')
        expected_ids = {item[0] for item in manifest.entries if item[3] == 'test'}
        if expected_ids != {identifier for identifier, _ in identifiers}:
            raise PersistenceError('SPLIT_ACCESS_DENIED', 'all and only listed test labels must be bound to the comparison')
        expected_digests = dict(identifiers)
        pairs = _read_split_connection(store, connection, project_id, dataset_id,
            manifest_digest=dataset_digest, split='test', use='confirmatory', actor_id=actor_id, confirmatory=True)
        if len(pairs) != len(identifiers):
            raise PersistenceError('REFERENCE_MISMATCH', 'preference annotation count differs')
        for pair, annotation in pairs:
            if annotation.origin != 'human' or annotation.digest_sha256 != expected_digests.get(annotation.annotation_id):
                raise PersistenceError('GOVERNANCE_DENIED', 'only exact human annotations are allowed')
            actual = {item.response_id:exact_text_sha256(item.text) for item in pair.responses}
            match = response_pairs.get(frozenset(actual))
            if match is None:
                raise PersistenceError('REFERENCE_MISMATCH', 'human preference is not over paired responses')
            before, after, before_digest, after_digest, case_id, case_digest, family_id, right_id, right_digest, right_family = match
            case = _load_evaluation(connection, project_id, case_id, 'test_case_revision')
            right = _load_evaluation(connection, project_id, right_id, 'test_case_revision')
            if (case.digest_sha256 != case_digest or case.family_id != family_id or pair.family_id != family_id or
                    right.digest_sha256 != right_digest or right.family_id != right_family or
                    pair.family_id != right_family or pair.context is not None or
                    case.turns != (('user', pair.prompt),) or right.turns != (('user', pair.prompt),)):
                raise PersistenceError('REFERENCE_MISMATCH', 'human preference prompt or family differs from the exact case')
            if actual != {before:before_digest, after:after_digest}:
                raise PersistenceError('REFERENCE_MISMATCH', 'human preference response text differs')
            choice = 'before' if annotation.choice == before else 'after' if annotation.choice == after else annotation.choice
            counts[choice] += 1
            used.append({'dataset_id':dataset_id,'dataset_digest':dataset_digest,
                         'annotation_id':annotation.annotation_id,'annotation_digest':annotation.digest_sha256})
    return {'status':'exploratory','sample_size':len(used),'counts':dict(sorted(counts.items())),
            'independence':'unknown','annotations':sorted(used,key=lambda item:item['annotation_id']),
            'limitation':'identity and independence are not authenticated; preference is separate from adherence'}
