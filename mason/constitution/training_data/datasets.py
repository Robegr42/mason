"""Build immutable, reviewed-input training manifests under project CAS."""
from collections import Counter

from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_id, require_hash
from ..persistence.errors import PersistenceError
from ..persistence.runs import RunCreate, RunOutputRef, RunStatus
from .models import TrainingDatasetManifest
from .repository import validate_candidate
from .review import require_approved

_CONFIG = {'schema':'1.0','split':'train','compatible_with_mason':False}
_EXCLUDABLE = {'ENTITY_NOT_FOUND','GOVERNANCE_DENIED','STALE_REVISION','REFERENCE_MISMATCH','SPLIT_ACCESS_DENIED','INVALID_ENTITY'}


def _screen_preferences(store, connection, project_id, author_id, dataset_id, dataset_digest, selected):
    from ..preferences.splits import _read_split_connection
    from ..preferences.service import _effective_consent, _may_read
    from ..evaluation.splits import _training_protected_groups
    items=_read_split_connection(store,connection,project_id,dataset_id,manifest_digest=dataset_digest,
                                 split='train',use='generation',actor_id=author_id)
    protected=_training_protected_groups(connection,project_id)
    result=[]
    for pair,annotation in items:
        if ('preference',pair.pair_id) in protected:
            raise PersistenceError('STALE_REVISION','preference group overlaps protected data')
        _,visibility,_,_=_effective_consent(connection,annotation)
        ref=annotation.annotation_id if visibility=='project' else 'private-'+canonical_sha256(
            {'project_id':project_id,'annotation_id':annotation.annotation_id})
        if visibility!='project': code='PRIVATE_VISIBILITY'
        elif not _may_read(store,connection,annotation,author_id,'training'): code='TRAINING_CONSENT_REQUIRED'
        elif not annotation.binary_eligible: code='NON_BINARY_'+annotation.choice.upper()
        elif pair.responses[0].text==pair.responses[1].text: code='IDENTICAL_RESPONSES'
        elif (dataset_id,annotation.annotation_id) in selected: code='SELECTED'
        else: code='NOT_SELECTED'
        result.append({'annotation_ref':ref,'code':code})
    return {'dataset_id':dataset_id,'dataset_digest':dataset_digest,'items':sorted(result,key=lambda x:x['annotation_ref'])}


def build_dataset(store, *, project_id, dataset_id, author_id, release_id, release_digest,
                  candidate_ids, run_id, expected_revision, expected_digest=None, preference_datasets=()):
    for name,value in (('project_id',project_id),('dataset_id',dataset_id),('author_id',author_id),
                       ('release_id',release_id),('run_id',run_id)):
        require_id(value,name)
    require_hash(release_digest,'release_digest')
    if type(candidate_ids) is not tuple or not candidate_ids or len(set(candidate_ids)) != len(candidate_ids):
        raise ValueError('unique candidate ids required')
    if type(preference_datasets) is not tuple or any(type(item) is not tuple or len(item)!=2 for item in preference_datasets):
        raise ValueError('preference datasets must be id/digest pairs')
    screens=dict(preference_datasets)
    if len(screens)!=len(preference_datasets): raise ValueError('duplicate preference dataset')
    for identifier,digest in preference_datasets:
        require_id(identifier,'preference_dataset_id'); require_hash(digest,'preference_dataset_digest')
    for identifier in candidate_ids: require_id(identifier,'candidate_id')
    state=store.get_state(project_id)
    if state.revision != expected_revision or (expected_digest is not None and state.digest_sha256 != expected_digest):
        raise PersistenceError('STALE_REVISION','project changed')
    with store._read_transaction() as connection:
        policy=store._gov_policy(connection,project_id)
        if not policy.permits(author_id,'build_training_dataset','training_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED','dataset construction not authorized')
    run=store.create_run(RunCreate(run_id=run_id,project_id=project_id,kind='training-dataset',
        input_sha256=canonical_sha256({'candidate_ids':sorted(candidate_ids),'release_id':release_id,'release_digest':release_digest,
                                       'preference_datasets':sorted(preference_datasets)}),
        config_sha256=canonical_sha256(_CONFIG),policy_sha256=policy.digest_sha256))
    run=store.update_run(project_id,run_id,expected_version=run.version,status=RunStatus.RUNNING)
    try:
        with store._transaction() as connection:
            row=store._require_project_row(connection,project_id)
            store._validate_expected(connection,row,expected_revision,expected_digest)
            if store._gov_policy(connection,project_id).digest_sha256 != policy.digest_sha256:
                raise PersistenceError('STALE_REVISION','governance policy changed')
            entries=[]; exclusions=[]; counts=Counter(); selected=set()
            for identifier in sorted(candidate_ids):
                try:
                    candidate=validate_candidate(store,connection,project_id,identifier)
                    data=candidate.to_dict()
                    if (data['release_id'],data['release_digest']) != (release_id,release_digest):
                        raise PersistenceError('REFERENCE_MISMATCH','candidate release differs')
                    review=require_approved(store,connection,project_id,candidate)
                except PersistenceError as exc:
                    if exc.code not in _EXCLUDABLE: raise
                    exclusions.append({'candidate_id':identifier,'code':exc.code}); counts['excluded:'+exc.code]+=1
                    continue
                entries.append({'candidate_id':identifier,'candidate_digest':candidate.digest_sha256,
                    'review_id':review['review_id'],'review_digest':canonical_sha256(review),
                    'kind':data['kind'],'origin':data['origin'],'split':'train'})
                counts['kind:'+data['kind']]+=1; counts['origin:'+data['origin']]+=1
                if data['annotation_id'] is not None:
                    previous=screens.setdefault(data['preference_dataset_id'],data['preference_dataset_digest'])
                    if previous!=data['preference_dataset_digest']:
                        raise PersistenceError('REFERENCE_MISMATCH','preference dataset digests differ')
                    selected.add((data['preference_dataset_id'],data['annotation_id']))
            if not entries:
                raise PersistenceError('INVALID_ENTITY','no reviewed candidates are eligible')
            reports=[_screen_preferences(store,connection,project_id,author_id,identifier,digest,selected)
                     for identifier,digest in sorted(screens.items())]
            for report in reports:
                for item in report['items']: counts['screen:'+item['code']]+=1
            manifest=TrainingDatasetManifest.from_dict({'record_type':'training_dataset_manifest','schema_version':'1.0',
                'project_id':project_id,'dataset_id':dataset_id,'author_id':author_id,'release_id':release_id,
                'release_digest':release_digest,'policy_digest':policy.digest_sha256,'run_id':run_id,'status':'validated',
                'entries':entries,'exclusions':exclusions,'screenings':reports,'counts':dict(counts),'config':dict(_CONFIG)})
            connection.execute('INSERT INTO training_artifacts VALUES(?,?,?,?,?)',
                (project_id,dataset_id,'training_dataset',manifest.canonical,manifest.digest_sha256))
            store._gov_bump(connection,row)
    except BaseException:
        store.update_run(project_id,run_id,expected_version=run.version,status=RunStatus.FAILED)
        raise
    store.update_run(project_id,run_id,expected_version=run.version,status=RunStatus.COMPLETED,
        outputs=(RunOutputRef(artifact_type='training_dataset',artifact_id=dataset_id,digest_sha256=manifest.digest_sha256),))
    return manifest


