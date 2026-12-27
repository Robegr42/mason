"""Frozen experimental protocols and audited confirmatory test exposure."""
from dataclasses import dataclass
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_id, require_text
from ..persistence.errors import PersistenceError
from .repository import _load, _save
from .splits import _read_validated, _fingerprints_related, _preference_fingerprint, _load_fingerprint


@dataclass(frozen=True, slots=True)
class ExperimentProtocol:
    canonical: bytes

    def __post_init__(self):
        if type(self.canonical) is not bytes: raise ValueError('canonical protocol bytes required')
        data=parse_json_object(self.canonical)
        fields={'record_type','schema_version','project_id','protocol_id','dataset_id','dataset_digest','release_id','release_digest',
                'actor_id','hypothesis','population','arms','arm_sources','versions','seeds','budget','metrics','tie_rule','abstention_rule',
                'advance_criterion','design','policy_digest'}
        if (set(data)!=fields or data['record_type']!='experiment_protocol' or data['schema_version']!='1.0' or
                canonical_json_bytes(data)!=self.canonical or data['design'] not in ('controlled','end_to_end')):
            raise ValueError('invalid protocol')
        for key in ('project_id','protocol_id','dataset_id','release_id','actor_id'): require_id(data[key],key)
        for key in ('hypothesis','population','tie_rule','abstention_rule','advance_criterion'): require_text(data[key],key,max_length=3000)
        for key in ('arms','metrics'):
            if type(data[key]) is not list or not data[key] or len(data[key])>50 or any(type(x) is not str or not x.strip() for x in data[key]):
                raise ValueError('protocol arms and metrics must be nonempty text lists')
        if type(data['arm_sources']) is not dict or set(data['arm_sources']) != set(data['arms']) or any(type(x) is not str or not x.strip() for x in data['arm_sources'].values()):
            raise ValueError('each arm needs an explicit source')
        for key in ('versions','seeds','budget'):
            if type(data[key]) is not dict or not data[key]: raise ValueError('protocol config must be a nonempty mapping')
        if any(type(value) is not int or value < 0 for value in data['budget'].values()):
            raise ValueError('protocol budgets must be nonnegative integers')
        if any(type(value) is not int for value in data['seeds'].values()): raise ValueError('protocol seeds must be integers')

    @classmethod
    def from_dict(cls,data): return cls(canonical_json_bytes(data))
    def to_dict(self): return parse_json_object(self.canonical)
    @property
    def digest_sha256(self): return sha256_bytes(self.canonical)


def freeze_protocol(store, *, project_id, protocol_id, dataset_id, dataset_digest, actor_id,
                    hypothesis, population, arms, arm_sources, versions, seeds, budget, metrics,
                    tie_rule, abstention_rule, advance_criterion, design, expected_revision=None, expected_digest=None):
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        dataset=_load(connection,project_id,dataset_id,'eval_dataset')
        policy=store._gov_policy(connection,project_id)
        if not policy.permits(actor_id,'freeze_eval_protocol','eval_protocol') or canonical_sha256(dataset)!=dataset_digest:
            raise PersistenceError('GOVERNANCE_DENIED','dataset or actor is unavailable')
        _read_validated(store,connection,dataset,'dev')
        data={'record_type':'experiment_protocol','schema_version':'1.0','project_id':project_id,'protocol_id':protocol_id,
              'dataset_id':dataset_id,'dataset_digest':dataset_digest,'release_id':dataset['release_id'],
              'release_digest':dataset['release_digest'],'actor_id':actor_id,'hypothesis':hypothesis,'population':population,
              'arms':list(arms),'arm_sources':arm_sources,'versions':versions,'seeds':seeds,'budget':budget,'metrics':list(metrics),
              'tie_rule':tie_rule,'abstention_rule':abstention_rule,'advance_criterion':advance_criterion,
              'design':design,'policy_digest':policy.digest_sha256}
        ExperimentProtocol.from_dict(data)
        _save(connection,project_id,protocol_id,'experiment_protocol',data)
        store._gov_bump(connection,row)
    return data


