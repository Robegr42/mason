"""Generate reviewable hypotheses from consented train examples only."""
from mason.contracts.canonical import canonical_sha256, canonical_json_bytes, sha256_bytes
from ..preferences.splits import read_split
from ..persistence.errors import PersistenceError
from ..prompts.templates import T_ICAI_01
from ..providers.execution import ExecutionPolicy, ExecutionLimits, GenerationRequest, ProviderExecutor
from ..providers.fake import FakeProvider
from ..providers.errors import ProviderError, ProviderErrorCode
from .models import ICAIHypothesis, validate_train_references
from .sampling import sample_train


class _NoCache:
    def get(self, key):
        return None

    def put(self, key, value):
        pass


def generate(store, *, project_id, dataset_id, manifest_digest, actor_id, run_id,
             seed, max_examples, provider, limits=None):
    """Use only the offline fake provider; external feedback use is not authorized.

    The provider run records generation; references are validated after decoding.
    Failed validation never materializes a candidate or populates a result cache.
    """
    if type(provider) is not FakeProvider:
        raise ValueError('ICAI generation currently permits only FakeProvider')
    if type(seed) is not int:
        raise ValueError('seed must be an integer')
    kwargs = dict(manifest_digest=manifest_digest, split='train', use='generation', actor_id=actor_id)
    state = store.get_state(project_id)
    train = read_split(store, project_id, dataset_id, **kwargs)
    sampled, exclusions = sample_train(train, seed=str(seed), max_examples=max_examples)
    if not sampled:
        raise ValueError('no binary train examples')
    payload = []
    for pair, annotation in sampled:
        payload.append({'annotation_id': annotation.annotation_id, 'prompt': pair.prompt,
                        'context': pair.context, 'scope': pair.scope, 'language': pair.language,
                        'responses': [r.to_dict() for r in pair.responses],
                        'displayed_order': list(annotation.displayed_order), 'choice': annotation.choice})
    hypotheses = []
    def validate_output(payload):
        try:
            for item in payload['hypotheses']:
                hypothesis_id = 'hyp-' + canonical_sha256({'run_id': run_id, 'hypothesis': item})
                hypothesis = ICAIHypothesis(hypothesis_id=hypothesis_id, generator_run_id=run_id,
                    statement=item['statement'], scope=item['scope'], conditions=tuple(item['conditions']),
                    exceptions=tuple(item['exceptions']), support_ids=tuple(item['support_ids']),
                    counterexample_ids=tuple(item['counterexample_ids']), uncertainty=item['uncertainty'])
                validate_train_references(hypothesis, sampled)
                hypotheses.append(hypothesis)
            if len({h.hypothesis_id for h in hypotheses}) != len(hypotheses):
                raise ValueError('duplicate hypotheses')
            if read_split(store, project_id, dataset_id, **kwargs) != train:
                raise ValueError('train dataset changed during generation')
        except (ValueError, KeyError, TypeError, PersistenceError) as exc:
            raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, str(exc)) from exc

    ProviderExecutor(store, cache=_NoCache()).execute(GenerationRequest(
        run_id=run_id, policy=ExecutionPolicy(project_id=project_id,
                authorized_providers=(provider.descriptor.provider_id,)),
        template=T_ICAI_01, parameters={'preferences_json': payload},
        kind='icai-generation', seed=seed, limits=limits or ExecutionLimits(max_calls=1, max_retries=0),
    ), provider, payload_validator=validate_output)
    report = {'record_type': 'icai_generation', 'schema_version': '1.0', 'project_id': project_id,
              'run_id': run_id, 'dataset_id': dataset_id, 'manifest_digest': manifest_digest,
              'actor_id': actor_id, 'seed': seed, 'max_examples': max_examples,
              'sample': [{'annotation_id': a.annotation_id, 'annotation_digest': a.digest_sha256,
                          'pair_digest': p.digest_sha256, 'family_id': p.family_id, 'scope': p.scope,
                          'language': p.language, 'origin': a.origin,
                          'displayed_order': list(a.displayed_order)} for p, a in sampled],
              'excluded_nonbinary': exclusions, 'train_total': len(train),
              'hypotheses': [h.to_dict() for h in hypotheses]}
    raw = canonical_json_bytes(report)
    with store._transaction() as connection:
        project = store._require_project_row(connection, project_id)
        store._validate_expected(connection, project, state.revision, state.digest_sha256)
        connection.execute('INSERT INTO icai_generations(project_id,run_id,canonical_json,digest_sha256) VALUES(?,?,?,?)',
                           (project_id, run_id, raw, sha256_bytes(raw)))
        store._gov_bump(connection, project)
    return tuple(hypotheses), exclusions
