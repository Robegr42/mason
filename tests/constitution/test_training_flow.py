import json
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mason.contracts import PermissionPurpose, PermissionStatus, SourcePermission, SourceRecord, SourceStatus
from mason.contracts.canonical import canonical_sha256
from mason.constitution.evaluation.repository import register
from mason.constitution.evaluation.splits import create_dataset
from mason.constitution.persistence.ports import EntityBatch
from mason.constitution.providers.fake import FakeProvider, FakeReply
from mason.constitution.training_data.consent import record_case_consent
from mason.constitution.training_data.generation import generate
from mason.constitution.training_data.review import queue_candidate, review_candidate
from mason.constitution.training_data.review import queue_dataset
from mason.constitution.training_data.datasets import build_dataset
from mason.constitution.training_data.export import export_dataset, read_package
from mason.constitution.persistence import PersistenceError
from mason.contracts.canonical import sha256_bytes
from mason.constitution.preferences.models import PreferencePair, PreferenceAnnotation, Response
from mason.constitution.preferences.service import register_batch
from mason.constitution.preferences.splits import create_dataset as create_preference_dataset
from mason.constitution.training_data.repository import register_preference_candidate
from tests.constitution.fixtures import PROJECT_ID
from tests.constitution.test_eval_cases import EvalFixture


