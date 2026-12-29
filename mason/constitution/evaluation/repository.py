"""CAS persistence and current-input validation for evaluation artifacts."""
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..persistence.errors import PersistenceError
from ..releases.service import get_release, list_release_events
from .models import CaseRubric, TestCaseRevision, EvalDatasetManifest


def _load(connection, project_id, identifier, artifact_type):
    row=connection.execute('SELECT * FROM evaluation_artifacts WHERE project_id=? AND artifact_id=?',(project_id,identifier)).fetchone()
    if row is None or row['artifact_type']!=artifact_type: raise PersistenceError('ENTITY_NOT_FOUND','evaluation artifact unavailable')
    raw=bytes(row['canonical_json'])
    if sha256_bytes(raw)!=row['digest_sha256']: raise PersistenceError('CORRUPT_RECORD','evaluation artifact digest mismatch')
    data=parse_json_object(raw)
    key={'case_rubric':'rubric_id','test_case_revision':'revision_id','eval_dataset':'dataset_id','experiment_protocol':'protocol_id','evaluation_deviation':'deviation_id','evaluation_generation':'run_id','eval_reclassification':'reclassification_id','failure_attribution':'attribution_id','case_alignment':'alignment_id','pre_split_alignment':'alignment_id','paired_protocol':'paired_protocol_id','paired_test_opening':'opening_id','comparison_run':'comparison_id','ablation_spec':'ablation_id','paired_deviation':'deviation_id','failure_followup':'followup_id','graph_selection':'selection_id'}[artifact_type]
    if canonical_json_bytes(data)!=raw or data.get('record_type')!=artifact_type or data.get('project_id')!=project_id or data.get(key)!=identifier:
        raise PersistenceError('CORRUPT_RECORD','evaluation artifact identity mismatch')
    if artifact_type=='case_rubric': return CaseRubric.from_dict(data)
    if artifact_type=='test_case_revision': return TestCaseRevision.from_dict(data)
    if artifact_type=='graph_selection':
        from ..graph.frozen_selection import FrozenGraphSelection
        return FrozenGraphSelection.from_dict(data)
    if artifact_type=='ablation_spec':
        from .ablation import AblationSpec
        return AblationSpec.from_dict(data)
    if artifact_type=='paired_protocol':
        from .paired_protocol import PairedProtocol
        return PairedProtocol.from_dict(data).to_dict()
    if artifact_type=='pre_split_alignment':
        from .pre_split_alignment import PreSplitAlignment
        return PreSplitAlignment.from_dict(data)
    if artifact_type=='case_alignment':
        from .alignment import CaseAlignment
        return CaseAlignment.from_dict(data)
    if artifact_type=='failure_attribution':
        from .failures import FailureAttribution
        return FailureAttribution.from_dict(data)
    if artifact_type=='eval_dataset': EvalDatasetManifest(raw)
    return data


def _save(connection, project_id, identifier, artifact_type, data):
    raw=canonical_json_bytes(data)
    connection.execute('INSERT INTO evaluation_artifacts(project_id,artifact_id,artifact_type,canonical_json,digest_sha256) VALUES(?,?,?,?,?)',
                       (project_id,identifier,artifact_type,raw,sha256_bytes(raw)))


def _release_entries(store, project_id, release_id, release_digest):
    release=get_release(store,project_id,release_id)
    if release.digest_sha256!=release_digest: raise PersistenceError('STALE_REVISION','release digest mismatch')
    if any(event['release_id']==release_id and event['event_type']=='withdrawn' for event in list_release_events(store,project_id)):
        raise PersistenceError('STALE_REVISION','release was withdrawn')
    return {entry['revision_id']:entry for section in release.snapshot['composition']['sections']
            for entry in section['entries'] if entry['basis']=='approved_revision'}


def _check_refs(entries, refs):
    if any(identifier not in entries or entries[identifier]['revision_digest_sha256']!=digest for identifier,digest in refs):
        raise PersistenceError('REFERENCE_MISMATCH','principle is not in the frozen release')


