"""Generate reason- or statement-grounded hypotheses with an offline provider."""
from mason.contracts.canonical import canonical_sha256, sha256_bytes
from ..persistence.errors import PersistenceError
from ..prompts.templates import T_GCAI_01
from ..providers.errors import ProviderError, ProviderErrorCode
from ..providers.execution import ExecutionPolicy, ExecutionLimits, GenerationRequest, ProviderExecutor
from ..providers.fake import FakeProvider
from ..icai.generation import _NoCache
from .inputs import read_train_inputs, _save
from .models import GCAIHypothesis


def generate(store, *, project_id, input_id, actor_id, run_id, channel, provider,
             seed, max_examples=100, limits=None):
    if type(provider) is not FakeProvider:
        raise ValueError('GCAI supports only FakeProvider offline')
    if channel not in ('contextual', 'general') or type(seed) is not int or type(max_examples) is not int or not 1 <= max_examples <= 100:
        raise ValueError('invalid channel, seed or budget')
    state = store.get_state(project_id)
    manifest, reasons, statements = read_train_inputs(store, project_id=project_id, input_id=input_id, actor_id=actor_id)
    references = {}
    records = []
    if channel == 'contextual':
        for pair, annotation in reasons:
            references[annotation.annotation_id] = (annotation.annotation_id, annotation.digest_sha256,
                                                     sha256_bytes(annotation.reason.encode('utf-8')))
            records.append({'id': annotation.annotation_id, 'prompt': pair.prompt,
                            'context': pair.context, 'responses': [r.to_dict() for r in pair.responses],
                            'displayed_order': list(annotation.displayed_order), 'choice': annotation.choice,
                            'reason': annotation.reason})
    else:
        for statement in statements:
            references[statement.statement_id] = (statement.statement_id, statement.digest_sha256,
                                                    sha256_bytes(statement.text.encode('utf-8')))
            records.append({'id': statement.statement_id, 'channel': statement.channel, 'text': statement.text})
    records.sort(key=lambda x: canonical_sha256({'seed': seed, 'id': x['id']}))
    records = records[:max_examples]
    references = {record['id']: references[record['id']] for record in records}
    if not records:
        raise ValueError('no authorized train input for channel')
    hypotheses = []
    def validate(payload):
        try:
            for item in payload['hypotheses']:
                if item['channel'] != channel:
                    raise ValueError('output channel mismatch')
                support = tuple(references[x] for x in item['support_ids'])
                counter = tuple(references[x] for x in item['counterexample_ids'])
                identifier = 'gcai-hyp-' + canonical_sha256({'run_id': run_id, 'item': item})
                hypotheses.append(GCAIHypothesis(hypothesis_id=identifier, run_id=run_id,
                    channel=channel, statement=item['statement'], scope=item['scope'],
                    conditions=tuple(item['conditions']), exceptions=tuple(item['exceptions']),
                    support=support, counterexamples=counter, uncertainty=item['uncertainty'],
                    editorial_attribution=item['editorial_attribution']))
            if len({h.hypothesis_id for h in hypotheses}) != len(hypotheses):
                raise ValueError('duplicate hypotheses')
            if read_train_inputs(store, project_id=project_id, input_id=input_id, actor_id=actor_id) != (manifest, reasons, statements):
                raise ValueError('inputs changed during generation')
        except (ValueError, KeyError, TypeError, PersistenceError) as exc:
            raise ProviderError(ProviderErrorCode.INVALID_SCHEMA, str(exc)) from exc
    ProviderExecutor(store, cache=_NoCache()).execute(GenerationRequest(
        run_id=run_id, policy=ExecutionPolicy(project_id=project_id, authorized_providers=(provider.descriptor.provider_id,)),
        template=T_GCAI_01, parameters={'inputs_json': records}, kind='gcai-generation', seed=seed,
        limits=limits or ExecutionLimits(max_calls=1, max_retries=0)), provider, payload_validator=validate)
    artifact = {'record_type': 'gcai_generation', 'schema_version': '1.0', 'project_id': project_id,
                'artifact_id': run_id, 'input_id': input_id, 'input_digest': canonical_sha256(manifest),
                'actor_id': actor_id, 'channel': channel, 'seed': seed, 'max_examples': max_examples,
                'sample_ids': sorted(references), 'hypotheses': [h.to_dict() for h in hypotheses]}
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, state.revision, state.digest_sha256)
        _save(connection, project_id, run_id, 'gcai_generation', artifact)
        store._gov_bump(connection, row)
    return tuple(hypotheses)
