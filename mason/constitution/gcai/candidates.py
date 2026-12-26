"""Materialize selected GCAI alternatives with validated human provenance."""
from dataclasses import replace
from mason.contracts.canonical import canonical_sha256
from ..core.models import Candidate, CandidateStatus, ContentType, Origin, OriginKind
from ..persistence.errors import PersistenceError
from ..persistence.ports import EntityBatch
from .inputs import _load, read_train_inputs


def candidates_for(protocol):
    result = []
    for h in protocol['hypotheses']:
        kind = OriginKind.FEEDBACK if h['channel'] == 'contextual' else OriginKind.VALUE_INDUCTION
        origin = Origin(kind=kind, generator_run_id=h['run_id'],
                        feedback_ids=tuple(item[0] for item in h['support']) if kind is OriginKind.FEEDBACK else ())
        result.append(Candidate(candidate_id='gcai-candidate-' + canonical_sha256({'protocol': protocol['artifact_id'], 'hypothesis': h['hypothesis_id']}),
            project_id=protocol['project_id'], origin=origin, suggested_statement=h['statement'],
            suggested_type=ContentType.VALUE if kind is OriginKind.VALUE_INDUCTION else None,
            suggested_scope=h['scope'], conditions=tuple(h['conditions']), exceptions=tuple(h['exceptions']),
            doubts=(h['uncertainty'],), schema_version='1.1'))
    return tuple(result)


def validate_gcai_candidates(store, project_id, candidates, expected_digest):
    if not candidates:
        return {}
    with store._read_transaction() as connection:
        rows = connection.execute("SELECT artifact_id FROM gcai_artifacts WHERE project_id=? AND artifact_type='gcai_comparison_protocol'", (project_id,)).fetchall()
        protocols = [_load(connection, project_id, row['artifact_id'], 'gcai_comparison_protocol') for row in rows]
    index = {}
    for protocol in protocols:
        for candidate, hypothesis in zip(candidates_for(protocol), protocol['hypotheses']):
            index[candidate.candidate_id] = (candidate, hypothesis, protocol)
    validated = {}
    for item in candidates:
        entry = index.get(item.candidate_id)
        if entry is None:
            continue
        expected, hypothesis, protocol = entry
        if expected_digest is None or replace(item, status=CandidateStatus.PROPOSED) != expected:
            raise PersistenceError('REFERENCE_MISMATCH', 'GCAI candidate differs from its frozen hypothesis')
        manifest, reasons, statements = read_train_inputs(store, project_id=project_id,
            input_id=protocol['input_id'], actor_id=protocol['actor_id'])
        if canonical_sha256(manifest) != protocol['input_digest']:
            raise PersistenceError('STALE_REVISION', 'GCAI inputs changed')
        from mason.contracts.canonical import sha256_bytes
        available = ({a.annotation_id: (a.annotation_id, a.digest_sha256, sha256_bytes(a.reason.encode('utf-8')))
                      for _, a in reasons} if hypothesis['channel'] == 'contextual' else
                     {s.statement_id: (s.statement_id, s.digest_sha256, sha256_bytes(s.text.encode('utf-8')))
                      for s in statements})
        for ref in hypothesis['support'] + hypothesis['counterexamples']:
            if tuple(ref) != available.get(ref[0]):
                raise PersistenceError('REFERENCE_MISMATCH', 'GCAI provenance is no longer authorized train input')
        validated[item.candidate_id] = {'project_id': project_id, 'candidate_id': item.candidate_id,
            'protocol_id': protocol['artifact_id'], 'protocol_digest': canonical_sha256(protocol),
            'hypothesis_id': hypothesis['hypothesis_id'], 'hypothesis_digest': canonical_sha256(hypothesis),
            'channel': hypothesis['channel'], 'support': hypothesis['support'],
            'counterexamples': hypothesis['counterexamples']}
    return validated


def materialize(store, *, project_id, protocol_id, expected_digest):
    with store._read_transaction() as connection:
        protocol = _load(connection, project_id, protocol_id, 'gcai_comparison_protocol')
    candidates = candidates_for(protocol)
    if not candidates:
        raise ValueError('no GCAI candidates')
    return store.commit(project_id, EntityBatch(candidates=candidates), expected_digest=expected_digest)


def get_candidate_link(store, *, project_id, candidate_id, actor_id):
    from mason.contracts.canonical import parse_json_object, sha256_bytes
    with store._read_transaction() as connection:
        row = connection.execute('SELECT canonical_json,digest_sha256 FROM gcai_candidate_links WHERE project_id=? AND candidate_id=?',
                                 (project_id, candidate_id)).fetchone()
        if row is None or sha256_bytes(bytes(row['canonical_json'])) != row['digest_sha256']:
            raise PersistenceError('ENTITY_NOT_FOUND', 'GCAI candidate link unavailable')
        link = parse_json_object(bytes(row['canonical_json']))
        protocol = _load(connection, project_id, link['protocol_id'], 'gcai_comparison_protocol')
        if protocol['actor_id'] != actor_id:
            raise PersistenceError('GOVERNANCE_DENIED', 'GCAI candidate link actor mismatch')
    candidate = store.get_candidate(project_id, candidate_id)
    validated = validate_gcai_candidates(store, project_id, (candidate,), store.get_state(project_id).digest_sha256)
    if validated.get(candidate_id) != link:
        raise PersistenceError('REFERENCE_MISMATCH', 'candidate link no longer matches provenance')
    return link
