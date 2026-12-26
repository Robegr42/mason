"""Immutable active-learning rounds and reproducible control sampling."""
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_id
from ..persistence.errors import PersistenceError
from .models import ActiveInquiry, SelectionPolicy, SelectionRound
from .pool import _load, _save, validate_inquiry
from .ranking import priority, select


def _materially_new(old, new):
    if old.target_type == 'preference':
        return old.target_digest != new.target_digest
    old_digest=dict(old.signals).get('evidence_digest')
    new_digest=dict(new.signals).get('evidence_digest')
    return new_digest is not None and new_digest != old_digest


def freeze_round(store, *, project_id, pool_id, round_id, actor_id, policy, seed,
                 expected_revision=None, expected_digest=None):
    require_id(round_id,'round_id')
    if not isinstance(policy,SelectionPolicy): raise ValueError('SelectionPolicy required')
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        pool=_load(connection,'active_pools','pool_id',project_id,pool_id)
        governance=store._gov_policy(connection,project_id)
        if pool['actor_id'] != actor_id or not governance.roles_for(actor_id) or pool['policy_digest'] != governance.digest_sha256:
            raise PersistenceError('GOVERNANCE_DENIED','pool actor or policy changed')
        prior_rows=connection.execute('SELECT round_id FROM active_rounds WHERE project_id=? ORDER BY round_id',(project_id,)).fetchall()
        prior=[_load(connection,'active_rounds','round_id',project_id,item['round_id']) for item in prior_rows]
        effective_round_limit=min([policy.max_rounds]+[item['policy']['max_rounds'] for item in prior])
        if len(prior) >= effective_round_limit:
            raise PersistenceError('INVALID_TRANSITION','round limit exhausted')
        previous={entry['inquiry_id'] for item in prior for entry in item['selected']}
        previous_targets={}
        for old_id in previous:
            old=ActiveInquiry.from_dict(_load(connection,'active_inquiries','inquiry_id',project_id,old_id))
            previous_targets.setdefault((old.target_type,old.target_id),[]).append(old)
        inquiries=[]; excluded=[]; authorizations={}
        event_rows=connection.execute('SELECT canonical_json,digest_sha256 FROM active_events WHERE project_id=? ORDER BY sequence',(project_id,)).fetchall()
        for event_row in event_rows:
            raw=bytes(event_row['canonical_json'])
            if sha256_bytes(raw) != event_row['digest_sha256']:
                raise PersistenceError('CORRUPT_RECORD','active event digest mismatch')
            event=parse_json_object(raw)
            if event['record_type'] == 'active_revisit_authorized': authorizations[event['inquiry_id']]=event
            elif event['record_type'] == 'active_revisit_used': authorizations.pop(event['inquiry_id'],None)
        deferred={}
        for task_row in connection.execute("SELECT task_id,target_id FROM governance_tasks WHERE project_id=? AND target_type='active_inquiry' AND state='deferred'", (project_id,)).fetchall():
            old=ActiveInquiry.from_dict(_load(connection,'active_inquiries','inquiry_id',project_id,task_row['target_id']))
            deferred.setdefault((old.target_type,old.target_id),[]).append((old,task_row['task_id']))
        revisit_info={}
        for identifier,digest in pool['inquiries']:
            data=_load(connection,'active_inquiries','inquiry_id',project_id,identifier)
            inquiry=ActiveInquiry.from_dict(data)
            if inquiry.digest_sha256 != digest: raise PersistenceError('CORRUPT_RECORD','pool inquiry digest mismatch')
            validate_inquiry(store,connection,inquiry)
            permission=authorizations.get(identifier)
            if permission:
                _,task_state=store._gov_task(connection,project_id,permission['task_id'])
                if task_state['state'] != 'deferred': permission=None
            authorized=bool(permission and permission['inquiry_digest'] == digest and permission['policy_digest'] == governance.digest_sha256)
            matches=deferred.get((inquiry.target_type,inquiry.target_id),[])
            changed=next(((old,task_id) for old,task_id in matches if _materially_new(old,inquiry)),None)
            if authorized:
                revisit_info[identifier]=(permission['task_id'],'explicit')
            elif changed:
                revisit_info[identifier]=(changed[1],'new_evidence')
            same_evidence=any(old.target_digest==inquiry.target_digest and
                              dict(old.signals).get('evidence_digest')==dict(inquiry.signals).get('evidence_digest')
                              for old in previous_targets.get((inquiry.target_type,inquiry.target_id),[]))
            if (identifier in previous or matches or same_evidence) and identifier not in revisit_info:
                excluded.append({'inquiry_id':identifier,'reason':'deferred_without_new_evidence' if matches else 'already_selected'})
            else:
                inquiries.append(inquiry)
        control, prioritized=select(inquiries,seed=seed,max_questions=policy.max_questions,
                                    control_quota=policy.control_quota,max_per_family=policy.max_per_family,
                                    max_per_kind=policy.max_per_kind,max_per_actor=policy.max_per_actor,max_per_scope=policy.max_per_scope)
        selected=[]
        for arm, items in (('control',control),('prioritized',prioritized)):
            for item in items:
                key,components=priority(item)
                selected.append({'inquiry_id':item.inquiry_id,'inquiry_digest':item.digest_sha256,
                                 'arm':arm,'priority_components':components,
                                 'family_id':item.family_id,'kind':item.kind,
                                 'revisit_of':revisit_info.get(item.inquiry_id,(None,None))[0],
                                 'revisit_basis':revisit_info.get(item.inquiry_id,(None,None))[1]})
        chosen={entry['inquiry_id'] for entry in selected}
        excluded.extend({'inquiry_id':item.inquiry_id,'reason':'not_selected_or_diversity_cap'}
                        for item in inquiries if item.inquiry_id not in chosen)
        data={'record_type':'selection_round','schema_version':'1.0','project_id':project_id,'round_id':round_id,
              'pool_id':pool_id,'pool_digest':canonical_sha256(pool),'actor_id':actor_id,
              'governance_digest':governance.digest_sha256,'policy':policy.to_dict(),'seed':seed,
              'algorithm':'active-strata-v1','selected':selected,'excluded':sorted(excluded,key=lambda x:x['inquiry_id']),
              'stop_reason':'budget' if len(selected)==policy.max_questions else 'pool_exhausted_or_diversity_cap',
              'human_duration':None,'cost':None}
        SelectionRound.from_dict(data)
        _save(connection,'active_rounds','round_id',data)
        for entry in selected:
            authorization=authorizations.get(entry['inquiry_id'])
            if entry['revisit_basis'] == 'explicit' and authorization:
                event_id='revisit-used-'+canonical_sha256({'round':round_id,'inquiry':entry['inquiry_id']})
                event={'record_type':'active_revisit_used','project_id':project_id,'event_id':event_id,
                       'inquiry_id':entry['inquiry_id'],'round_id':round_id,'authorization_id':authorization['event_id']}
                seq=connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM active_events WHERE project_id=?',(project_id,)).fetchone()[0]
                raw=canonical_json_bytes(event)
                connection.execute('INSERT INTO active_events(project_id,event_id,inquiry_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                                   (project_id,event_id,entry['inquiry_id'],seq,raw,sha256_bytes(raw)))
        store._gov_bump(connection,row)
    return data