def _check_sources(store, connection, project_id, refs):
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    from mason.contracts import PermissionPurpose, PermissionStatus, SourceStatus
    spec=_SPECS_BY_APPEND_ATTR['sources']; sources=store._fetch_all(connection,spec,project_id)
    for source_id,revision,digest in refs:
        row=store._entity_row(connection,spec,project_id,(source_id,revision))
        if row is None or row['digest_sha256']!=digest or any(s.source_id==source_id and s.source_revision!=revision for s in sources):
            raise PersistenceError('STALE_REVISION','evaluation source changed')
        source=store._load_spec_entity_from_row(spec,row)
        if source.status is not SourceStatus.ACCEPTED or not any(p.purpose is PermissionPurpose.EVALUATION and p.status is PermissionStatus.ALLOWED for p in source.permissions):
            raise PersistenceError('GOVERNANCE_DENIED','source lacks evaluation permission')


def _children(connection, project_id, artifact_type, parent_key, parent_id):
    rows=connection.execute('SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type=?',(project_id,artifact_type)).fetchall()
    return tuple(item for item in (_load(connection,project_id,row['artifact_id'],artifact_type) for row in rows)
                 if getattr(item,parent_key)==parent_id)


def validate_current(store, connection, artifact):
    entries=_release_entries(store,artifact.project_id,artifact.release_id,artifact.release_digest)
    _check_refs(entries,artifact.principle_refs)
    required_sources={(ref['source_id'],ref['source_revision'],ref['source_digest_sha256'])
                      for revision_id,_ in artifact.principle_refs for ref in entries[revision_id]['source_refs']}
    _check_sources(store,connection,artifact.project_id,required_sources)
    from ..governance.artifacts import StatementInput
    from ..gcai.permissions import permitted_statement
    for statement_id in store._gov_revision_statements(connection,artifact.project_id,tuple(x[0] for x in artifact.principle_refs)):
        statement=store._gov_artifact(connection,artifact.project_id,statement_id,StatementInput)
        if statement.visibility != 'project':
            raise PersistenceError('GOVERNANCE_DENIED','private contribution cannot be included in evaluation')
        permitted_statement(store,connection,artifact.project_id,statement_id,statement.actor_id,'evaluation')
    if isinstance(artifact,CaseRubric):
        if _children(connection,artifact.project_id,'case_rubric','parent_rubric_id',artifact.rubric_id):
            raise PersistenceError('STALE_REVISION','rubric has a newer revision')
    else:
        if artifact.origin=='generated':
            from ..persistence.runs import RunStatus
            run_row=store._run_row(connection,artifact.project_id,artifact.generator_run_id)
            if run_row is None:
                raise PersistenceError('REFERENCE_MISMATCH','generation run not found')
            run=store._decode_run_row(run_row,project_id=artifact.project_id,run_id=artifact.generator_run_id)
            if run.kind!='evaluation-case-generation' or run.status not in (RunStatus.RUNNING,RunStatus.COMPLETED):
                raise PersistenceError('REFERENCE_MISMATCH','invalid generation run')
            if run.status is RunStatus.COMPLETED:
                generation=_load(connection,artifact.project_id,artifact.generator_run_id,'evaluation_generation')
                if len(run.outputs)!=1 or generation['output_digest']!=run.outputs[0].digest_sha256 or generation['release_digest']!=artifact.release_digest:
                    raise PersistenceError('REFERENCE_MISMATCH','generation manifest differs from run or release')
                root=artifact
                seen=set()
                while root.parent_revision_id is not None:
                    if root.revision_id in seen: raise PersistenceError('CORRUPT_RECORD','case revision cycle')
                    seen.add(root.revision_id)
                    parent=_load(connection,artifact.project_id,root.parent_revision_id,'test_case_revision')
                    if parent.case_id!=root.case_id or parent.generator_run_id!=artifact.generator_run_id:
                        raise PersistenceError('REFERENCE_MISMATCH','generation lineage changed')
                    root=parent
                if not any(item['revision_id']==root.revision_id and item['digest']==root.digest_sha256 for item in generation['cases']):
                    raise PersistenceError('REFERENCE_MISMATCH','case is not in the generation artifact')
        if _children(connection,artifact.project_id,'test_case_revision','parent_revision_id',artifact.revision_id):
            raise PersistenceError('STALE_REVISION','case has a newer revision')
        rubric=_load(connection,artifact.project_id,artifact.rubric_id,'case_rubric')
        if rubric.digest_sha256!=artifact.rubric_digest or rubric.release_digest!=artifact.release_digest or not set(artifact.principle_refs) <= set(rubric.principle_refs):
            raise PersistenceError('REFERENCE_MISMATCH','case rubric or principles differ')
        validate_current(store,connection,rubric)
        if not required_sources <= set(artifact.source_refs):
            raise PersistenceError('REFERENCE_MISMATCH','case omitted release sources')
        _check_sources(store,connection,artifact.project_id,artifact.source_refs)
    return artifact