def validate_dataset(store, connection, project_id, dataset_id):
    row=connection.execute('SELECT * FROM training_artifacts WHERE project_id=? AND artifact_id=?',(project_id,dataset_id)).fetchone()
    if row is None or row['artifact_type'] != 'training_dataset':
        raise PersistenceError('ENTITY_NOT_FOUND','training dataset unavailable')
    from mason.contracts.canonical import sha256_bytes
    raw=bytes(row['canonical_json'])
    if sha256_bytes(raw) != row['digest_sha256']:
        raise PersistenceError('CORRUPT_RECORD','training manifest digest mismatch')
    manifest=TrainingDatasetManifest(raw); data=manifest.to_dict()
    if data['project_id'] != project_id or data['dataset_id'] != dataset_id:
        raise PersistenceError('CORRUPT_RECORD','training manifest identity mismatch')
    if data['policy_digest'] != store._gov_policy(connection,project_id).digest_sha256:
        raise PersistenceError('STALE_REVISION','training policy changed')
    run_row=store._run_row(connection,project_id,data['run_id'])
    if run_row is None:
        raise PersistenceError('REFERENCE_MISMATCH','training run unavailable')
    run=store._decode_run_row(run_row,project_id=project_id,run_id=data['run_id'])
    if (run.status is not RunStatus.COMPLETED or run.kind != 'training-dataset' or len(run.outputs) != 1 or
            run.outputs[0].artifact_id != dataset_id or run.outputs[0].digest_sha256 != manifest.digest_sha256):
        raise PersistenceError('REFERENCE_MISMATCH','training run is incomplete or mismatched')
    selected=set()
    for entry in data['entries']:
        candidate=validate_candidate(store,connection,project_id,entry['candidate_id'])
        review=require_approved(store,connection,project_id,candidate)
        item=candidate.to_dict()
        if (candidate.digest_sha256 != entry['candidate_digest'] or review['review_id'] != entry['review_id'] or
                canonical_sha256(review) != entry['review_digest'] or item['kind'] != entry['kind'] or
                item['origin'] != entry['origin'] or item['release_id'] != data['release_id'] or
                item['release_digest'] != data['release_digest']):
            raise PersistenceError('STALE_REVISION','training inputs or review changed')
        if item['annotation_id'] is not None: selected.add((item['preference_dataset_id'],item['annotation_id']))
    reports=[_screen_preferences(store,connection,project_id,data['author_id'],report['dataset_id'],report['dataset_digest'],selected)
             for report in data['screenings']]
    if reports != data['screenings']:
        raise PersistenceError('STALE_REVISION','preference screening changed')
    return manifest
