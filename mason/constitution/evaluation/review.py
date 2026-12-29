"""Human evaluation-artifact review via the CAI-10 task queue."""
from mason.contracts.canonical import canonical_json_bytes, parse_json_object, sha256_bytes
from ..core.fields import require_id, require_text
from ..persistence.errors import PersistenceError
from ..governance.review import queue_review


def queue_artifact(store, *, project_id, artifact_id, artifact_type, task_id, actor_id, event_id, expected_revision):
    if artifact_type not in ('eval_case','eval_rubric','failure_attribution','case_alignment','pre_split_alignment','ablation_spec','formalization','graph_selection'): raise ValueError('unsupported evaluation target')
    return queue_review(store=store,project_id=project_id,task_id=task_id,target_type=artifact_type,target_id=artifact_id,
                        actor_id=actor_id,event_id=event_id,reason='Revisar artefacto de evaluación',expected_revision=expected_revision)


def review(store, *, project_id, task_id, actor_id, review_id, decision, reason, objections=(), expected_revision):
    require_id(review_id,'review_id'); require_text(reason,'reason',max_length=5000)
    if decision not in ('approve','reject') or type(objections) is not tuple: raise ValueError('invalid evaluation review')
    for objection in objections: require_text(objection,'objection',max_length=2000)
    if decision=='approve' and objections: raise ValueError('approval cannot have unresolved objections')
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,None)
        policy=store._gov_policy(connection,project_id)
        task,state=store._gov_task(connection,project_id,task_id)
        if task.target_type not in ('eval_case','eval_rubric','failure_attribution','case_alignment','pre_split_alignment','ablation_spec','formalization','graph_selection') or state['state']!='claimed' or state['assigned_actor']!=actor_id:
            raise PersistenceError('INVALID_TRANSITION','claimed evaluation task required')
        if task.policy_digest!=policy.digest_sha256 or not policy.permits(actor_id,decision,task.target_type):
            raise PersistenceError('GOVERNANCE_DENIED','review permission or policy changed')
        target,digest,_=store._gov_target(connection,project_id,task.target_type,task.target_id)
        if digest!=task.target_digest: raise PersistenceError('STALE_REVISION','evaluation target changed')
        if target.visibility == 'private' and actor_id != target.author_id:
            raise PersistenceError('GOVERNANCE_DENIED','private evaluation artifact is not visible')
        if policy.separate_author and actor_id in (target.author_id,task.created_by):
            raise PersistenceError('GOVERNANCE_DENIED','separate reviewer required')
        seq=connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM evaluation_reviews WHERE project_id=?',(project_id,)).fetchone()[0]
        record={'record_type':'evaluation_review','schema_version':'1.0','project_id':project_id,'review_id':review_id,
                'target_id':task.target_id,'target_type':task.target_type,'target_digest':digest,
                'actor_id':actor_id,'decision':decision,'reason':reason,'objections':list(objections),'policy_digest':policy.digest_sha256}
        raw=canonical_json_bytes(record)
        connection.execute('INSERT INTO evaluation_reviews(project_id,review_id,target_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                           (project_id,review_id,task.target_id,seq,raw,sha256_bytes(raw)))
        connection.execute('UPDATE governance_tasks SET state=? WHERE project_id=? AND task_id=?',('decided',project_id,task_id))
        store._gov_event(connection,project_id,review_id,task_id,actor_id,'evaluation_reviewed',{'target_digest':digest,'decision':decision,'policy_digest':policy.digest_sha256})
        store._gov_bump(connection,row)
        return record


def require_approved(store, connection, project_id, target_id, digest, target_type):
    rows=connection.execute('SELECT canonical_json,digest_sha256 FROM evaluation_reviews WHERE project_id=? AND target_id=? ORDER BY sequence DESC',(project_id,target_id)).fetchall()
    if not rows: raise PersistenceError('GOVERNANCE_DENIED','evaluation artifact lacks human review')
    raw=bytes(rows[0]['canonical_json'])
    if sha256_bytes(raw)!=rows[0]['digest_sha256']: raise PersistenceError('CORRUPT_RECORD','review digest mismatch')
    review=parse_json_object(raw)
    if (review['target_type']!=target_type or review['target_digest']!=digest or review['decision']!='approve' or review['objections'] or
            review['policy_digest']!=store._gov_policy(connection,project_id).digest_sha256):
        raise PersistenceError('GOVERNANCE_DENIED','review is not current and approved')
    return review
