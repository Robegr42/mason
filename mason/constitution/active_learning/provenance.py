"""Check train-only feedback lineage before active selection or review."""
from dataclasses import replace
from mason.contracts.canonical import canonical_sha256, parse_json_object, sha256_bytes
from ..core.models import CandidateStatus
from ..persistence.errors import PersistenceError
from ..preferences.service import _effective_consent
from ..preferences.splits import _read_split_connection


def _train(store, connection, project_id, dataset_id, dataset_digest, actor_id):
    return _read_split_connection(store,connection,project_id,dataset_id,manifest_digest=dataset_digest,
                                  split='train',use='generation',actor_id=actor_id)


def _public_annotations(connection, items):
    return {annotation.annotation_id: annotation for _,annotation in items
            if _effective_consent(connection,annotation)[1] == 'project'}


def validate_feedback(store, connection, candidate, actor_id):
    """Return a verified GCAI tension signal, or None when unavailable."""
    project_id=candidate.project_id
    row=connection.execute('SELECT canonical_json,digest_sha256 FROM gcai_candidate_links WHERE project_id=? AND candidate_id=?',
                           (project_id,candidate.candidate_id)).fetchone()
    if row is not None:
        raw=bytes(row['canonical_json'])
        if sha256_bytes(raw)!=row['digest_sha256']: raise PersistenceError('CORRUPT_RECORD','GCAI link digest mismatch')
        link=parse_json_object(raw)
        from ..gcai.inputs import _load
        from ..gcai.candidates import candidates_for
        from ..gcai.permissions import permitted_statement
        protocol=_load(connection,project_id,link['protocol_id'],'gcai_comparison_protocol')
        manifest=_load(connection,project_id,protocol['input_id'],'gcai_input_manifest')
        if canonical_sha256(protocol)!=link['protocol_digest'] or canonical_sha256(manifest)!=protocol['input_digest']:
            raise PersistenceError('STALE_REVISION','GCAI provenance changed')
        originals={c.candidate_id:c for c in candidates_for(protocol)}
        if originals.get(candidate.candidate_id)!=replace(candidate,status=CandidateStatus.PROPOSED):
            raise PersistenceError('REFERENCE_MISMATCH','GCAI candidate differs from selected hypothesis')
        train_items=_train(store,connection,project_id,manifest['dataset_id'],manifest['dataset_digest'],actor_id)
        for entry in manifest['statements']:
            permission_row=connection.execute('SELECT digest_sha256 FROM gcai_permissions WHERE project_id=? AND statement_id=? ORDER BY sequence DESC LIMIT 1',
                                              (project_id,entry['statement_id'])).fetchone()
            if permission_row is None or permission_row['digest_sha256']!=entry['permission_digest'] or store._gov_statement_descendants(connection,project_id,entry['statement_id']):
                raise PersistenceError('STALE_REVISION','GCAI input statement or permission changed')
        actors=set()
        if link['channel']=='contextual':
            train=_public_annotations(connection,train_items)
            for identifier,digest,content_digest in link['support']+link['counterexamples']:
                annotation=train.get(identifier)
                if (annotation is None or annotation.digest_sha256!=digest or not annotation.reason or
                        sha256_bytes(annotation.reason.encode('utf-8'))!=content_digest):
                    raise PersistenceError('GOVERNANCE_DENIED','GCAI reason is unavailable or private')
                if annotation.origin == 'human': actors.add(annotation.actor_pseudonym)
        else:
            entries={entry['statement_id']:entry for entry in manifest['statements'] if entry['split']=='train'}
            for identifier,digest,content_digest in link['support']+link['counterexamples']:
                entry=entries.get(identifier)
                if entry is None or entry['visibility']!='project':
                    raise PersistenceError('GOVERNANCE_DENIED','GCAI statement is unavailable or private')
                statement,permission=permitted_statement(store,connection,project_id,identifier,actor_id,'induction')
                if (statement.digest_sha256!=digest or entry['permission_digest']!=permission or
                        sha256_bytes(statement.text.encode('utf-8'))!=content_digest):
                    raise PersistenceError('STALE_REVISION','GCAI statement or consent changed')
                actors.add(statement.actor_id)
        tokens=tuple(sorted(canonical_sha256({'project_id':project_id,'actor':actor}) for actor in actors))
        return any(link['hypothesis_id'] in (item['left'],item['right']) for item in protocol['possible_tensions']),tokens
    from ..icai.experiment import _load, proposed_candidates
    rows=connection.execute('SELECT experiment_id FROM icai_experiments WHERE project_id=?',(project_id,)).fetchall()
    for item in rows:
        experiment=_load(connection,'icai_experiments',project_id,item['experiment_id'])
        candidates={c.candidate_id:c for c in proposed_candidates(experiment)}
        if candidates.get(candidate.candidate_id)!=replace(candidate,status=CandidateStatus.PROPOSED):
            continue
        train=_public_annotations(connection,_train(store,connection,project_id,experiment['dataset_id'],experiment['manifest_digest'],actor_id))
        if not set(candidate.origin.feedback_ids) <= set(train):
            raise PersistenceError('GOVERNANCE_DENIED','ICAI feedback is unavailable or private')
        tokens=tuple(sorted({canonical_sha256({'project_id':project_id,'actor':train[identifier].actor_pseudonym})
                             for identifier in candidate.origin.feedback_ids if train[identifier].origin=='human'}))
        return None,tokens
    raise PersistenceError('REFERENCE_MISMATCH','no authorized train provenance for candidate')