def record_deviation(store, *, project_id, protocol_id, actor_id, deviation_id, reason, expected_revision):
    require_id(deviation_id,'deviation_id'); require_text(reason,'reason',max_length=3000)
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,None)
        protocol=_load(connection,project_id,protocol_id,'experiment_protocol')
        if actor_id!=protocol['actor_id']: raise PersistenceError('GOVERNANCE_DENIED','protocol actor mismatch')
        data={'record_type':'evaluation_deviation','schema_version':'1.0','project_id':project_id,'deviation_id':deviation_id,
              'protocol_id':protocol_id,'protocol_digest':canonical_sha256(protocol),'actor_id':actor_id,'reason':reason,'classification':'exploratory'}
        _save(connection,project_id,deviation_id,'evaluation_deviation',data)
        store._gov_bump(connection,row)
    return data


def _check_prior_test_exposures(store, connection, project_id, actor_id, datasets):
    new_fingerprints=[_load_fingerprint(connection,project_id,dataset['dataset_id'],item) for dataset in datasets for item in dataset['entries'] if item['split']=='test']
    # Preference test exposures share a security boundary with related eval cases.
    from ..icai.experiment import _load as load_icai
    from ..gcai.inputs import _load as load_gcai
    from ..preferences.models import PreferenceDatasetManifest, PreferenceAnnotation, PreferencePair
    from ..preferences.service import _load as load_preference, _may_read
    exposed=set()
    for item in connection.execute('SELECT experiment_id FROM icai_test_openings WHERE project_id=?',(project_id,)):
        experiment=load_icai(connection,'icai_experiments',project_id,item['experiment_id'])
        exposed.add(experiment['dataset_id'])
    for item in connection.execute('SELECT protocol_id FROM gcai_test_openings WHERE project_id=?',(project_id,)):
        comparison=load_gcai(connection,project_id,item['protocol_id'],'gcai_comparison_protocol')
        exposed.add(comparison['dataset_id'])
    for preference_id in exposed:
        manifest=load_preference(connection,project_id,PreferenceDatasetManifest,preference_id)
        for annotation_id,_,_,split,_ in manifest.entries:
            if split!='test': continue
            annotation=load_preference(connection,project_id,PreferenceAnnotation,annotation_id)
            if not _may_read(store,connection,annotation,actor_id,'evaluation'):
                raise PersistenceError('GOVERNANCE_DENIED','preference exposure cannot be checked')
            pair=load_preference(connection,project_id,PreferencePair,annotation.pair_id)
            if any(_fingerprints_related(item,_preference_fingerprint(project_id,pair)) for item in new_fingerprints):
                raise PersistenceError('SPLIT_ACCESS_DENIED','related preference test was already exposed')
    openings=connection.execute('SELECT protocol_id,canonical_json,digest_sha256 FROM evaluation_test_openings WHERE project_id=?',(project_id,)).fetchall()
    for opening in openings:
        raw=bytes(opening['canonical_json'])
        if sha256_bytes(raw)!=opening['digest_sha256']: raise PersistenceError('CORRUPT_RECORD','test opening digest mismatch')
        previous=parse_json_object(raw)
        old_dataset=_load(connection,project_id,previous['dataset_id'],'eval_dataset')
        old_fingerprints=[_load_fingerprint(connection,project_id,old_dataset['dataset_id'],item) for item in old_dataset['entries'] if item['split']=='test']
        if any(_fingerprints_related(a,b) for a in new_fingerprints for b in old_fingerprints):
            raise PersistenceError('SPLIT_ACCESS_DENIED','test family already exposed; independent test required')


