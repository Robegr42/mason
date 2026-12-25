from __future__ import annotations
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from mason.constitution import ReviewStatus
from mason.constitution.governance import GovernancePolicy, StatementInput, CaseDecision
from mason.constitution.persistence import EntityBatch, SQLiteStore, PersistenceError
from mason.contracts.canonical import canonical_sha256
from tests.constitution.fixtures import PROJECT_ID, make_project, make_identities, make_revisions
from tests.contracts.fixtures import make_evidence_span, make_source_record


class GovernanceArtifactTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.store=SQLiteStore(Path(temp.name)/'data.sqlite'); self.addCleanup(self.store.close)
        self.store.create_project(make_project())
        self.revisions=tuple(replace(r,review_status=ReviewStatus.PROPOSED,review_decision_ids=()) for r in make_revisions())
        self.store.commit(PROJECT_ID,EntityBatch(principles=make_identities(),revisions=self.revisions,
            sources=(make_source_record(),),evidence_spans=(make_evidence_span(),make_evidence_span(with_excerpt=False))),expected_revision=1)
        self.policy=GovernancePolicy(project_id=PROJECT_ID,policy_id='policy',version='1.0',configured_by='admin',
            assignments=(('admin',('maintainer',)),('author',('contributor',)),('reviewer',('reviewer',))),
            permissions=(('submit_statement','statement',('contributor',)),('edit','principle_revision',('contributor',)),('decide_case','case',('reviewer',)),('confirm_conflict','conflict',('reviewer',)),('open_conflict','conflict',('reviewer',)),('resolve_conflict','conflict',('reviewer',)),('assign_authority','principle_revision',('reviewer',)),('approve','principle_revision',('reviewer',)),('activate_relation','relation',('reviewer',))))
        self.store.configure_governance(self.policy,actor_id='admin',event_id='bootstrap',expected_revision=2)

    def rev(self): return self.store.get_state(PROJECT_ID).revision

    def test_statement_private_and_immutable(self):
        statement=StatementInput(project_id=PROJECT_ID,statement_id='statement-1',actor_id='author',text='aporte privado sintético',channel='local',consent=True,visibility='private',objections=('no publicar',))
        self.store.record_statement(statement,actor_id='author',event_id='statement-event',expected_revision=self.rev())
        self.assertEqual(self.store.get_statement(PROJECT_ID,'statement-1',actor_id='author'),statement)
        with self.assertRaises(PersistenceError): self.store.get_statement(PROJECT_ID,'statement-1',actor_id='reviewer')
        with self.assertRaises(PersistenceError): self.store.record_statement(replace(statement,text='alterado'),actor_id='author',event_id='statement-again',expected_revision=self.rev())
        self.assertEqual(self.store.get_statement(PROJECT_ID,'statement-1',actor_id='author').text,statement.text)

    def test_rewrite_preserves_original_and_consent(self):
        original=self.revisions[0]
        statement=StatementInput(project_id=PROJECT_ID,statement_id='statement-1',actor_id='author',text='aporte sintético',channel='local',consent=True,visibility='private')
        self.store.record_statement(statement,actor_id='author',event_id='statement-event',expected_revision=self.rev())
        child=replace(original,revision_id='revision-rewrite',parent_revision_id=original.revision_id,text='texto revisado',authority_ref=None)
        transform=self.store.apply_editorial_transformation(PROJECT_ID,actor_id='author',event_id='edit-event',transformation_id='edit-1',operation='rewrite',reason='claridad',input_revision_ids=(original.revision_id,),statement_ids=(statement.statement_id,),new_identities=(),new_revisions=(child,),expected_revision=self.rev())
        self.assertEqual(self.store.get_principle_revision(PROJECT_ID,original.revision_id),original)
        self.assertEqual(self.store.get_principle_revision(PROJECT_ID,child.revision_id),child)
        self.assertEqual(self.store.get_editorial_transformation(PROJECT_ID,'edit-1',actor_id='author'),transform)
        with self.assertRaises(PersistenceError): self.store.get_editorial_transformation(PROJECT_ID,'edit-1',actor_id='reviewer')

    def test_withdrawn_consent_hides_earlier_revision(self):
        first=StatementInput(project_id=PROJECT_ID,statement_id='statement-1',actor_id='author',text='aporte',channel='local',consent=True,visibility='project')
        self.store.record_statement(first,actor_id='author',event_id='statement-event',expected_revision=self.rev())
        self.assertEqual(self.store.get_statement(PROJECT_ID,'statement-1',actor_id='reviewer'),first)
        withdrawn=replace(first,statement_id='statement-2',parent_statement_id='statement-1',consent=False,visibility='private')
        self.store.record_statement(withdrawn,actor_id='author',event_id='withdraw-event',expected_revision=self.rev())
        with self.assertRaises(PersistenceError): self.store.get_statement(PROJECT_ID,'statement-1',actor_id='reviewer')
        self.assertEqual(self.store.get_statement(PROJECT_ID,'statement-1',actor_id='author'),first)
        original=self.revisions[0]
        child=replace(original,revision_id='revision-edit',parent_revision_id=original.revision_id,authority_ref=None)
        with self.assertRaises(PersistenceError):
            self.store.apply_editorial_transformation(PROJECT_ID,actor_id='author',event_id='edit-event',transformation_id='edit-1',operation='rewrite',reason='edición',input_revision_ids=(original.revision_id,),statement_ids=('statement-1',),new_identities=(),new_revisions=(child,),expected_revision=self.rev())

    def test_merge_creates_fresh_identity_and_typed_lineage(self):
        a,b=self.revisions
        identity=replace(make_identities()[0],principle_id='merged-principle')
        spans=tuple(sorted(set(a.origin.evidence_span_ids+b.origin.evidence_span_ids)))
        merged=replace(a,principle_id=identity.principle_id,revision_id='merged-revision',parent_revision_id=None,
                       origin=replace(a.origin,evidence_span_ids=spans),authority_ref=None)
        result=self.store.apply_editorial_transformation(PROJECT_ID,actor_id='author',event_id='merge-event',
            transformation_id='merge-1',operation='merge',reason='consolidar',input_revision_ids=(a.revision_id,b.revision_id),
            statement_ids=(),new_identities=(identity,),new_revisions=(merged,),expected_revision=self.rev())
        self.assertEqual(len(result.relation_ids),2)
        self.assertEqual(self.store.get_principle_revision(PROJECT_ID,a.revision_id),a)
        self.assertEqual({r.to_revision_id for r in self.store.list_relations(PROJECT_ID)},{a.revision_id,b.revision_id})

    def test_split_creates_two_fresh_identities(self):
        original=self.revisions[0]
        identities=tuple(replace(make_identities()[0],principle_id=f'split-{i}') for i in (1,2))
        outputs=tuple(replace(original,principle_id=x.principle_id,revision_id=f'split-rev-{i}',
                              parent_revision_id=None,authority_ref=None) for i,x in enumerate(identities,1))
        result=self.store.apply_editorial_transformation(PROJECT_ID,actor_id='author',event_id='split-event',
            transformation_id='split-1',operation='split',reason='separar',input_revision_ids=(original.revision_id,),
            statement_ids=(),new_identities=identities,new_revisions=outputs,expected_revision=self.rev())
        self.assertEqual(len(result.output_revisions),2)
        self.assertEqual(len(self.store.list_relations(PROJECT_ID)),2)
        self.assertEqual(self.store.get_principle_revision(PROJECT_ID,original.revision_id),original)

    def test_graph_task_checks_source_revocation_on_claim(self):
        from mason.constitution.graph import build_graph
        from mason.constitution.governance.review import queue_graph_target
        from mason.contracts import PermissionStatus
        graph=build_graph(self.store,PROJECT_ID)
        task=queue_graph_target(store=self.store,graph=graph,task_id='graph-task',target_type='principle_revision',
            target_id=self.revisions[0].revision_id,actor_id='author',event_id='create-task',expected_revision=self.rev())
        self.assertTrue(task.evidence_refs)
        original=make_source_record()
        denied=replace(original,source_revision='source-revision-2',permissions=(replace(original.permissions[0],status=PermissionStatus.DENIED),original.permissions[1]))
        self.store.commit(PROJECT_ID,EntityBatch(sources=(denied,)),expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            self.store.transition_review_task(PROJECT_ID,'graph-task',actor_id='reviewer',event_id='claim-task',action='claim',reason='revisar',expected_revision=self.rev())
        self.assertEqual(self.store.get_review_task(PROJECT_ID,'graph-task')[1],'queued')

    def test_conflict_resolution_requires_authorized_steps(self):
        from mason.constitution import ConflictRecord, ConflictKind, ConflictStatus, Severity
        from mason.constitution.governance.review import queue_review
        conflict=ConflictRecord(conflict_id='conflict-1',project_id=PROJECT_ID,
            revision_ids=tuple(r.revision_id for r in self.revisions),kind=ConflictKind.DIRECT_CONTRADICTION,severity=Severity.MEDIUM)
        self.store.commit(PROJECT_ID,EntityBatch(conflicts=(conflict,)),expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID,EntityBatch(replace_conflicts=(replace(conflict,status=ConflictStatus.CONFIRMED),)),expected_revision=self.rev())
        for i,action in enumerate(('confirm_conflict','open_conflict','resolve_conflict'),1):
            task_id=f'task-{i}'
            queue_review(store=self.store,project_id=PROJECT_ID,task_id=task_id,target_type='conflict',target_id='conflict-1',actor_id='author',event_id=f'create-{i}',reason='revisión humana',expected_revision=self.rev())
            self.store.transition_review_task(PROJECT_ID,task_id,actor_id='reviewer',event_id=f'claim-{i}',action='claim',reason='revisar',expected_revision=self.rev())
            self.store.submit_review(PROJECT_ID,task_id,actor_id='reviewer',event_id=f'decision-{i}',action=action,justification='justificación humana',expected_revision=self.rev())
        result=self.store.get_conflict(PROJECT_ID,'conflict-1')
        self.assertEqual(result.status,ConflictStatus.RESOLVED)
        self.assertEqual(result.resolution_decision_ids,('decision-3',))
        self.assertEqual(len(self.store.list_decisions(PROJECT_ID)),3)

    def test_revoked_contribution_blocks_review_of_derived_principle(self):
        from mason.constitution.governance.review import queue_review
        statement=StatementInput(project_id=PROJECT_ID,statement_id='statement-1',actor_id='author',text='aporte sintético',channel='local',consent=True,visibility='project')
        self.store.record_statement(statement,actor_id='author',event_id='statement-event',expected_revision=self.rev())
        identity=replace(make_identities()[0],principle_id='new-principle')
        revision=replace(self.revisions[0],principle_id=identity.principle_id,revision_id='new-revision',parent_revision_id=None,authority_ref=None)
        self.store.propose_principle(PROJECT_ID,actor_id='author',event_id='proposal-event',transformation_id='proposal-1',reason='propuesta',candidate_ids=(),statement_ids=(statement.statement_id,),identity=identity,revision=revision,expected_revision=self.rev())
        queue_review(store=self.store,project_id=PROJECT_ID,task_id='review-task',target_type='principle_revision',target_id=revision.revision_id,actor_id='author',event_id='task-event',reason='revisar',expected_revision=self.rev())
        withdrawn=replace(statement,statement_id='statement-2',parent_statement_id='statement-1',consent=False,visibility='private')
        self.store.record_statement(withdrawn,actor_id='author',event_id='withdraw-event',expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            self.store.transition_review_task(PROJECT_ID,'review-task',actor_id='reviewer',event_id='claim-event',action='claim',reason='revisar',expected_revision=self.rev())
        self.assertEqual(self.store.get_review_task(PROJECT_ID,'review-task')[1],'queued')

    def test_principle_proposal_preserves_statement(self):
        statement=StatementInput(project_id=PROJECT_ID,statement_id='statement-1',actor_id='author',text='aporte sintético',channel='local',consent=True,visibility='private')
        self.store.record_statement(statement,actor_id='author',event_id='statement-event',expected_revision=self.rev())
        identity=replace(make_identities()[0],principle_id='new-principle')
        revision=replace(self.revisions[0],principle_id=identity.principle_id,revision_id='new-revision',parent_revision_id=None,authority_ref=None)
        result=self.store.propose_principle(PROJECT_ID,actor_id='author',event_id='proposal-event',transformation_id='proposal-1',reason='propuesta',candidate_ids=(),statement_ids=(statement.statement_id,),identity=identity,revision=revision,expected_revision=self.rev())
        self.assertEqual(result.input_statements,((statement.statement_id,statement.digest_sha256),))
        self.assertEqual(self.store.get_principle_revision(PROJECT_ID,revision.revision_id).review_status,ReviewStatus.PROPOSED)
        self.assertEqual(self.store.get_statement(PROJECT_ID,statement.statement_id,actor_id='author'),statement)

    def test_relation_activation_and_revision_approval_are_authorized(self):
        from mason.constitution import Relation, RelationKind, RelationStatus
        from mason.constitution.governance.review import queue_review
        a,b=self.revisions
        relation=Relation(relation_id='relation-override',project_id=PROJECT_ID,from_revision_id=a.revision_id,to_revision_id=b.revision_id,kind=RelationKind.OVERRIDES)
        self.store.commit(PROJECT_ID,EntityBatch(relations=(relation,)),expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID,EntityBatch(replace_relations=(replace(relation,status=RelationStatus.ACTIVE),)),expected_revision=self.rev())
        queue_review(store=self.store,project_id=PROJECT_ID,task_id='relation-task',target_type='relation',target_id=relation.relation_id,actor_id='author',event_id='relation-create',reason='revisar',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,'relation-task',actor_id='reviewer',event_id='relation-claim',action='claim',reason='revisar',expected_revision=self.rev())
        self.store.submit_review(PROJECT_ID,'relation-task',actor_id='reviewer',event_id='relation-decision',action='activate_relation',justification='autorización humana',expected_revision=self.rev())
        self.assertEqual(self.store.get_relation(PROJECT_ID,relation.relation_id).status,RelationStatus.ACTIVE)
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID,EntityBatch(replace_relations=(relation,)),expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            self.store.commit(PROJECT_ID,EntityBatch(relations=(replace(relation,relation_id='forged-rejected',status=RelationStatus.REJECTED),)),expected_revision=self.rev())
        self.assertEqual(self.store.get_relation(PROJECT_ID,relation.relation_id).status,RelationStatus.ACTIVE)
        queue_review(store=self.store,project_id=PROJECT_ID,task_id='revision-task',target_type='principle_revision',target_id=a.revision_id,actor_id='author',event_id='revision-create',reason='revisar',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,'revision-task',actor_id='reviewer',event_id='revision-claim',action='claim',reason='revisar',expected_revision=self.rev())
        self.store.submit_review(PROJECT_ID,'revision-task',actor_id='reviewer',event_id='revision-decision',action='approve',new_revision_id='approved-revision',justification='aprobación humana',expected_revision=self.rev())
        approved=self.store.get_principle_revision(PROJECT_ID,'approved-revision')
        self.assertEqual(approved.review_status,ReviewStatus.APPROVED)
        self.assertEqual(approved.parent_revision_id,a.revision_id)
        self.assertEqual(self.store.get_principle_revision(PROJECT_ID,a.revision_id),a)

    def test_authority_assignment_requires_policy_and_new_revision(self):
        from mason.constitution.governance.review import queue_review
        original=self.revisions[0]
        queue_review(store=self.store,project_id=PROJECT_ID,task_id='authority-task',target_type='principle_revision',target_id=original.revision_id,actor_id='author',event_id='authority-create',reason='asignación',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,'authority-task',actor_id='reviewer',event_id='authority-claim',action='claim',reason='revisar',expected_revision=self.rev())
        self.store.submit_review(PROJECT_ID,'authority-task',actor_id='reviewer',event_id='authority-decision',action='assign_authority',authority_ref='authority-new',new_revision_id='authority-revision',justification='decisión humana',expected_revision=self.rev())
        child=self.store.get_principle_revision(PROJECT_ID,'authority-revision')
        self.assertEqual(child.authority_ref,'authority-new')
        self.assertEqual(child.review_status,ReviewStatus.PROPOSED)
        self.assertEqual(child.parent_revision_id,original.revision_id)
        self.assertEqual(self.store.get_principle_revision(PROJECT_ID,original.revision_id),original)

    def test_case_correction_preserves_and_supersedes_parent(self):
        revision=self.revisions[0]
        case=CaseDecision(project_id=PROJECT_ID,case_id='case-1',actor_id='reviewer',policy_digest=self.policy.digest_sha256,revision_refs=((revision.revision_id,canonical_sha256(revision.to_dict())),),facts=('hecho',),omitted_facts=(),conditions=revision.conditions,exceptions=revision.exceptions,outcome='primera',justification='razón',alternatives=('alternativa',),dissent=())
        self.store.record_case_decision(case,actor_id='reviewer',event_id='case-event',expected_revision=self.rev())
        correction=replace(case,case_id='case-2',parent_case_id='case-1',outcome='corregida')
        self.store.record_case_decision(correction,actor_id='reviewer',event_id='case-correction',expected_revision=self.rev())
        self.assertFalse(self.store.case_is_current(PROJECT_ID,'case-1',actor_id='reviewer'))
        self.assertTrue(self.store.case_is_current(PROJECT_ID,'case-2',actor_id='reviewer'))
        self.assertEqual(self.store.get_case_decision(PROJECT_ID,'case-1',actor_id='reviewer'),case)
        with self.assertRaises(PersistenceError):
            self.store.record_case_decision(replace(correction,case_id='case-3'),actor_id='reviewer',event_id='case-branch',expected_revision=self.rev())

    def test_case_is_historical_when_revision_changes(self):
        revision=self.revisions[0]
        case=CaseDecision(project_id=PROJECT_ID,case_id='case-1',actor_id='reviewer',policy_digest=self.policy.digest_sha256,
            revision_refs=((revision.revision_id,canonical_sha256(revision.to_dict())),),facts=('hecho sintético',),omitted_facts=(),
            conditions=revision.conditions,exceptions=revision.exceptions,outcome='decisión',justification='razón humana',alternatives=('alternativa',),dissent=('opinión distinta',))
        self.store.record_case_decision(case,actor_id='reviewer',event_id='case-event',expected_revision=self.rev())
        self.assertTrue(self.store.case_is_current(PROJECT_ID,'case-1',actor_id='reviewer'))
        child=replace(revision,revision_id='revision-edited',parent_revision_id=revision.revision_id,authority_ref=None)
        self.store.apply_editorial_transformation(PROJECT_ID,actor_id='author',event_id='edit-event',transformation_id='edit-1',operation='rewrite',reason='claridad',input_revision_ids=(revision.revision_id,),statement_ids=(),new_identities=(),new_revisions=(child,),expected_revision=self.rev())
        self.assertFalse(self.store.case_is_current(PROJECT_ID,'case-1',actor_id='reviewer'))
        self.assertEqual(self.store.get_case_decision(PROJECT_ID,'case-1',actor_id='reviewer'),case)

    def test_relation_conflict_and_draft_tasks_expire_with_revision(self):
        from mason.constitution import ConflictStatus, DraftStatus, Relation, RelationKind
        from mason.constitution.governance.review import queue_review
        from tests.constitution.fixtures import make_conflict, make_draft
        policy = replace(self.policy, version='1.1',
            permissions=self.policy.permissions + (('validate_draft','draft',('reviewer',)),))
        self.store.configure_governance(policy, actor_id='admin', event_id='policy-next', expected_revision=self.rev())
        a, b = self.revisions
        relation = Relation(relation_id='edge-1', project_id=PROJECT_ID,
            from_revision_id=a.revision_id, to_revision_id=b.revision_id, kind=RelationKind.OVERRIDES)
        conflict = replace(make_conflict(), status=ConflictStatus.SUSPECTED,
            resolution_summary=None, resolution_decision_ids=())
        draft = replace(make_draft(), status=DraftStatus.WORKING, decision_ids=())
        self.store.commit(PROJECT_ID, EntityBatch(relations=(relation,), conflicts=(conflict,), drafts=(draft,)),
                          expected_revision=self.rev())
        for target_type, target_id in (('relation', relation.relation_id),
                                       ('conflict', conflict.conflict_id), ('draft', draft.draft_id)):
            queue_review(store=self.store, project_id=PROJECT_ID, task_id='task-'+target_type,
                target_type=target_type, target_id=target_id, actor_id='author',
                event_id='queue-'+target_type, reason='revisar', expected_revision=self.rev())
        child = replace(a, revision_id='rev-child-for-staleness', parent_revision_id=a.revision_id,
                        authority_ref=None)
        self.store.apply_editorial_transformation(PROJECT_ID, actor_id='author', event_id='edit-staleness',
            transformation_id='transform-staleness', operation='rewrite', reason='ajuste',
            input_revision_ids=(a.revision_id,), statement_ids=(), new_identities=(),
            new_revisions=(child,), expected_revision=self.rev())
        for target_type in ('relation', 'conflict', 'draft'):
            with self.assertRaises(PersistenceError):
                self.store.transition_review_task(PROJECT_ID, 'task-'+target_type,
                    actor_id='reviewer', event_id='claim-'+target_type, action='claim',
                    reason='revisar', expected_revision=self.rev())

    def test_review_child_keeps_statement_consent_and_author(self):
        from mason.constitution.governance.review import queue_review
        policy = replace(self.policy, version='1.1', separate_author=True,
            assignments=(('admin',('maintainer',)),('author',('contributor','reviewer')),
                         ('reviewer',('reviewer',))),
            permissions=self.policy.permissions + (('approve','case',('reviewer',)),
                                                   ('validate_draft','draft',('reviewer',))))
        self.store.configure_governance(policy, actor_id='admin', event_id='policy-next', expected_revision=self.rev())
        statement = StatementInput(project_id=PROJECT_ID, statement_id='source-statement',
            actor_id='author', text='aporte', channel='local', consent=True, visibility='project')
        self.store.record_statement(statement, actor_id='author', event_id='source-event', expected_revision=self.rev())
        identity = replace(make_identities()[0], principle_id='principle-from-statement')
        root = replace(self.revisions[0], principle_id=identity.principle_id,
            revision_id='statement-root', parent_revision_id=None, authority_ref=None)
        self.store.propose_principle(PROJECT_ID, actor_id='author', event_id='proposal-event',
            transformation_id='proposal-transform', reason='propuesta', candidate_ids=(),
            statement_ids=(statement.statement_id,), identity=identity, revision=root,
            expected_revision=self.rev())
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='root-task',
            target_type='principle_revision', target_id=root.revision_id, actor_id='admin',
            event_id='root-queue', reason='revisar', expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            self.store.transition_review_task(PROJECT_ID, 'root-task', actor_id='author',
                event_id='author-claim', action='claim', reason='revisar', expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID, 'root-task', actor_id='reviewer',
            event_id='reviewer-claim', action='claim', reason='revisar', expected_revision=self.rev())
        self.store.submit_review(PROJECT_ID, 'root-task', actor_id='reviewer',
            event_id='root-approved', action='approve', new_revision_id='statement-child',
            justification='aprobado', expected_revision=self.rev())
        child = self.store.get_principle_revision(PROJECT_ID, 'statement-child')
        self.assertIn(statement.statement_id,
            self.store._gov_revision_statements(self.store._ensure_open(), PROJECT_ID, (child.revision_id,)))
        from mason.constitution import ConstitutionDraft, DraftRevisionRef, DraftStatus
        from tests.constitution.fixtures import make_policy
        case = CaseDecision(project_id=PROJECT_ID, case_id='statement-case', actor_id='reviewer',
            policy_digest=policy.digest_sha256,
            revision_refs=((child.revision_id, canonical_sha256(child.to_dict())),),
            facts=('hecho sintético',), omitted_facts=(), conditions=child.conditions,
            exceptions=child.exceptions, outcome='decisión', justification='razón',
            alternatives=('otra opción',), dissent=())
        self.store.record_case_decision(case, actor_id='reviewer', event_id='statement-case-event',
            expected_revision=self.rev())
        draft = ConstitutionDraft(draft_id='statement-draft', project_id=PROJECT_ID,
            manifest=(DraftRevisionRef(principle_id=identity.principle_id, revision_id=child.revision_id),),
            policy_ref=make_policy('policy-draft-statement'), status=DraftStatus.WORKING)
        self.store.commit(PROJECT_ID, EntityBatch(drafts=(draft,)), expected_revision=self.rev())
        for target_type, target_id in (('case', case.case_id), ('draft', draft.draft_id)):
            queue_review(store=self.store, project_id=PROJECT_ID, task_id='authorship-'+target_type,
                target_type=target_type, target_id=target_id, actor_id='admin',
                event_id='authorship-queue-'+target_type, reason='revisar', expected_revision=self.rev())
            with self.assertRaises(PersistenceError):
                self.store.transition_review_task(PROJECT_ID, 'authorship-'+target_type,
                    actor_id='author', event_id='authorship-claim-'+target_type,
                    action='claim', reason='revisar', expected_revision=self.rev())
        withdrawn = replace(statement, statement_id='source-withdrawn',
            parent_statement_id=statement.statement_id, consent=False, visibility='private')
        self.store.record_statement(withdrawn, actor_id='author', event_id='withdraw-event', expected_revision=self.rev())
        queue_review(store=self.store, project_id=PROJECT_ID, task_id='child-task',
            target_type='principle_revision', target_id=child.revision_id, actor_id='admin',
            event_id='child-queue', reason='revisar', expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            self.store.transition_review_task(PROJECT_ID, 'child-task', actor_id='author',
                event_id='child-author-claim', action='claim', reason='revisar', expected_revision=self.rev())
