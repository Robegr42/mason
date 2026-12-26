"""Opt-in local deliberation; no vote gains normative authority."""
from collections import Counter
from mason.contracts.canonical import parse_json_object, sha256_bytes
from ..persistence.errors import PersistenceError
from ..preferences.splits import _read_split_connection
from ..governance.artifacts import StatementInput


def deliberate_preferences(store, *, project_id, dataset_id, dataset_digest, split, pair_id,
                           actor_id, enabled=False, include_details=False):
    if enabled is not True:
        raise PersistenceError('GOVERNANCE_DENIED','local deliberation is disabled')
    if type(include_details) is not bool or split not in ('train','dev'):
        raise ValueError('deliberation only accepts train/dev and an explicit detail flag')
    with store._read_transaction() as connection:
        items=_read_split_connection(store,connection,project_id,dataset_id,manifest_digest=dataset_digest,
            split=split,use='generation' if split=='train' else 'selection',actor_id=actor_id)
        selected=[a for pair,a in items if pair.pair_id==pair_id]
        origins=Counter(a.origin for a in selected)
        human=[a for a in selected if a.origin=='human']
        human_choices=Counter(a.choice for a in human)
        binary=[a for a in human if a.binary_eligible]
        binary_choices=Counter(a.choice for a in binary)
        statements=[]
        rows=connection.execute('SELECT canonical_json,digest_sha256 FROM active_events WHERE project_id=? ORDER BY sequence',(project_id,)).fetchall()
        for row in rows:
            raw=bytes(row['canonical_json'])
            if sha256_bytes(raw)!=row['digest_sha256']: raise PersistenceError('CORRUPT_RECORD','active event digest mismatch')
            event=parse_json_object(raw)
            if event.get('record_type')!='active_response' or event['response']['kind']!='statement': continue
            from .pool import _load
            inquiry=_load(connection,'active_inquiries','inquiry_id',project_id,event['inquiry_id'])
            if inquiry['target_type']!='preference' or inquiry['target_id']!=pair_id: continue
            statement=store._gov_artifact(connection,project_id,event['response']['id'],StatementInput)
            store._gov_check_statement_visibility(connection,statement,actor_id)
            if not statement.consent or store._gov_statement_descendants(connection,project_id,statement.statement_id):
                raise PersistenceError('STALE_REVISION','deliberation statement is historical')
            if statement.digest_sha256 != event['response']['digest']:
                raise PersistenceError('STALE_REVISION','deliberation statement changed')
            statements.append(statement)
        result={'record_type':'local_deliberation','project_id':project_id,'dataset_id':dataset_id,'split':split,
                'pair_id':pair_id,'total_annotations':len(selected),'by_origin':dict(sorted(origins.items())),
                'human_total':len(human),'human_choices':dict(sorted(human_choices.items())),
                'binary_human_total':len(binary),'binary_agreement_numerator':max(binary_choices.values(),default=0),
                'binary_agreement':max(binary_choices.values())/len(binary) if binary else None,
                'abstentions':sum(a.choice=='abstain' for a in human), 'statement_count':len(statements),
                'representation':'local_declared_not_authenticated','normative_authority':False}
        if include_details:
            result['annotations']=[{'annotation_id':a.annotation_id,'actor_id':a.actor_pseudonym,'origin':a.origin,
                                    'choice':a.choice,'reason':a.reason} for a in selected]
            result['statements']=[{'statement_id':s.statement_id,'actor_id':s.actor_id,'text':s.text,
                                   'objections':list(s.objections)} for s in statements]
        return result