class TrainingFlowTests(EvalFixture):
    def prepare_training(self):
        with self.store._read_transaction() as connection:
            policy=self.store._gov_policy(connection,PROJECT_ID)
        policy=replace(policy,version='1.2',permissions=policy.permissions+(
            ('submit_training','training_candidate',('contributor',)),
            ('approve','training_candidate',('reviewer',)),('reject','training_candidate',('reviewer',)),
            ('build_training_dataset','training_dataset',('contributor',)),
            ('approve','training_dataset',('reviewer',)),('reject','training_dataset',('reviewer',)),
            ('export_training','training_dataset',('contributor',))))
        policy=replace(policy,permissions=policy.permissions+(
            ('consume_training','training_dataset',('contributor',)),))
        self.store.configure_governance(policy,actor_id='admin',event_id='policy-training',expected_revision=self.rev())
        self.approve('rubric','eval_rubric','rubric')
        originals,_=self.generate()
        sources=tuple(SourceRecord(project_id=PROJECT_ID,source_id=f'train-source-{i}',source_revision='v1',
            source_type='text',source_sha256=f'{i+1:064x}',document_id=f'doc-{i}',license='fixture license',
            status=SourceStatus.ACCEPTED,permissions=(
                SourcePermission(purpose=PermissionPurpose.EVALUATION,status=PermissionStatus.ALLOWED),
                SourcePermission(purpose=PermissionPurpose.TRAINING,status=PermissionStatus.ALLOWED)))
            for i in range(len(originals)))
        self.store.commit(PROJECT_ID,EntityBatch(sources=sources),expected_revision=self.rev())
        cases=[]
        for i,(original,source) in enumerate(zip(originals,sources)):
            case=replace(original,case_id=f'training-case-{i}',revision_id=f'training-rev-{i}',
                family_id=f'training-family-{i}',turns=(('user',f'Caso único {i}'),),
                source_refs=((source.source_id,source.source_revision,canonical_sha256(source.to_dict())),),
                origin='synthetic_fixture',generator_run_id=None,kind='positive',expected_applicability='applicable')
            register(self.store,case,actor_id='author',expected_revision=self.rev())
            self.approve(case.revision_id,'eval_case',f'train-{i}')
            cases.append(case)
        dataset=create_dataset(self.store,project_id=PROJECT_ID,dataset_id='training-eval',actor_id='author',
            release_id='release',release_digest=self.release.digest_sha256,case_revision_ids=tuple(c.revision_id for c in cases),
            seed='training',expected_revision=self.rev())
        train_id=next(e['revision_id'] for e in dataset['entries'] if e['split']=='train')
        case=next(c for c in cases if c.revision_id==train_id)
        digest=canonical_sha256(dataset)
        record_case_consent(self.store,project_id=PROJECT_ID,dataset_id='training-eval',dataset_digest=digest,
            revision_id=train_id,actor_id='author',event_id='training-consent',granted=True,reason='fixture',expected_revision=self.rev())
        return case,dataset,digest

    def test_human_preference_uses_canonical_response_identity(self):
        case,dataset,digest=self.prepare_training()
        from mason.constitution.evaluation.repository import _load
        with self.store._read_transaction() as connection:
            cases=[_load(connection,PROJECT_ID,entry['revision_id'],'test_case_revision') for entry in dataset['entries']]
        pairs=[]; annotations=[]
        for i,item in enumerate(cases):
            doc='doc-'+item.revision_id.rsplit('-',1)[1]
            p=PreferencePair(project_id=PROJECT_ID,scenario_id=item.case_id,scenario_version='1.0',family_id=item.family_id,
                prompt=item.turns[0][1],context=None,responses=(Response(response_id=f'left-{i}',text=f'respuesta izquierda {i}'),
                Response(response_id=f'right-{i}',text=f'respuesta derecha {i}')),language='es',scope='general',document_id=doc)
            vote=PreferenceAnnotation(project_id=PROJECT_ID,annotation_id=f'vote-{i}',pair_id=p.pair_id,
                actor_pseudonym='participant',origin='human',displayed_order=(f'right-{i}',f'left-{i}'),choice=f'right-{i}',
                timestamp_utc='2026-12-25T00:00:00Z',purposes=('induction','training'),visibility='project')
            pairs.append(p); annotations.append(vote)
        index=next(i for i,item in enumerate(cases) if item.revision_id==case.revision_id)
        tie=replace(annotations[index],annotation_id='vote-tie',choice='tie')
        no_consent=replace(annotations[index],annotation_id='vote-no-training',purposes=('induction',))
        register_batch(self.store,PROJECT_ID,tuple(pairs),tuple(annotations)+(tie,no_consent),expected_revision=self.rev())
        frozen=create_preference_dataset(self.store,PROJECT_ID,'human-preferences',seed='seed',actor_id='author',
                                          expected_revision=self.rev())
        candidate=register_preference_candidate(self.store,project_id=PROJECT_ID,candidate_id='human-candidate',author_id='author',
            dataset_id='training-eval',dataset_digest=digest,case_revision_id=case.revision_id,
            preference_dataset_id='human-preferences',preference_dataset_digest=frozen.digest_sha256,
            annotation_id=annotations[index].annotation_id,expected_revision=self.rev())
        self.assertEqual(candidate.to_dict()['record']['chosen'],f'respuesta derecha {index}')
        self.assertEqual(candidate.to_dict()['record']['rejected'],f'respuesta izquierda {index}')
        queue_candidate(self.store,project_id=PROJECT_ID,candidate_id='human-candidate',task_id='human-task',
                        actor_id='author',event_id='human-queue',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,'human-task',actor_id='reviewer',event_id='human-claim',
                                          action='claim',reason='revisar',expected_revision=self.rev())
        review_candidate(self.store,project_id=PROJECT_ID,task_id='human-task',actor_id='reviewer',review_id='human-review',
            decision='approve',reason='revisado',applicable=True,useful=True,compliant=True,expected_revision=self.rev())
        manifest=build_dataset(self.store,project_id=PROJECT_ID,dataset_id='human-training',author_id='author',
            release_id='release',release_digest=self.release.digest_sha256,candidate_ids=('human-candidate',),
            run_id='human-dataset-run',expected_revision=self.rev())
        codes={x['annotation_ref']:x['code'] for x in manifest.to_dict()['screenings'][0]['items']}
        self.assertEqual(codes['vote-tie'],'NON_BINARY_TIE')
        self.assertEqual(codes['vote-no-training'],'TRAINING_CONSENT_REQUIRED')
        self.assertEqual(codes[annotations[index].annotation_id],'SELECTED')

    def test_fake_generation_is_provisional_and_reviewed(self):
        case,dataset,digest=self.prepare_training()
        provider=FakeProvider(default_reply=FakeReply(text=json.dumps({'initial_response':'Respuesta inicial',
            'critique':'No explica un límite observable','revision':'Explica un límite concreto',
            'negative':'Oculta el límite'})))
        judge=FakeProvider(default_reply=FakeReply(text=json.dumps({'applicable':'true','label':'pass','severity':'high',
            'evidence_excerpt':'límite concreto','rationale':'Indica un límite','criterion_ids':['observable'],'diagnostic':None})))
        candidates=generate(self.store,project_id=PROJECT_ID,dataset_id='training-eval',dataset_digest=digest,
            case_revision_id=case.revision_id,author_id='author',generation_id='generation',sft_candidate_id='sft',
            preference_candidate_id='preference',run_id='generation-run',judge_run_id='judge-run',
            provider=provider,judge_provider=judge)
        self.assertEqual({item.to_dict()['kind'] for item in candidates},{'sft','preferences'})
        for candidate in candidates:
            identifier=candidate.to_dict()['candidate_id']
            queue_candidate(self.store,project_id=PROJECT_ID,candidate_id=identifier,task_id='task-'+identifier,
                            actor_id='author',event_id='queue-'+identifier,expected_revision=self.rev())
            self.store.transition_review_task(PROJECT_ID,'task-'+identifier,actor_id='reviewer',event_id='claim-'+identifier,
                                              action='claim',reason='revisar',expected_revision=self.rev())
            review_candidate(self.store,project_id=PROJECT_ID,task_id='task-'+identifier,actor_id='reviewer',
                review_id='review-'+identifier,decision='approve',reason='aprobado',applicable=True,useful=True,
                compliant=True,expected_revision=self.rev())
        manifest=build_dataset(self.store,project_id=PROJECT_ID,dataset_id='training-dataset',author_id='author',
            release_id='release',release_digest=self.release.digest_sha256,
            candidate_ids=('sft','sft-critique','sft-revision','preference'),
            run_id='dataset-run',expected_revision=self.rev())
        self.assertEqual(manifest.to_dict()['status'],'validated')
        queue_dataset(self.store,project_id=PROJECT_ID,dataset_id='training-dataset',task_id='task-dataset',
                      actor_id='author',event_id='queue-dataset',expected_revision=self.rev())
        self.store.transition_review_task(PROJECT_ID,'task-dataset',actor_id='reviewer',event_id='claim-dataset',
                                          action='claim',reason='revisar',expected_revision=self.rev())
        review_candidate(self.store,project_id=PROJECT_ID,task_id='task-dataset',actor_id='reviewer',
            review_id='review-dataset',decision='approve',reason='aprobado',applicable=True,useful=True,
            compliant=True,expected_revision=self.rev())
        with tempfile.TemporaryDirectory() as directory:
            args=dict(project_id=PROJECT_ID,dataset_id='training-dataset',actor_id='author',root=directory,
                      package_name='package',run_id='export-run',expected_revision=self.rev())
            path=export_dataset(self.store,**args)
            package,records,provenance=read_package(path,expected_manifest_digest=sha256_bytes((path/'manifest.json').read_bytes()))
            self.assertEqual(package['status'],'training_ready')
            self.assertEqual(len(records['sft']),3); self.assertEqual(len(records['preferences']),1)
            self.assertEqual(len(provenance),4)
            self.assertTrue(any(row['response']=='No explica un límite observable' for row in records['sft']))
            self.assertTrue(any('crítica observable:' in row['messages'][-1]['content'] for row in records['sft']))
            self.assertEqual(export_dataset(self.store,**args),path)
            duplicate=export_dataset(self.store,**{**args,'package_name':'duplicate','run_id':'export-duplicate'})
            self.assertEqual({p.name:p.read_bytes() for p in path.iterdir()},
                             {p.name:p.read_bytes() for p in duplicate.iterdir()})
            with self.assertRaises(ValueError):
                export_dataset(self.store,**{**args,'package_name':'../escape','run_id':'unsafe'})
            with self.assertRaises(PersistenceError):
                export_dataset(self.store,**{**args,'package_name':'stale','run_id':'stale','expected_revision':0})
            (Path(directory)/'incomplete').mkdir()
            with self.assertRaises(FileExistsError):
                export_dataset(self.store,**{**args,'package_name':'incomplete','run_id':'incomplete-run'})
            (Path(directory)/'link').symlink_to(path,target_is_directory=True)
            with self.assertRaises(FileExistsError):
                export_dataset(self.store,**{**args,'package_name':'link','run_id':'link-run'})
            with patch('mason.constitution.training_data.export._rename_noreplace',side_effect=OSError('fixture failure')):
                with self.assertRaises(OSError):
                    export_dataset(self.store,**{**args,'package_name':'failed','run_id':'failed-run'})
            self.assertFalse((Path(directory)/'failed').exists())
            self.assertFalse(any(p.name.startswith('.training-') for p in Path(directory).iterdir()))
            (path/'sft.jsonl').write_bytes(b'broken\n')
            with self.assertRaises(ValueError):
                read_package(path,expected_manifest_digest=sha256_bytes((path/'manifest.json').read_bytes()))
            record_case_consent(self.store,project_id=PROJECT_ID,dataset_id='training-eval',dataset_digest=digest,
                revision_id=case.revision_id,actor_id='author',event_id='withdraw-training',granted=False,
                reason='retirada',expected_revision=self.rev())
            with self.assertRaises(PersistenceError):
                export_dataset(self.store,**{**args,'package_name':'after-withdrawal','run_id':'new-export','expected_revision':self.rev()})
            self.assertFalse((Path(directory)/'after-withdrawal').exists())
