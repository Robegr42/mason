"""Idempotent CAI-10 queue integration and explicit inquiry responses."""
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, sha256_bytes
from ..core.fields import require_id, require_text
from ..persistence.errors import PersistenceError
from ..preferences.models import PreferenceAnnotation
from ..preferences.service import _validate_annotation, _insert
from ..governance.review import queue_review
from ..governance.artifacts import StatementInput, CaseDecision
from .models import ActiveInquiry
from .pool import _load, validate_inquiry


def queue_round(store, *, project_id, round_id, actor_id, expected_revision):
    state=store.get_state(project_id)
    if state.revision != expected_revision: raise PersistenceError('STALE_REVISION','project changed before enqueue')
    with store._read_transaction() as connection:
        round_data=_load(connection,'active_rounds','round_id',project_id,round_id)
        if round_data['actor_id'] != actor_id: raise PersistenceError('GOVERNANCE_DENIED','round actor mismatch')
        from mason.contracts.canonical import parse_json_object
        events=connection.execute('SELECT canonical_json FROM active_events WHERE project_id=?',(project_id,)).fetchall()
        if any((e:=parse_json_object(bytes(r['canonical_json']))).get('record_type')=='active_round_cancelled' and e.get('round_id')==round_id for r in events):
            raise PersistenceError('INVALID_TRANSITION','round was cancelled')
    tasks=[]
    for entry in round_data['selected']:
        with store._read_transaction() as connection:
            inquiry=ActiveInquiry.from_dict(_load(connection,'active_inquiries','inquiry_id',project_id,entry['inquiry_id']))
            validate_inquiry(store,connection,inquiry)
            if inquiry.digest_sha256 != entry['inquiry_digest']:
                raise PersistenceError('STALE_REVISION','selected inquiry changed')
        identifier='active-task-'+canonical_sha256({'round':round_id,'inquiry':entry['inquiry_id']})
        event_id='active-queued-'+canonical_sha256({'task':identifier})
        try:
            task,_,_=store.get_review_task(project_id,identifier)
            if task.target_id != entry['inquiry_id'] or task.target_digest != entry['inquiry_digest']:
                raise PersistenceError('REFERENCE_MISMATCH','existing task differs')
        except PersistenceError as exc:
            if getattr(exc,'code',None) not in ('ENTITY_NOT_FOUND',): raise
            task=queue_review(store=store,project_id=project_id,task_id=identifier,target_type='active_inquiry',
                target_id=entry['inquiry_id'],actor_id=actor_id,event_id=event_id,
                reason='Revisión de pregunta seleccionada en ronda activa',expected_revision=store.get_state(project_id).revision,
                priority=100 if entry['priority_components']['severity']=='critical' else 50)
        tasks.append(task)
    return tuple(tasks)