def open_test_once(store, *, project_id, dataset_id, dataset_digest, protocol_id, actor_id, expected_revision=None, expected_digest=None, inference_binding=None):
    """Record exposure before returning test content; a failed read stays consumed."""
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        dataset=_load(connection,project_id,dataset_id,'eval_dataset')
        protocol=_load(connection,project_id,protocol_id,'experiment_protocol')
        ExperimentProtocol.from_dict(protocol)
        if (canonical_sha256(dataset)!=dataset_digest or protocol['dataset_id']!=dataset_id or protocol['dataset_digest']!=dataset_digest or
                protocol['actor_id']!=actor_id or protocol['policy_digest']!=store._gov_policy(connection,project_id).digest_sha256 or
                not store._gov_policy(connection,project_id).permits(actor_id,'open_eval_test','eval_protocol')):
            raise PersistenceError('REFERENCE_MISMATCH','frozen protocol or actor differs')
        paired_rows=connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='paired_protocol'",(project_id,)).fetchall()
        for paired_row in paired_rows:
            paired=_load(connection,project_id,paired_row['artifact_id'],'paired_protocol')
            if protocol_id in (paired['left_config']['protocol_id'], paired['right_config']['protocol_id']):
                raise PersistenceError('SPLIT_ACCESS_DENIED','child protocol is reserved for a paired exposure')
        deviations=connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='evaluation_deviation'",(project_id,)).fetchall()
        if any(_load(connection,project_id,item['artifact_id'],'evaluation_deviation')['protocol_id']==protocol_id for item in deviations):
            raise PersistenceError('INVALID_TRANSITION','deviated protocol cannot claim confirmatory test')
        _check_prior_test_exposures(store, connection, project_id, actor_id, (dataset,))
        opening={'record_type':'evaluation_test_opening','schema_version':'1.0','project_id':project_id,
                 'protocol_id':protocol_id,'protocol_digest':canonical_sha256(protocol),'dataset_id':dataset_id,
                 'dataset_digest':dataset_digest,'actor_id':actor_id,'use':'confirmatory'}
        if inference_binding is not None:
            from ..inference.models import InferenceTestBinding
            binding = inference_binding
            if (not isinstance(binding, InferenceTestBinding) or binding.project_id != project_id
                    or binding.protocol_id != protocol_id or binding.protocol_digest != canonical_sha256(protocol)
                    or binding.dataset_id != dataset_id or binding.dataset_digest != dataset_digest
                    or binding.release_id != dataset['release_id'] or binding.release_digest != dataset['release_digest']
                    or binding.actor_id != actor_id or binding.split != 'test'):
                raise PersistenceError('REFERENCE_MISMATCH', 'test binding differs from frozen opening')
            prepared = store._prepare_inference_record('inference_test_bindings', project_id, binding)
        else:
            prepared = None
        raw=canonical_json_bytes(opening)
        connection.execute('INSERT INTO evaluation_test_openings(project_id,protocol_id,canonical_json,digest_sha256) VALUES(?,?,?,?)',
                           (project_id,protocol_id,raw,sha256_bytes(raw)))
        if prepared is not None:
            store._insert_inference_record(connection, prepared)
        store._gov_bump(connection,row)
    with store._read_transaction() as connection:
        return _read_validated(store,connection,dataset,'test')


def reclassify_test_group(store, *, project_id, protocol_id, revision_id, reclassification_id,
                          actor_id, reason, expected_revision):
    """Mark an exposed test family as dev for a later independent dataset."""
    require_id(reclassification_id,'reclassification_id'); require_text(reason,'reason',max_length=3000)
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,None)
        protocol=_load(connection,project_id,protocol_id,'experiment_protocol')
        if protocol['actor_id']!=actor_id or not store._gov_policy(connection,project_id).permits(actor_id,'build_eval_dataset','eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED','reclassification is not authorized')
        opening=connection.execute('SELECT canonical_json,digest_sha256 FROM evaluation_test_openings WHERE project_id=? AND protocol_id=?',(project_id,protocol_id)).fetchone()
        if opening is None or sha256_bytes(bytes(opening['canonical_json']))!=opening['digest_sha256']:
            raise PersistenceError('INVALID_TRANSITION','test was not opened')
        dataset=_load(connection,project_id,protocol['dataset_id'],'eval_dataset')
        entry=next((item for item in dataset['entries'] if item['revision_id']==revision_id and item['split']=='test'),None)
        if entry is None: raise PersistenceError('REFERENCE_MISMATCH','case is not exposed test')
        data={'record_type':'eval_reclassification','schema_version':'1.0','project_id':project_id,
              'reclassification_id':reclassification_id,'protocol_id':protocol_id,'dataset_id':dataset['dataset_id'],
              'dataset_digest':canonical_sha256(dataset),'source_group_digest':entry['group_digest'],
              'revision_id':revision_id,'actor_id':actor_id,'reason':reason,'new_split':'dev'}
        _save(connection,project_id,reclassification_id,'eval_reclassification',data)
        store._gov_bump(connection,row)
    return data
