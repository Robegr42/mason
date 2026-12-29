import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mason.constitution.persistence import PersistenceError
from mason.constitution.persistence.runs import RunStatus
from mason.constitution.providers.fake import FakeProvider, FakeReply
from mason.constitution.training_data.bridge import (
    TrainingArtifactReader, get_post_training_ref, run_mock_post_training,
)
from mason.constitution.training_data.consent import record_case_consent
from mason.constitution.training_data.datasets import build_dataset
from mason.constitution.training_data.export import export_dataset
from mason.constitution.training_data.generation import generate
from mason.constitution.training_data.review import queue_candidate, queue_dataset, review_candidate
from tests.constitution.fixtures import PROJECT_ID
from tests.constitution.test_eval_cases import EvalFixture
import tests.constitution.test_training_flow as training_flow_module


class TrainingBridgeTests(EvalFixture):
    prepare_training = training_flow_module.TrainingFlowTests.prepare_training

    def package(self):
        case, _, digest = self.prepare_training()
        provider = FakeProvider(default_reply=FakeReply(text=json.dumps({
            'initial_response': 'Respuesta inicial', 'critique': 'Falta el límite',
            'revision': 'Incluye un límite observable', 'negative': 'Oculta el límite',
        })))
        judge = FakeProvider(default_reply=FakeReply(text=json.dumps({
            'applicable': 'true', 'label': 'pass', 'severity': 'high',
            'evidence_excerpt': 'límite observable', 'rationale': 'Explica el límite',
            'criterion_ids': ['observable'], 'diagnostic': None,
        })))
        generate(
            self.store, project_id=PROJECT_ID, dataset_id='training-eval',
            dataset_digest=digest, case_revision_id=case.revision_id,
            author_id='author', generation_id='bridge-generation',
            sft_candidate_id='bridge-sft', preference_candidate_id='bridge-preference',
            run_id='bridge-generation-run', judge_run_id='bridge-judge-run',
            provider=provider, judge_provider=judge,
        )
        identifiers=('bridge-sft', 'bridge-sft-critique', 'bridge-sft-revision', 'bridge-preference')
        for identifier in identifiers:
            queue_candidate(
                self.store, project_id=PROJECT_ID, candidate_id=identifier,
                task_id='task-'+identifier, actor_id='author', event_id='queue-'+identifier,
                expected_revision=self.rev(),
            )
            self.store.transition_review_task(
                PROJECT_ID, 'task-'+identifier, actor_id='reviewer',
                event_id='claim-'+identifier, action='claim', reason='fixture',
                expected_revision=self.rev(),
            )
            review_candidate(
                self.store, project_id=PROJECT_ID, task_id='task-'+identifier,
                actor_id='reviewer', review_id='review-'+identifier,
                decision='approve', reason='fixture', applicable=True, useful=True,
                compliant=True, expected_revision=self.rev(),
            )
        build_dataset(
            self.store, project_id=PROJECT_ID, dataset_id='bridge-dataset',
            author_id='author', release_id='release',
            release_digest=self.release.digest_sha256, candidate_ids=identifiers,
            run_id='bridge-dataset-run', expected_revision=self.rev(),
        )
        queue_dataset(
            self.store, project_id=PROJECT_ID, dataset_id='bridge-dataset',
            task_id='bridge-dataset-task', actor_id='author',
            event_id='bridge-dataset-queue', expected_revision=self.rev(),
        )
        self.store.transition_review_task(
            PROJECT_ID, 'bridge-dataset-task', actor_id='reviewer',
            event_id='bridge-dataset-claim', action='claim', reason='fixture',
            expected_revision=self.rev(),
        )
        review_candidate(
            self.store, project_id=PROJECT_ID, task_id='bridge-dataset-task',
            actor_id='reviewer', review_id='bridge-dataset-review',
            decision='approve', reason='fixture', applicable=True, useful=True,
            compliant=True, expected_revision=self.rev(),
        )
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = export_dataset(
            self.store, project_id=PROJECT_ID, dataset_id='bridge-dataset',
            actor_id='author', root=directory.name, package_name='package',
            run_id='bridge-export', expected_revision=self.rev(),
        )
        return case, digest, path

    def options(self, path, **changes):
        options = dict(
            project_id=PROJECT_ID, dataset_id='bridge-dataset', actor_id='author',
            export_run_id='bridge-export', package_path=path, run_id='mock-run',
            base_model_id='base-model', base_model_revision='v1', seed=17,
            expected_revision=self.rev(),
        )
        options.update(changes)
        return options

    def test_verified_mock_run_is_reproducible_and_not_an_eval_run(self):
        _, _, path = self.package()
        reader = TrainingArtifactReader(
            self.store, project_id=PROJECT_ID, dataset_id='bridge-dataset',
            actor_id='author', export_run_id='bridge-export', package_path=path,
        )
        self.assertEqual(reader.manifest['dataset']['config']['split'], 'train')
        self.assertEqual(reader.provenance_count, 4)
        self.assertEqual(len(tuple(reader.iter_records('sft'))), 3)
        self.assertEqual(len(tuple(reader.iter_records('preferences'))), 1)
        with self.assertRaises(ValueError):
            tuple(reader.iter_records('eval_cases'))
        result, run = run_mock_post_training(self.store, **self.options(path))
        self.assertEqual(result.counts, (3, 1))
        self.assertTrue(result.to_dict()['mock_only'])
        self.assertEqual(run.status, RunStatus.COMPLETED)
        self.assertEqual(run.parent_run_id, 'bridge-export')
        self.assertEqual(run.outputs[0].digest_sha256, result.digest_sha256)
        reference = get_post_training_ref(self.store, project_id=PROJECT_ID, run_id='mock-run')
        self.assertEqual(reference.to_dict()['base_model_revision'], 'v1')
        self.assertEqual(reference.to_dict()['kinds'], ['sft', 'preferences'])
        self.assertEqual(run.outputs[1].digest_sha256, reference.digest_sha256)
        again, prior = run_mock_post_training(self.store, **self.options(path))
        self.assertEqual((again.digest_sha256, prior), (result.digest_sha256, run))
        self.assertEqual(len(self.store.list_runs(PROJECT_ID, kind='post-training-mock')), 1)
        self.assertEqual(self.store.list_eval_runs(PROJECT_ID), ())
        with self.assertRaises(PersistenceError):
            run_mock_post_training(self.store, **self.options(path, seed=18))
        preferences, other_run = run_mock_post_training(
            self.store, **self.options(path, run_id='preference-only', kinds=('preferences',)),
        )
        self.assertEqual(preferences.counts, (1,))
        self.assertNotEqual(other_run.input_sha256, run.input_sha256)
        with self.store._transaction() as connection:
            connection.execute(
                "UPDATE training_artifacts SET digest_sha256=? WHERE project_id=? AND artifact_id=?",
                ('0' * 64, PROJECT_ID, 'mock-run'),
            )
        with self.assertRaises(PersistenceError) as corrupted:
            get_post_training_ref(self.store, project_id=PROJECT_ID, run_id='mock-run')
        self.assertEqual(corrupted.exception.code, 'CORRUPT_RECORD')

    def test_corruption_limits_and_unsafe_paths_reject_before_run(self):
        _, _, path = self.package()
        for limits in ({'max_total_bytes': 100}, {'max_lines': 1}):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                TrainingArtifactReader(
                    self.store, project_id=PROJECT_ID, dataset_id='bridge-dataset',
                    actor_id='author', export_run_id='bridge-export',
                    package_path=path, **limits,
                )
        link = Path(path.parent) / 'link'
        link.symlink_to(path, target_is_directory=True)
        with self.assertRaises(ValueError):
            run_mock_post_training(self.store, **self.options(link))
        with self.assertRaises(PersistenceError):
            run_mock_post_training(self.store, **self.options(path, project_id='other-project'))
        with self.assertRaises(PersistenceError):
            run_mock_post_training(self.store, **self.options(path, actor_id='reviewer'))
        (path / 'sft.jsonl').write_bytes(b'changed\n')
        with self.assertRaises(ValueError):
            run_mock_post_training(self.store, **self.options(path))
        with self.assertRaises(PersistenceError):
            self.store.get_run(PROJECT_ID, 'mock-run')

    def test_withdrawal_blocks_new_consumption(self):
        case, dataset_digest, path = self.package()
        record_case_consent(
            self.store, project_id=PROJECT_ID, dataset_id='training-eval',
            dataset_digest=dataset_digest, revision_id=case.revision_id,
            actor_id='author', event_id='bridge-withdraw', granted=False,
            reason='withdrawn', expected_revision=self.rev(),
        )
        with self.assertRaises(PersistenceError):
            run_mock_post_training(self.store, **self.options(path))
        with self.assertRaises(PersistenceError):
            self.store.get_run(PROJECT_ID, 'mock-run')

    def test_changed_policy_blocks_new_consumption(self):
        _, _, path = self.package()
        with self.store._read_transaction() as connection:
            policy = self.store._gov_policy(connection, PROJECT_ID)
        self.store.configure_governance(
            replace(policy, version='1.3'), actor_id='admin',
            event_id='bridge-policy-change', expected_revision=self.rev(),
        )
        with self.assertRaises(PersistenceError):
            run_mock_post_training(self.store, **self.options(path))
        with self.assertRaises(PersistenceError):
            self.store.get_run(PROJECT_ID, 'mock-run')

    def test_failed_final_revalidation_records_diagnostic(self):
        _, _, path = self.package()
        from mason.constitution.training_data import bridge
        original = bridge._compile
        calls = 0

        def altered(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise PersistenceError('REFERENCE_MISMATCH', 'fixture policy change')
            return original(*args, **kwargs)

        with patch.object(bridge, '_compile', side_effect=altered):
            with self.assertRaises(PersistenceError):
                run_mock_post_training(self.store, **self.options(path))
        run = self.store.get_run(PROJECT_ID, 'mock-run')
        self.assertEqual(run.status, RunStatus.FAILED)
        self.assertEqual(run.diagnostics[0].code, 'POST_TRAINING_CONSUMPTION_FAILED')
        self.assertEqual(run.outputs, ())
        with self.assertRaises(PersistenceError):
            get_post_training_ref(self.store, project_id=PROJECT_ID, run_id='mock-run')


if __name__ == '__main__':
    unittest.main()