def respond(store, *, project_id, task_id, actor_id, event_id, reason, expected_revision,
            annotation=None, statement_id=None, case_id=None, decline=False):
    """Close a claimed task with one explicit response or an explicit decline."""
    require_id(event_id,'event_id'); require_text(reason,'reason',max_length=5000)
    if type(decline) is not bool or sum(x is not None for x in (annotation,statement_id,case_id)) + int(decline) != 1:
        raise ValueError('exactly one response or explicit decline is required')
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,None)
        task,state=store._gov_task(connection,project_id,task_id)
        if task.target_type != 'active_inquiry' or state['state'] != 'claimed' or state['assigned_actor'] != actor_id:
            raise PersistenceError('INVALID_TRANSITION','claimed active inquiry required')
        policy=store._gov_policy(connection,project_id)
        if task.policy_digest != policy.digest_sha256 or not policy.permits(actor_id,'answer_inquiry','active_inquiry'):
            raise PersistenceError('GOVERNANCE_DENIED','actor lacks current inquiry permission')
        inquiry=ActiveInquiry.from_dict(_load(connection,'active_inquiries','inquiry_id',project_id,task.target_id))
        validate_inquiry(store,connection,inquiry,actor_id=actor_id)
        if inquiry.digest_sha256 != task.target_digest: raise PersistenceError('STALE_REVISION','inquiry changed')
        if annotation is not None:
            if not isinstance(annotation,PreferenceAnnotation) or inquiry.target_type != 'preference' or annotation.project_id != project_id or annotation.pair_id != inquiry.target_id or annotation.actor_pseudonym != actor_id or 'induction' not in annotation.purposes:
                raise PersistenceError('REFERENCE_MISMATCH','annotation does not answer this inquiry')
            _validate_annotation(store,connection,annotation)
            if not _insert(connection,annotation): raise PersistenceError('DUPLICATE_ENTITY','response already exists')
            ref={'kind':'preference_annotation','id':annotation.annotation_id,'digest':annotation.digest_sha256}
        elif statement_id is not None:
            statement=store._gov_artifact(connection,project_id,statement_id,StatementInput)
            if statement.actor_id != actor_id or not statement.consent:
                raise PersistenceError('GOVERNANCE_DENIED','statement author or consent mismatch')
            store._gov_check_statement_visibility(connection,statement,actor_id,for_edit=False)
            if store._gov_statement_descendants(connection,project_id,statement_id):
                raise PersistenceError('STALE_REVISION','statement was superseded')
            ref={'kind':'statement','id':statement_id,'digest':statement.digest_sha256}
        elif case_id is not None:
            case,case_digest,_=store._gov_target(connection,project_id,'case',case_id)
            if store._gov_case_children(connection,project_id,case_id):
                raise PersistenceError('STALE_REVISION','case was superseded')
            if case.actor_id != actor_id or inquiry.target_type != 'conflict':
                raise PersistenceError('REFERENCE_MISMATCH','case does not answer this conflict')
            conflict,_,_=store._gov_target(connection,project_id,'conflict',inquiry.target_id)
            if not set(conflict.revision_ids) <= {x[0] for x in case.revision_refs}:
                raise PersistenceError('REFERENCE_MISMATCH','case revision references do not cover conflict')
            ref={'kind':'case','id':case_id,'digest':case_digest}
        else:
            ref={'kind':'explicit_decline','id':None,'digest':None}
        event={'record_type':'active_response','schema_version':'1.0','project_id':project_id,'event_id':event_id,
               'inquiry_id':inquiry.inquiry_id,'task_id':task_id,'actor_id':actor_id,'response':ref,'reason':reason}
        sequence=connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM active_events WHERE project_id=?',(project_id,)).fetchone()[0]
        raw=canonical_json_bytes(event)
        connection.execute('INSERT INTO active_events(project_id,event_id,inquiry_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                           (project_id,event_id,inquiry.inquiry_id,sequence,raw,sha256_bytes(raw)))
        connection.execute('UPDATE governance_tasks SET state=? WHERE project_id=? AND task_id=?',('decided',project_id,task_id))
        store._gov_event(connection,project_id,event_id,task_id,actor_id,'active_answered',{'response':ref,'reason':reason})
        return store._gov_bump(connection,row)


def authorize_revisit(store, *, project_id, task_id, actor_id, event_id, reason, expected_revision, new_inquiry_id=None):
    """A maintainer may explicitly authorize a new round for a deferred inquiry."""
    require_id(event_id,'event_id'); require_text(reason,'reason',max_length=5000)
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,None)
        task,state=store._gov_task(connection,project_id,task_id)
        policy=store._gov_policy(connection,project_id)
        if task.target_type != 'active_inquiry' or state['state'] != 'deferred' or 'maintainer' not in policy.roles_for(actor_id):
            raise PersistenceError('GOVERNANCE_DENIED','a maintainer and deferred inquiry are required')
        old=ActiveInquiry.from_dict(_load(connection,'active_inquiries','inquiry_id',project_id,task.target_id))
        inquiry=ActiveInquiry.from_dict(_load(connection,'active_inquiries','inquiry_id',project_id,new_inquiry_id or task.target_id))
        if (old.target_type,old.target_id)!=(inquiry.target_type,inquiry.target_id):
            raise PersistenceError('REFERENCE_MISMATCH','revisit target differs from deferred inquiry')
        validate_inquiry(store,connection,inquiry)
        event={'record_type':'active_revisit_authorized','schema_version':'1.0','project_id':project_id,
               'event_id':event_id,'inquiry_id':inquiry.inquiry_id,'task_id':task_id,'actor_id':actor_id,
               'inquiry_digest':inquiry.digest_sha256,'policy_digest':policy.digest_sha256,'reason':reason}
        seq=connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM active_events WHERE project_id=?',(project_id,)).fetchone()[0]
        raw=canonical_json_bytes(event)
        connection.execute('INSERT INTO active_events(project_id,event_id,inquiry_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                           (project_id,event_id,inquiry.inquiry_id,seq,raw,sha256_bytes(raw)))
        store._gov_bump(connection,row)
        return event


def record_outcome(store, *, project_id, task_id, actor_id, event_id, outcome, reason,
                   expected_revision, effort_seconds=None):
    """Record a human-reviewed outcome without altering normative decisions."""
    require_id(event_id,'event_id'); require_text(reason,'reason',max_length=5000)
    if outcome not in ('resolved','unresolved','unknown') or (effort_seconds is not None and (type(effort_seconds) is not int or effort_seconds < 0)):
        raise ValueError('invalid reviewed outcome or effort')
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,None)
        task,state=store._gov_task(connection,project_id,task_id)
        policy=store._gov_policy(connection,project_id)
        if task.target_type != 'active_inquiry' or state['state'] != 'decided' or task.policy_digest != policy.digest_sha256 or not policy.permits(actor_id,'answer_inquiry','active_inquiry'):
            raise PersistenceError('GOVERNANCE_DENIED','reviewed active answer and current permission required')
        from mason.contracts.canonical import parse_json_object
        events=connection.execute('SELECT canonical_json FROM active_events WHERE project_id=? AND inquiry_id=? ORDER BY sequence',(project_id,task.target_id)).fetchall()
        responses=[parse_json_object(bytes(e['canonical_json'])) for e in events]
        response=next((e for e in reversed(responses) if e.get('record_type')=='active_response' and e.get('task_id')==task_id),None)
        if response is None or any(e.get('record_type')=='active_outcome' and e.get('task_id')==task_id for e in responses):
            raise PersistenceError('INVALID_TRANSITION','response missing or outcome already recorded')
        if policy.separate_author and response['actor_id']==actor_id:
            raise PersistenceError('GOVERNANCE_DENIED','a separate actor must review this outcome')
        ref=response['response']
        if ref['kind']=='explicit_decline' and outcome == 'resolved':
            raise PersistenceError('INVALID_TRANSITION','declined inquiry cannot be marked resolved')
        if ref['kind']=='preference_annotation':
            from ..preferences.service import _load as load_preference, _may_read, _rows
            annotation=load_preference(connection,project_id,PreferenceAnnotation,ref['id'])
            if (annotation.digest_sha256 != ref['digest'] or not _may_read(store,connection,annotation,actor_id,'induction') or
                    any(item.supersedes==annotation.annotation_id for item in _rows(connection,project_id,PreferenceAnnotation))):
                raise PersistenceError('STALE_REVISION','answer consent or annotation changed')
        elif ref['kind']=='statement':
            statement=store._gov_artifact(connection,project_id,ref['id'],StatementInput)
            store._gov_check_statement_visibility(connection,statement,actor_id,for_edit=True)
            if statement.digest_sha256 != ref['digest'] or store._gov_statement_descendants(connection,project_id,statement.statement_id):
                raise PersistenceError('STALE_REVISION','answer statement changed')
        elif ref['kind']=='case':
            _,digest,_=store._gov_target(connection,project_id,'case',ref['id'])
            if digest != ref['digest'] or store._gov_case_children(connection,project_id,ref['id']):
                raise PersistenceError('STALE_REVISION','answer case changed')
        event={'record_type':'active_outcome','schema_version':'1.0','project_id':project_id,'event_id':event_id,
               'inquiry_id':task.target_id,'task_id':task_id,'response_event_id':response['event_id'],
               'actor_id':actor_id,'outcome':outcome,'reason':reason,'effort_seconds':effort_seconds}
        sequence=connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM active_events WHERE project_id=?',(project_id,)).fetchone()[0]
        raw=canonical_json_bytes(event)
        connection.execute('INSERT INTO active_events(project_id,event_id,inquiry_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                           (project_id,event_id,task.target_id,sequence,raw,sha256_bytes(raw)))
        store._gov_event(connection,project_id,event_id,task_id,actor_id,'active_outcome',{'outcome':outcome,'response_event_id':response['event_id']})
        return store._gov_bump(connection,row)


def cancel_round(store, *, project_id, round_id, actor_id, event_id, reason, expected_revision):
    """Cancel outstanding tasks in an existing round without changing decisions."""
    require_id(event_id,'event_id'); require_text(reason,'reason',max_length=5000)
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,None)
        data=_load(connection,'active_rounds','round_id',project_id,round_id)
        policy=store._gov_policy(connection,project_id)
        if actor_id != data['actor_id'] and 'maintainer' not in policy.roles_for(actor_id):
            raise PersistenceError('GOVERNANCE_DENIED','round owner or maintainer required')
        if not data['selected']:
            raise PersistenceError('INVALID_TRANSITION','empty round is already exhausted')
        from mason.contracts.canonical import parse_json_object
        prior=connection.execute('SELECT canonical_json FROM active_events WHERE project_id=?',(project_id,)).fetchall()
        if any((event:=parse_json_object(bytes(item['canonical_json']))).get('record_type')=='active_round_cancelled' and event.get('round_id')==round_id for item in prior):
            raise PersistenceError('INVALID_TRANSITION','round already cancelled')
        for entry in data['selected']:
            task_id='active-task-'+canonical_sha256({'round':round_id,'inquiry':entry['inquiry_id']})
            task_row=connection.execute('SELECT state FROM governance_tasks WHERE project_id=? AND task_id=?',(project_id,task_id)).fetchone()
            if task_row and task_row['state'] in ('queued','claimed','deferred'):
                connection.execute('UPDATE governance_tasks SET state=? WHERE project_id=? AND task_id=?',('cancelled',project_id,task_id))
                task_event='active-cancel-'+canonical_sha256({'round':round_id,'task':task_id})
                store._gov_event(connection,project_id,task_event,task_id,actor_id,'active_cancelled',{'round_id':round_id,'reason':reason})
        event={'record_type':'active_round_cancelled','schema_version':'1.0','project_id':project_id,'event_id':event_id,
               'inquiry_id':data['selected'][0]['inquiry_id'],'round_id':round_id,'actor_id':actor_id,'reason':reason}
        sequence=connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM active_events WHERE project_id=?',(project_id,)).fetchone()[0]
        raw=canonical_json_bytes(event)
        connection.execute('INSERT INTO active_events(project_id,event_id,inquiry_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                           (project_id,event_id,event['inquiry_id'],sequence,raw,sha256_bytes(raw)))
        store._gov_bump(connection,row)
        return event
