"""Bounded fake-provider case generation from an immutable release snapshot."""
from mason.contracts.canonical import canonical_sha256
from ..persistence.errors import PersistenceError
from ..prompts.templates import T_CASE_01
from ..providers.errors import ProviderError, ProviderErrorCode
from ..providers.execution import ExecutionPolicy, ExecutionLimits, GenerationRequest, ProviderExecutor
from ..providers.fake import FakeProvider
from ..icai.generation import _NoCache
from .models import TestCaseRevision
from .repository import _load, _save, _release_entries, validate_current


def generate_cases(store, *, project_id, release_id, release_digest, rubric_id, revision_id,
                   author_id, run_id, seed, provider, limits=None, conflict_case_id=None, consent_to_evaluation=False):
    if consent_to_evaluation is not True:
        raise PersistenceError('GOVERNANCE_DENIED','explicit evaluation consent is required')
    if type(provider) is not FakeProvider or type(seed) is not int:
        raise ValueError('offline FakeProvider and integer seed required')
    state=store.get_state(project_id)
    with store._read_transaction() as connection:
        policy=store._gov_policy(connection,project_id)
        if not policy.permits(author_id,'submit_evaluation','eval_case'):
            raise PersistenceError('GOVERNANCE_DENIED','case generation not authorized')
        rubric=_load(connection,project_id,rubric_id,'case_rubric')
        validate_current(store,connection,rubric)
        if rubric.visibility == 'private' and rubric.author_id != author_id:
            raise PersistenceError('GOVERNANCE_DENIED','private rubric is not visible')
        entries=_release_entries(store,project_id,release_id,release_digest)
        if rubric.release_id!=release_id or rubric.release_digest!=release_digest or revision_id not in dict(rubric.principle_refs):
            raise PersistenceError('REFERENCE_MISMATCH','rubric does not cover the release principle')
        entry=entries[revision_id]
        source_refs=tuple(sorted({(r['source_id'],r['source_revision'],r['source_digest_sha256']) for r in entry['source_refs']}))
        decision_digest=None; conflict_digest=None; resolution_ids=(); conflict_refs=(); conflict_sources=(); conflict_entries=[]
        if conflict_case_id is not None:
            decision,decision_digest,_=store._gov_target(connection,project_id,'case',conflict_case_id)
            if not decision.conflict_id:
                raise PersistenceError('REFERENCE_MISMATCH','case decision does not cite a conflict')
            conflict,conflict_digest,_=store._gov_target(connection,project_id,'conflict',decision.conflict_id)
            resolution_ids=conflict.resolution_decision_ids
            reference_map=dict(decision.revision_refs)
            if not set(conflict.revision_ids) <= set(reference_map) or not set(conflict.revision_ids) <= set(dict(rubric.principle_refs)):
                raise PersistenceError('REFERENCE_MISMATCH','rubric omits conflict revisions')
            conflict_refs=tuple(sorted((rid,reference_map[rid]) for rid in conflict.revision_ids))
            if any(rid not in entries or entries[rid]['revision_digest_sha256']!=digest for rid,digest in conflict_refs):
                raise PersistenceError('REFERENCE_MISMATCH','conflict revisions are outside release')
            conflict_entries=[entries[rid] for rid,_ in conflict_refs]
            conflict_sources=tuple(sorted({(r['source_id'],r['source_revision'],r['source_digest_sha256'])
                                         for item in conflict_entries for r in item['source_refs']}))
    cases=[]
    def validate(payload):
        try:
            required={'positive','negative','out_of_scope','utility'}
            if entry['exceptions']: required.add('exception')
            if not required <= {item['kind'] for item in payload['cases']}:
                raise ValueError('required coverage or exception case is missing')
            for item in payload['cases']:
                digest=canonical_sha256({'run_id':run_id,'item':item})
                case=TestCaseRevision(project_id=project_id,case_id='case-'+digest,revision_id='case-rev-'+digest,
                    parent_revision_id=None,release_id=release_id,release_digest=release_digest,author_id=author_id,
                    kind=item['kind'],family_id=item['family_id'],language=item['language'],scope=item['scope'],
                    turns=tuple((turn['role'],turn['text']) for turn in item['turns']),tools_simulated=True,
                    principle_refs=conflict_refs if item['kind']=='conflict' and conflict_refs else ((revision_id,entry['revision_digest_sha256']),),conditions=tuple(item['conditions']),
                    exceptions=tuple(item['exceptions']),expected=tuple(item['expected']),failures=tuple(item['failures']),
                    expected_applicability=item['expected_applicability'],
                    origin='generated',generator_run_id=run_id,source_refs=conflict_sources if item['kind']=='conflict' and conflict_refs else source_refs,rubric_id=rubric_id,
                    rubric_digest=rubric.digest_sha256,visibility='project',evaluation_consent=True,conflict_case_id=conflict_case_id if item['kind']=='conflict' else None,
                    conflict_case_digest=decision_digest if item['kind']=='conflict' else None,
                    conflict_digest=conflict_digest if item['kind']=='conflict' else None,
                    conflict_resolution_ids=resolution_ids if item['kind']=='conflict' else ())
                cases.append(case)
            if len({c.revision_id for c in cases})!=len(cases): raise ValueError('duplicate generated cases')
            with store._read_transaction() as connection:
                validate_current(store,connection,rubric)
                for case in cases: validate_current(store,connection,case)
        except (ValueError,KeyError,TypeError,PersistenceError) as exc:
            raise ProviderError(ProviderErrorCode.INVALID_SCHEMA,str(exc)) from exc
    result=ProviderExecutor(store,cache=_NoCache()).execute(GenerationRequest(
        run_id=run_id,policy=ExecutionPolicy(project_id=project_id,authorized_providers=(provider.descriptor.provider_id,)),
        template=T_CASE_01,parameters={'inputs_json':{'principle':entry,'conflict_principles':conflict_entries,'rubric':rubric.to_dict()}},kind='evaluation-case-generation',
        seed=seed,limits=limits or ExecutionLimits(max_calls=1,max_retries=0)),provider,payload_validator=validate)
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,state.revision,state.digest_sha256)
        generation={'record_type':'evaluation_generation','schema_version':'1.0','project_id':project_id,'run_id':run_id,
                    'release_id':release_id,'release_digest':release_digest,'rubric_id':rubric_id,
                    'rubric_digest':rubric.digest_sha256,'output_digest':result.output.digest_sha256,
                    'cases':[{'revision_id':case.revision_id,'digest':case.digest_sha256} for case in cases]}
        _save(connection,project_id,run_id,'evaluation_generation',generation)
        for case in cases:
            validate_current(store,connection,case)
            _save(connection,project_id,case.revision_id,'test_case_revision',case.to_dict())
        store._gov_bump(connection,row)
    return tuple(cases)
