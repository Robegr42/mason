"""Register and evaluate exact reviewed translations under local governance."""
from __future__ import annotations

import sqlite3
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..persistence.errors import PersistenceError
from ..governance.review import queue_review
from ..evaluation.review import require_approved
from .models import FormalizationRecord
from .solver import evaluate


def load(connection, project_id, identifier):
    row = connection.execute("SELECT * FROM evaluation_artifacts WHERE project_id=? AND artifact_id=? AND artifact_type='formalization_record'", (project_id, identifier)).fetchone()
    if row is None:
        raise PersistenceError('ENTITY_NOT_FOUND', 'formalization not found')
    raw = bytes(row['canonical_json'])
    try:
        data = parse_json_object(raw)
        record = FormalizationRecord.from_dict(data)
        if sha256_bytes(raw) != row['digest_sha256'] or canonical_json_bytes(record.to_dict()) != raw or record.project_id != project_id or record.formalization_id != identifier:
            raise ValueError('record mismatch')
    except (ValueError, TypeError, KeyError) as exc:
        raise PersistenceError('CORRUPT_RECORD', 'invalid formalization') from exc
    return record


def validate_current(store, connection, record):
    revision, digest, _ = store._gov_target(connection, record.project_id, 'principle_revision', record.revision_id)
    if (digest != record.revision_digest or revision.review_status.value != 'approved' or
        revision.text != record.text or canonical_sha256(revision.scope.to_dict()) != record.scope_digest or
        revision.conditions != record.conditions or revision.exceptions != record.exceptions):
        raise PersistenceError('STALE_REVISION', 'formalization does not match the current approved revision')
    return revision


def register(store, record, *, expected_revision, expected_digest=None):
    if not isinstance(record, FormalizationRecord):
        raise ValueError('expected FormalizationRecord')
    with store._transaction() as connection:
        row = store._require_project_row(connection, record.project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        if not store._gov_policy(connection, record.project_id).permits(record.author_id, 'submit_evaluation', 'formalization'):
            raise PersistenceError('GOVERNANCE_DENIED', 'formalization submission not authorized')
        validate_current(store, connection, record)
        try:
            raw = canonical_json_bytes(record.to_dict())
            connection.execute('INSERT INTO evaluation_artifacts(project_id,artifact_id,artifact_type,canonical_json,digest_sha256) VALUES(?,?,?,?,?)', (record.project_id, record.formalization_id, 'formalization_record', raw, sha256_bytes(raw)))
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'formalization already exists') from exc
        store._gov_bump(connection, row)
    return record


def queue_formalization(store, *, project_id, formalization_id, task_id, actor_id, event_id, expected_revision):
    return queue_review(store=store, project_id=project_id, target_type='formalization', target_id=formalization_id,
                        task_id=task_id, actor_id=actor_id, event_id=event_id, expected_revision=expected_revision,
                        reason='Revisar fidelidad de la formalización')


def evaluate_reviewed(store, project_id, identifiers, *, shared_predicates=(), max_variables=16, max_assignments=65536, timeout_seconds=1.0):
    if type(identifiers) is not tuple or not identifiers or len(set(identifiers)) != len(identifiers):
        raise ValueError('unique formalization identifiers required')
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        records = tuple(load(connection, project_id, identifier) for identifier in identifiers)
        for record in records:
            validate_current(store, connection, record)
            require_approved(store, connection, project_id, record.formalization_id, record.digest_sha256, 'formalization')
        if any(record.formula is None for record in records):
            return evaluate(None, (), max_variables=max_variables, max_assignments=max_assignments, timeout_seconds=timeout_seconds)
        counts = {p: sum(p in record.predicates for record in records) for record in records for p in record.predicates}
        if type(shared_predicates) is not tuple or len(set(shared_predicates)) != len(shared_predicates) or {p for p, n in counts.items() if n > 1} != set(shared_predicates):
            raise ValueError('shared predicates must be declared exactly')
        predicates = tuple(sorted(counts))
        return evaluate(tuple(record.formula for record in records), predicates, max_variables=max_variables,
                        max_assignments=max_assignments, timeout_seconds=timeout_seconds)


