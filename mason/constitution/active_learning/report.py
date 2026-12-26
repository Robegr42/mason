"""Exploratory arm summaries with explicit counts and unknown effort."""
from collections import Counter
from mason.contracts.canonical import parse_json_object, sha256_bytes, canonical_sha256
from ..persistence.errors import PersistenceError
from .pool import _load


def report_round(store, *, project_id, round_id, actor_id):
    with store._read_transaction() as connection:
        data=_load(connection,'active_rounds','round_id',project_id,round_id)
        if not store._gov_policy(connection,project_id).roles_for(actor_id):
            raise PersistenceError('GOVERNANCE_DENIED','actor has no role')
        events=[]
        for row in connection.execute('SELECT canonical_json,digest_sha256 FROM active_events WHERE project_id=? ORDER BY sequence',(project_id,)):
            raw=bytes(row['canonical_json'])
            if sha256_bytes(raw)!=row['digest_sha256']: raise PersistenceError('CORRUPT_RECORD','active event digest mismatch')
            events.append(parse_json_object(raw))
        from ..preferences.models import PreferenceAnnotation
        from ..preferences.service import _load as load_preference, _may_read, _rows
        from ..governance.artifacts import StatementInput
        annotations=_rows(connection,project_id,PreferenceAnnotation)
        superseded={item.supersedes for item in annotations if item.supersedes}
        visible=[]; hidden_tasks=set()
        for event in events:
            if event.get('record_type')!='active_response':
                continue
            ref=event['response']
            try:
                if ref['kind']=='preference_annotation':
                    item=load_preference(connection,project_id,PreferenceAnnotation,ref['id'])
                    if item.digest_sha256!=ref['digest'] or item.annotation_id in superseded or not _may_read(store,connection,item,actor_id,'induction'):
                        raise PersistenceError('STALE_REVISION','answer is unavailable')
                elif ref['kind']=='statement':
                    item=store._gov_artifact(connection,project_id,ref['id'],StatementInput)
                    store._gov_check_statement_visibility(connection,item,actor_id)
                    if not item.consent or item.digest_sha256!=ref['digest'] or store._gov_statement_descendants(connection,project_id,item.statement_id):
                        raise PersistenceError('STALE_REVISION','answer is unavailable')
                elif ref['kind']=='case':
                    _,digest,_=store._gov_target(connection,project_id,'case',ref['id'])
                    if digest!=ref['digest'] or store._gov_case_children(connection,project_id,ref['id']):
                        raise PersistenceError('STALE_REVISION','answer is unavailable')
                visible.append(event)
            except PersistenceError:
                hidden_tasks.add(event['task_id'])
        arms={}
        for arm in ('prioritized','control'):
            members=[x for x in data['selected'] if x['arm']==arm]
            tasks=['active-task-'+canonical_sha256({'round':round_id,'inquiry':x['inquiry_id']}) for x in members]
            responses=[e for e in visible if e.get('task_id') in tasks]
            outcomes=[e for e in events if e.get('record_type')=='active_outcome' and e.get('task_id') in tasks and e.get('task_id') not in hidden_tasks]
            reviewed=[e for e in outcomes if e['outcome']!='unknown']
            resolved=sum(e['outcome']=='resolved' for e in reviewed)
            known_effort=[e['effort_seconds'] for e in outcomes if e['effort_seconds'] is not None]
            arms[arm]={'selected':len(members),'answered':sum(e['response']['kind']!='explicit_decline' for e in responses),
                       'declined':sum(e['response']['kind']=='explicit_decline' for e in responses),
                       'reviewed':len(reviewed),'resolved':resolved,
                       'resolved_rate':resolved/len(reviewed) if reviewed else None,
                       'known_effort_count':len(known_effort),'known_effort_seconds':sum(known_effort) if known_effort else None,
                       'by_kind':dict(sorted(Counter(x['kind'] for x in members).items()))}
        round_tasks={'active-task-'+canonical_sha256({'round':round_id,'inquiry':x['inquiry_id']}) for x in data['selected']}
        return {'round_id':round_id,'analysis':'exploratory','arms':arms,
                'equal_declared_budget':data['policy']['control_quota']==data['policy']['max_questions']-data['policy']['control_quota'],
                'equal_selected_count':arms['control']['selected']==arms['prioritized']['selected'],
                'historical_or_hidden_responses':bool(hidden_tasks & round_tasks),
                'warning':'Small selected samples do not establish representativeness or causal impact.'}
