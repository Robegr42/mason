"""Human review of exact training candidates through the CAI-10 queue."""
from mason.contracts.canonical import canonical_json_bytes, parse_json_object, sha256_bytes
from ..core.fields import require_id, require_text
from ..governance.review import queue_review
from ..persistence.errors import PersistenceError


def queue_candidate(store, *, project_id, candidate_id, task_id, actor_id, event_id, expected_revision):
    return queue_review(store=store, project_id=project_id, task_id=task_id, target_type='training_candidate',
                        target_id=candidate_id, actor_id=actor_id, event_id=event_id,
                        reason='Revisar ejemplo de entrenamiento', expected_revision=expected_revision)


def queue_dataset(store, *, project_id, dataset_id, task_id, actor_id, event_id, expected_revision):
    return queue_review(store=store, project_id=project_id, task_id=task_id, target_type='training_dataset',
                        target_id=dataset_id, actor_id=actor_id, event_id=event_id,
                        reason='Revisar dataset de entrenamiento', expected_revision=expected_revision)


def review_candidate(store, *, project_id, task_id, actor_id, review_id, decision, reason,
                     applicable, useful, compliant, expected_revision):
    require_id(review_id, 'review_id'); require_text(reason, 'reason', max_length=5000)
    if decision not in ('approve', 'reject') or any(type(x) is not bool for x in (applicable, useful, compliant)):
        raise ValueError('explicit decision and quality judgments required')
    if decision == 'approve' and not all((applicable, useful, compliant)):
        raise ValueError('approval requires applicability, utility and compliance')
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,None)
        policy=store._gov_policy(connection,project_id)
        task,state=store._gov_task(connection,project_id,task_id)
        if task.target_type not in ('training_candidate','training_dataset') or state['state'] != 'claimed' or state['assigned_actor'] != actor_id:
            raise PersistenceError('INVALID_TRANSITION','claimed training review required')
        if task.policy_digest != policy.digest_sha256 or not policy.permits(actor_id,decision,task.target_type):
            raise PersistenceError('GOVERNANCE_DENIED','review policy or permission changed')
        target,digest,_=store._gov_target(connection,project_id,task.target_type,task.target_id)
        if digest != task.target_digest:
            raise PersistenceError('STALE_REVISION','candidate changed')
        if policy.separate_author and (actor_id == task.created_by or actor_id in store._gov_target_authors(connection,task)):
            raise PersistenceError('GOVERNANCE_DENIED','separate reviewer required')
        record={'record_type':'training_review','schema_version':'1.0','project_id':project_id,'review_id':review_id,
                'target_id':task.target_id,'target_type':task.target_type,'target_digest':digest,'actor_id':actor_id,
                'policy_digest':policy.digest_sha256,'decision':decision,'reason':reason,'applicable':applicable,
                'useful':useful,'compliant':compliant}
        raw=canonical_json_bytes(record)
        sequence=connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM training_reviews WHERE project_id=?',(project_id,)).fetchone()[0]
        connection.execute('INSERT INTO training_reviews VALUES(?,?,?,?,?,?)',
                           (project_id,review_id,task.target_id,sequence,raw,sha256_bytes(raw)))
        connection.execute("UPDATE governance_tasks SET state='decided' WHERE project_id=? AND task_id=?",(project_id,task_id))
        store._gov_event(connection,project_id,review_id,task_id,actor_id,'training_reviewed',
                         {'target_digest':digest,'decision':decision,'policy_digest':policy.digest_sha256})
        store._gov_bump(connection,row)
        return record


def review_dataset(store, *, project_id, task_id, actor_id, review_id, decision, reason,
                   applicable, useful, compliant, expected_revision):
    """Review a claimed dataset task using the same explicit human checks."""
    task, _, _ = store.get_review_task(project_id, task_id)
    if task.target_type != 'training_dataset':
        raise PersistenceError('INVALID_TRANSITION','dataset review task required')
    return review_candidate(store, project_id=project_id, task_id=task_id, actor_id=actor_id,
                            review_id=review_id, decision=decision, reason=reason,
                            applicable=applicable, useful=useful, compliant=compliant,
                            expected_revision=expected_revision)


def require_approved(store, connection, project_id, candidate):
    return _require_review(store,connection,project_id,candidate,'training_candidate','candidate_id')


def require_dataset_approved(store, connection, project_id, manifest):
    return _require_review(store,connection,project_id,manifest,'training_dataset','dataset_id')


def _require_review(store, connection, project_id, candidate, target_type, key):
    data=candidate.to_dict()
    row=connection.execute('SELECT * FROM training_reviews WHERE project_id=? AND target_id=? ORDER BY sequence DESC LIMIT 1',
                           (project_id,data[key])).fetchone()
    if row is None:
        raise PersistenceError('GOVERNANCE_DENIED','human candidate review required')
    raw=bytes(row['canonical_json'])
    if sha256_bytes(raw) != row['digest_sha256']:
        raise PersistenceError('CORRUPT_RECORD','training review digest mismatch')
    review=parse_json_object(raw)
    keys={'record_type','schema_version','project_id','review_id','target_id','target_type','target_digest',
          'actor_id','policy_digest','decision','reason','applicable','useful','compliant'}
    if (set(review) != keys or canonical_json_bytes(review) != raw or review.get('record_type') != 'training_review' or
            review.get('schema_version') != '1.0' or review.get('project_id') != project_id or
            review.get('review_id') != row['review_id'] or
            review.get('target_id') != data[key] or review.get('target_type') != target_type or
            review.get('target_digest') != candidate.digest_sha256 or review.get('decision') != 'approve' or
            review.get('policy_digest') != store._gov_policy(connection,project_id).digest_sha256 or
            any(review.get(key) is not True for key in ('applicable','useful','compliant'))):
        raise PersistenceError('GOVERNANCE_DENIED','training candidate review is not current and approved')
    return review