def record_analysis(store, project_id, result_id, identifiers, *, actor_id, expected_revision,
                    expected_digest=None, shared_predicates=(), assumptions=(), max_variables=16,
                    max_assignments=65536, timeout_seconds=1.0,
                    conflict_run_id=None, analysis_id=None, witness_id=None, case_id=None):
    """Persist a provisional result atomically with current inputs and reviews.

    Shared predicate names across translations must be explicitly declared by
    the caller. Declaring them is an analytical assumption, not authority.
    """
    from ..core.fields import require_id
    require_id(result_id, 'result_id')
    require_id(actor_id, 'actor_id')
    if type(identifiers) is not tuple or not identifiers or len(set(identifiers)) != len(identifiers):
        raise ValueError('unique formalizations required')
    if type(shared_predicates) is not tuple or any(type(x) is not str or not x for x in shared_predicates) or len(set(shared_predicates)) != len(shared_predicates):
        raise ValueError('invalid shared predicate assumptions')
    if type(assumptions) is not tuple or any(type(x) is not tuple or len(x) != 2 or type(x[0]) is not str or type(x[1]) is not bool for x in assumptions) or len({x[0] for x in assumptions}) != len(assumptions):
        raise ValueError('invalid assumptions')
    conflict_context = None
    references = (conflict_run_id, analysis_id, witness_id)
    if case_id is not None and not all(x is not None for x in references):
        raise ValueError('case requires conflict and witness references')
    if any(x is not None for x in references):
        if any(type(x) is not str or not x for x in references):
            raise ValueError('complete conflict references required')
        from ..conflicts.service import load_conflict_result, conflict_run_is_current
        state = store.get_state(project_id)
        if state.revision != expected_revision or (expected_digest is not None and state.digest_sha256 != expected_digest):
            raise PersistenceError('STALE_REVISION', 'project changed')
        run = load_conflict_result(store, project_id, conflict_run_id)
        if not conflict_run_is_current(store, run, policy_sha256=run.policy_sha256):
            raise PersistenceError('STALE_REVISION', 'conflict analysis is historical')
        analysis = next ( (a for a in run.analyses if a.analysis_id == analysis_id), None)
        witness = store.get_conflict_witness(project_id, witness_id)
        if analysis is None or witness.run_id != conflict_run_id or witness.witness.analysis_id != analysis_id or witness.witness.validity != 'valid' or witness.schema_version != '1.1':
            raise PersistenceError('REFERENCE_MISMATCH', 'valid conflict witness required')
        conflict_context = {'run_id': conflict_run_id, 'run_digest': run.digest_sha256,
                            'analysis_id': analysis_id, 'analysis_digest': canonical_sha256(analysis.to_dict()),
                            'witness_id': witness_id, 'witness_digest': canonical_sha256(witness.to_dict()),
                            'witness': witness.to_dict(),
                            'interpretation': 'formal assumptions are not automatically mapped to witness prose'}
        expected_digest = state.digest_sha256
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        policy = store._gov_policy(connection, project_id)
        if not policy.roles_for(actor_id):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor is not assigned')
        records = tuple(load(connection, project_id, identifier) for identifier in identifiers)
        if conflict_context is not None and set((x.revision_id, x.revision_digest) for x in records) != set(zip(analysis.revision_ids, analysis.revision_digests)):
            raise PersistenceError('REFERENCE_MISMATCH', 'formalizations differ from conflict revisions')
        if case_id is not None:
            case, case_digest, _ = store._gov_target(connection, project_id, 'case', case_id)
            if case.conflict_id != analysis.conflict_id or case.witness_id != witness_id or not set(zip(analysis.revision_ids, analysis.revision_digests)) <= set(case.revision_refs) or store._gov_case_children(connection, project_id, case_id):
                raise PersistenceError('REFERENCE_MISMATCH', 'human case differs or is historical')
            conflict_context['human_case'] = {'case_id':case_id, 'case_digest':case_digest, 'outcome':case.outcome}
        reviews = []
        for item in records:
            validate_current(store, connection, item)
            review = require_approved(store, connection, project_id, item.formalization_id, item.digest_sha256, 'formalization')
            reviews.append((review['review_id'], canonical_sha256(review)))
        counts = {predicate: sum(predicate in item.predicates for item in records)
                  for item in records for predicate in item.predicates}
        if {key for key, count in counts.items() if count > 1} != set(shared_predicates):
            raise ValueError('shared predicates must be declared exactly')
        predicates = tuple(sorted(counts))
        if any(name not in counts for name, _ in assumptions):
            raise ValueError('unknown assumption predicate')
        formulas = None if any(item.formula is None for item in records) else tuple(item.formula for item in records)
        if formulas is not None:
            formulas += tuple(('var', name) if value else ('not', ('var', name)) for name, value in assumptions)
        result = evaluate(formulas, predicates, max_variables=max_variables,
                          max_assignments=max_assignments, timeout_seconds=timeout_seconds)
        artifact = {'record_type':'formalization_result', 'schema_version':'1.0', 'project_id':project_id,
                    'result_id':result_id, 'actor_id':actor_id, 'policy_digest':policy.digest_sha256,
                    'formalizations':[[item.formalization_id,item.digest_sha256] for item in records],
                    'revisions':[[item.revision_id,item.revision_digest] for item in records],
                    'reviews':[list(item) for item in reviews], 'shared_predicates':list(shared_predicates), 'assumptions':[list(item) for item in assumptions],
                    'conflict_context':conflict_context, 'status':result.status, 'witness':None if result.witness is None else [list(x) for x in result.witness],
                    'examined':result.examined, 'reason':result.reason, 'solver':result.solver,
                    'limits':{'max_variables':result.max_variables, 'max_assignments':result.max_assignments,
                              'timeout_seconds':result.timeout_seconds}, 'normative_effect':'none'}
        raw = canonical_json_bytes(artifact)
        try:
            connection.execute('INSERT INTO formalization_results VALUES(?,?,?,?)',
                               (project_id, result_id, raw, sha256_bytes(raw)))
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'result already exists') from exc
        store._gov_bump(connection, row)
        return artifact


def get_result(store, project_id, result_id):
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        row = connection.execute('SELECT canonical_json,digest_sha256 FROM formalization_results WHERE project_id=? AND result_id=?', (project_id,result_id)).fetchone()
        if row is None:
            raise PersistenceError('ENTITY_NOT_FOUND', 'result not found')
        raw = bytes(row['canonical_json'])
        try:
            data = parse_json_object(raw)
            if sha256_bytes(raw) != row['digest_sha256'] or canonical_json_bytes(data) != raw or data.get('project_id') != project_id or data.get('result_id') != result_id or data.get('record_type') != 'formalization_result':
                raise ValueError('invalid result')
        except (ValueError, TypeError, KeyError) as exc:
            raise PersistenceError('CORRUPT_RECORD', 'invalid result') from exc
        return data