def register(store, artifact, *, actor_id, expected_revision=None, expected_digest=None):
    if not isinstance(artifact,(CaseRubric,TestCaseRevision)) or artifact.author_id!=actor_id: raise ValueError('author and artifact must match')
    artifact_type='case_rubric' if isinstance(artifact,CaseRubric) else 'test_case_revision'
    identifier=artifact.rubric_id if isinstance(artifact,CaseRubric) else artifact.revision_id
    with store._transaction() as connection:
        row=store._require_project_row(connection,artifact.project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        policy=store._gov_policy(connection,artifact.project_id)
        target='eval_rubric' if isinstance(artifact,CaseRubric) else 'eval_case'
        if not policy.permits(actor_id,'submit_evaluation',target): raise PersistenceError('GOVERNANCE_DENIED','evaluation submission not authorized')
        parent_id=artifact.parent_rubric_id if isinstance(artifact,CaseRubric) else artifact.parent_revision_id
        if parent_id:
            parent=_load(connection,artifact.project_id,parent_id,artifact_type)
            if parent.author_id!=actor_id or parent.release_digest!=artifact.release_digest or (isinstance(artifact,TestCaseRevision) and parent.case_id!=artifact.case_id):
                raise PersistenceError('REFERENCE_MISMATCH','parent identity differs')
            validate_current(store,connection,parent)
        validate_current(store,connection,artifact)
        if isinstance(artifact,TestCaseRevision) and artifact.origin=='generated':
            from ..persistence.runs import RunStatus
            run=store._decode_run_row(store._run_row(connection,artifact.project_id,artifact.generator_run_id),
                                      project_id=artifact.project_id,run_id=artifact.generator_run_id)
            if run.status is not RunStatus.COMPLETED:
                raise PersistenceError('REFERENCE_MISMATCH','generation run is incomplete')
        _save(connection,artifact.project_id,identifier,artifact_type,artifact.to_dict())
        return store._gov_bump(connection,row)


def require_conflict_review(store, connection, case):
    if case.kind!='conflict': return
    if case.conflict_case_id is None: raise PersistenceError('GOVERNANCE_DENIED','conflict case needs a reviewed decision')
    from ..core.models import DecisionAction, DecisionTargetType
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    decision,digest,_=store._gov_target(connection,case.project_id,'case',case.conflict_case_id)
    if digest!=case.conflict_case_digest or not decision.conflict_id or not set(case.principle_refs) <= set(decision.revision_refs):
        raise PersistenceError('REFERENCE_MISMATCH','conflict decision or principles mismatch')
    from ..core.models import ConflictStatus
    conflict,conflict_digest,_=store._gov_target(connection,case.project_id,'conflict',decision.conflict_id)
    if conflict_digest!=case.conflict_digest or conflict.resolution_decision_ids!=case.conflict_resolution_ids:
        raise PersistenceError('STALE_REVISION','conflict or resolution decision changed')
    if conflict.status is not ConflictStatus.RESOLVED or not set(conflict.revision_ids) <= {item[0] for item in case.principle_refs}:
        raise PersistenceError('GOVERNANCE_DENIED','conflict must be resolved and all revisions referenced')
    if store._gov_case_children(connection,case.project_id,decision.case_id):
        raise PersistenceError('STALE_REVISION','conflict decision was superseded')
    reviews=store._fetch_all(connection,_SPECS_BY_APPEND_ATTR['decisions'],case.project_id)
    approved={r.event_id for r in reviews if r.target_type is DecisionTargetType.CASE and r.target_id==decision.case_id and r.action is DecisionAction.APPROVE}
    rows=connection.execute("SELECT canonical_json,digest_sha256 FROM governance_events WHERE project_id=? AND event_type='decided'",(case.project_id,)).fetchall()
    matched=False
    for row in rows:
        raw=bytes(row['canonical_json'])
        if sha256_bytes(raw)!=row['digest_sha256']: raise PersistenceError('CORRUPT_RECORD','governance event mismatch')
        event=parse_json_object(raw)
        if event['event_id'] in approved and event['details'].get('target_digest')==digest:
            matched=True
    if not matched: raise PersistenceError('GOVERNANCE_DENIED','conflict case has no exact approved review')
