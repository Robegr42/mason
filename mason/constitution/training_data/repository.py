"""CAS-backed local training candidates derived from authorized train inputs."""
from mason.contracts.canonical import canonical_json_bytes, sha256_bytes
from ..core.fields import require_id
from ..persistence.errors import PersistenceError
from .models import TrainingExampleCandidate


def _load_candidate(connection, project_id, candidate_id):
    row = connection.execute('SELECT * FROM training_artifacts WHERE project_id=? AND artifact_id=?',
                             (project_id, candidate_id)).fetchone()
    if row is None or row['artifact_type'] != 'training_candidate':
        raise PersistenceError('ENTITY_NOT_FOUND', 'training candidate unavailable')
    raw = bytes(row['canonical_json'])
    if sha256_bytes(raw) != row['digest_sha256']:
        raise PersistenceError('CORRUPT_RECORD', 'training candidate digest mismatch')
    candidate = TrainingExampleCandidate(raw)
    data = candidate.to_dict()
    if data['project_id'] != project_id or data['candidate_id'] != candidate_id:
        raise PersistenceError('CORRUPT_RECORD', 'training candidate identity mismatch')
    return candidate


def _preference_candidate(store, connection, *, project_id, candidate_id, author_id,
                          dataset_id, dataset_digest, case_revision_id,
                          preference_dataset_id, preference_dataset_digest, annotation_id):
    from ..evaluation.repository import _load as load_evaluation
    from ..evaluation.splits import _read_training_split_connection as read_cases
    from ..preferences.splits import _read_training_split_connection as read_preferences
    from ..preferences.service import _effective_consent
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    cases = read_cases(store, connection, project_id=project_id, dataset_id=dataset_id,
                       dataset_digest=dataset_digest, actor_id=author_id, revision_id=case_revision_id)
    case = next((case for case, _ in cases if case.revision_id == case_revision_id), None)
    if case is None:
        raise PersistenceError('SPLIT_ACCESS_DENIED', 'case is not an authorized train case')
    preferences = read_preferences(store, connection, project_id, preference_dataset_id,
                                   manifest_digest=preference_dataset_digest, actor_id=author_id)
    match = next(((pair, annotation) for pair, annotation in preferences if annotation.annotation_id == annotation_id), None)
    if match is None:
        raise PersistenceError('GOVERNANCE_DENIED', 'training annotation unavailable')
    pair, annotation = match
    if _effective_consent(connection, annotation)[1] != 'project':
        raise PersistenceError('GOVERNANCE_DENIED', 'review requires project-visible annotation')
    from ..gcai.permissions import permitted_statement
    for statement_id, _ in annotation.value_refs:
        permitted_statement(store, connection, project_id, statement_id, author_id, 'training')
    if not annotation.binary_eligible or pair.responses[0].text == pair.responses[1].text:
        raise PersistenceError('INVALID_ENTITY', 'binary preference with distinct responses required')
    user_turns = [text for role, text in case.turns if role == 'user']
    if (pair.family_id != case.family_id or pair.scenario_id != case.case_id or len(user_turns) != 1 or
            pair.prompt != user_turns[0] or pair.context is not None):
        raise PersistenceError('REFERENCE_MISMATCH', 'preference scenario does not match train case')
    spec = _SPECS_BY_APPEND_ATTR['sources']
    source_docs = {store._load_spec_entity_from_row(spec, store._entity_row(connection, spec, project_id, (source, revision))).document_id
                   for source, revision, _ in case.source_refs}
    if pair.document_id is None or pair.document_id not in source_docs:
        raise PersistenceError('REFERENCE_MISMATCH', 'preference document lacks exact case source lineage')
    chosen_id, rejected_id = annotation.binary_choice(pair)
    texts = {item.response_id:item.text for item in pair.responses}
    dataset = load_evaluation(connection, project_id, dataset_id, 'eval_dataset')
    entry = next(e for e in dataset['entries'] if e['revision_id'] == case_revision_id and e['split'] == 'train')
    return TrainingExampleCandidate.from_dict({
        'record_type':'training_example_candidate','schema_version':'1.0','project_id':project_id,
        'candidate_id':candidate_id,'author_id':author_id,'kind':'preferences','split':'train',
        'release_id':case.release_id,'release_digest':case.release_digest,'dataset_id':dataset_id,
        'dataset_digest':dataset_digest,'case_revision_id':case.revision_id,'case_digest':case.digest_sha256,
        'family_id':case.family_id,'scenario_id':case.case_id,'group_digest':entry['group_digest'],
        'source_refs':[list(item) for item in sorted(case.source_refs)],'origin':annotation.origin,
        'preference_dataset_id':preference_dataset_id,'preference_dataset_digest':preference_dataset_digest,
        'preference_pair_id':pair.pair_id,'preference_pair_digest':pair.digest_sha256,
        'annotation_id':annotation.annotation_id,'annotation_digest':annotation.digest_sha256,
        'chosen_response_id':chosen_id,'rejected_response_id':rejected_id,'generation':None,
        'record':{'prompt':pair.prompt,'chosen':texts[chosen_id],'rejected':texts[rejected_id]}})


def register_preference_candidate(store, *, project_id, candidate_id, author_id, dataset_id, dataset_digest,
                                  case_revision_id, preference_dataset_id, preference_dataset_digest,
                                  annotation_id, expected_revision, expected_digest=None):
    for name, value in (('project_id',project_id),('candidate_id',candidate_id),('author_id',author_id)):
        require_id(value,name)
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        if not store._gov_policy(connection,project_id).permits(author_id,'submit_training','training_candidate'):
            raise PersistenceError('GOVERNANCE_DENIED','training submission is not authorized')
        candidate=_preference_candidate(store,connection,project_id=project_id,candidate_id=candidate_id,
            author_id=author_id,dataset_id=dataset_id,dataset_digest=dataset_digest,case_revision_id=case_revision_id,
            preference_dataset_id=preference_dataset_id,preference_dataset_digest=preference_dataset_digest,
            annotation_id=annotation_id)
        connection.execute('INSERT INTO training_artifacts VALUES(?,?,?,?,?)',
                           (project_id,candidate_id,'training_candidate',candidate.canonical,candidate.digest_sha256))
        store._gov_bump(connection,row)
        return candidate


def validate_candidate(store, connection, project_id, candidate_id):
    candidate = _load_candidate(connection, project_id, candidate_id)
    data = candidate.to_dict()
    if data['generation'] is not None:
        from .generation import _generated_candidates
        candidates = _generated_candidates(store,connection,project_id,data['generation']['generation_id'])
        if not any(item.canonical == candidate.canonical for item in candidates):
            raise PersistenceError('STALE_REVISION','generated candidate lineage changed')
        return candidate
    if data['kind'] != 'preferences':
        raise PersistenceError('GOVERNANCE_DENIED', 'unsupported candidate provenance')
    current = _preference_candidate(store,connection,project_id=project_id,candidate_id=candidate_id,
        author_id=data['author_id'],dataset_id=data['dataset_id'],dataset_digest=data['dataset_digest'],
        case_revision_id=data['case_revision_id'],preference_dataset_id=data['preference_dataset_id'],
        preference_dataset_digest=data['preference_dataset_digest'],annotation_id=data['annotation_id'])
    if current.canonical != candidate.canonical:
        raise PersistenceError('STALE_REVISION', 'candidate lineage changed')
    return candidate
