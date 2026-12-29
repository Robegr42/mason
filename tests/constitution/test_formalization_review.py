from dataclasses import replace

from mason.contracts.canonical import canonical_sha256
from mason.constitution.formalization.models import FormalizationRecord
from mason.constitution.formalization.service import evaluate_reviewed, register, record_analysis, get_result
from mason.constitution.persistence import PersistenceError
from tests.constitution.fixtures import PROJECT_ID
from tests.constitution.test_eval_cases import EvalFixture


class FormalizationReviewTests(EvalFixture):
    def setUp(self):
        super().setUp()
        policy = self.store.get_governance_policy(PROJECT_ID)
        policy = replace(policy, version='1.2', permissions=policy.permissions + (
            ('submit_evaluation', 'formalization', ('contributor',)),
            ('approve', 'formalization', ('reviewer',)),
            ('reject', 'formalization', ('reviewer',))))
        self.store.configure_governance(policy, actor_id='admin', event_id='policy-formal', expected_revision=self.rev())
        revision = self.store.get_principle_revision(PROJECT_ID, self.entry['revision_id'])
        self.record = FormalizationRecord(project_id=PROJECT_ID, formalization_id='formal-1', author_id='author',
            revision_id=revision.revision_id, revision_digest=canonical_sha256(revision.to_dict()),
            text=revision.text, scope_digest=canonical_sha256(revision.scope.to_dict()),
            conditions=revision.conditions, exceptions=revision.exceptions, predicates=('p',),
            formula=('var', 'p'), anchors=(('p','text',0,0,1,revision.text[:1]),))

    def test_review_and_cas_gate(self):
        record = self.record
        self.assertEqual(FormalizationRecord.from_dict(record.to_dict()), record)
        with self.assertRaises(PersistenceError):
            register(self.store, record, expected_revision=self.rev()-1)
        register(self.store, record, expected_revision=self.rev())
        with self.assertRaises(PersistenceError):
            evaluate_reviewed(self.store, PROJECT_ID, ('formal-1',))
        self.approve('formal-1','formalization','formal')
        result = evaluate_reviewed(self.store, PROJECT_ID, ('formal-1',))
        self.assertEqual(result.status, 'sat')
        self.assertEqual(dict(result.witness), {'p': True})
        artifact = record_analysis(self.store, PROJECT_ID, 'result-1', ('formal-1',),
                                   actor_id='author', expected_revision=self.rev())
        self.assertEqual(get_result(self.store, PROJECT_ID, 'result-1'), artifact)
        with self.assertRaises(PersistenceError):
            get_result(self.store, 'wrong-project', 'result-1')
        self.assertEqual(artifact['normative_effect'], 'none')
        contrary = record_analysis(self.store, PROJECT_ID, 'result-unsat', ('formal-1',),
                                   actor_id='author', expected_revision=self.rev(), assumptions=(('p', False),))
        self.assertEqual(contrary['status'], 'unsat')
        self.assertEqual(contrary['assumptions'], [['p', False]])
        with self.assertRaises(PersistenceError):
            record_analysis(self.store, PROJECT_ID, 'result-2', ('formal-1',),
                            actor_id='author', expected_revision=self.rev()-1)
        with self.assertRaises(PersistenceError):
            register(self.store, record, expected_revision=self.rev())

    def test_bad_anchor_and_stale_content(self):
        with self.assertRaises(ValueError):
            replace(self.record, anchors=(('p','text',0,0,1,'X'),))
        with self.assertRaises(PersistenceError):
            register(self.store, replace(self.record, revision_digest='f'*64), expected_revision=self.rev())

    def test_result_corruption_fails_closed(self):
        register(self.store, self.record, expected_revision=self.rev())
        self.approve('formal-1','formalization','corrupt')
        record_analysis(self.store, PROJECT_ID, 'bad-result', ('formal-1',),
                        actor_id='author', expected_revision=self.rev())
        self.store._ensure_open().execute("UPDATE formalization_results SET canonical_json=? WHERE project_id=? AND result_id=?", (b'{}', PROJECT_ID, 'bad-result'))
        with self.assertRaises(PersistenceError):
            get_result(self.store, PROJECT_ID, 'bad-result')
