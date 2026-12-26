"""Freeze all comparison arms before consuming the shared test set."""
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_id
from ..icai.experiment import _identity, _criterion, get_experiment
from ..icai.metrics import evaluate
from ..persistence.errors import PersistenceError
from ..preferences.splits import read_split
from .inputs import _load, _save, read_train_inputs
from .clustering import cluster, possible_tensions
from .models import GCAIComparisonProtocol


def _had_open_test(connection, project_id, dataset_id):
    rows = connection.execute('SELECT e.canonical_json FROM icai_experiments e JOIN icai_test_openings o ON e.project_id=o.project_id AND e.experiment_id=o.experiment_id WHERE e.project_id=?', (project_id,)).fetchall()
    from mason.contracts.canonical import parse_json_object
    if any(parse_json_object(bytes(row['canonical_json']))['dataset_id'] == dataset_id for row in rows):
        return True
    rows = connection.execute('SELECT a.canonical_json FROM gcai_artifacts a JOIN gcai_test_openings o ON a.project_id=o.project_id AND a.artifact_id=o.protocol_id WHERE a.project_id=?', (project_id,)).fetchall()
    return any(parse_json_object(bytes(row['canonical_json']))['dataset_id'] == dataset_id for row in rows)


def freeze_comparison(store, *, project_id, input_id, actor_id, protocol_id, icai_experiment_id,
                      generation_ids, predictor, baseline, expected_revision=None, expected_digest=None):
    require_id(protocol_id, 'protocol_id')
    if type(generation_ids) is not tuple or not generation_ids or len(set(generation_ids)) != len(generation_ids):
        raise ValueError('unique GCAI generation IDs are required')
    manifest, _, _ = read_train_inputs(store, project_id=project_id, input_id=input_id, actor_id=actor_id)
    icai = get_experiment(store, project_id, icai_experiment_id)
    if (icai['dataset_id'] != manifest['dataset_id'] or icai['manifest_digest'] != manifest['dataset_digest'] or
            icai['actor_id'] != actor_id or icai['predictor'] != _identity(predictor) or icai['baseline'] != _identity(baseline)):
        raise PersistenceError('REFERENCE_MISMATCH', 'ICAI comparison inputs differ')
    generations = []
    with store._read_transaction() as connection:
        previously_open = _had_open_test(connection, project_id, manifest['dataset_id'])
        for generation_id in generation_ids:
            artifact = _load(connection, project_id, generation_id, 'gcai_generation')
            if artifact['input_id'] != input_id or artifact['input_digest'] != canonical_sha256(manifest) or artifact['actor_id'] != actor_id:
                raise PersistenceError('REFERENCE_MISMATCH', 'GCAI generation does not match input manifest')
            generations.append(artifact)
    from ..persistence.runs import RunStatus
    usage = {}
    for generation in generations:
        run = store.get_run(project_id, generation['artifact_id'])
        if run.kind != 'gcai-generation' or run.status is not RunStatus.COMPLETED or len(run.outputs) != 1:
            raise PersistenceError('REFERENCE_MISMATCH', 'GCAI generation run unavailable')
        items = []
        for h in generation['hypotheses']:
            item = {'channel': h['channel'], 'statement': h['statement'], 'scope': h['scope'],
                    'conditions': h['conditions'], 'exceptions': h['exceptions'],
                    'support_ids': [x[0] for x in h['support']],
                    'counterexample_ids': [x[0] for x in h['counterexamples']],
                    'uncertainty': h['uncertainty'], 'editorial_attribution': h['editorial_attribution']}
            if h['hypothesis_id'] != 'gcai-hyp-' + canonical_sha256({'run_id': run.run_id, 'item': item}):
                raise PersistenceError('REFERENCE_MISMATCH', 'hypothesis identity differs from run')
            items.append(item)
        if canonical_sha256({'hypotheses': items}) != run.outputs[0].digest_sha256:
            raise PersistenceError('REFERENCE_MISMATCH', 'hypotheses differ from run output')
        usage[generation['artifact_id']] = run.usage.to_dict()
    usage[icai['generator_run_id']] = store.get_run(project_id, icai['generator_run_id']).usage.to_dict()
    dev = read_split(store, project_id, manifest['dataset_id'], manifest_digest=manifest['dataset_digest'],
                     split='dev', use='selection', actor_id=actor_id)
    icai_h = {h['hypothesis_id']: h for group in icai['clusters'] for h in group['members']}
    arms = {'icai': [_criterion(icai_h[key]) for key in icai['selected_ids']], 'contextual': [], 'general': []}
    hypotheses = []
    for generation in generations:
        for h in generation['hypotheses']:
            if h['channel'] != generation['channel']:
                raise PersistenceError('CORRUPT_RECORD', 'hypothesis channel mismatch')
            hypotheses.append(h)
            arms[h['channel']].append(_criterion(h))
    # Retain all generated alternatives and their counterexamples; no majority merges.
    dev_metrics = {key: evaluate(dev, predictor, tuple(value)) for key,value in arms.items()}
    dev_metrics['baseline'] = evaluate(dev, baseline, ())
    protocol = {'record_type': 'gcai_comparison_protocol', 'schema_version': '1.0', 'project_id': project_id,
        'artifact_id': protocol_id, 'actor_id': actor_id, 'input_id': input_id, 'input_digest': canonical_sha256(manifest),
        'dataset_id': manifest['dataset_id'], 'dataset_digest': manifest['dataset_digest'],
        'icai_experiment_id': icai_experiment_id, 'icai_digest': canonical_sha256(icai),
        'generation_ids': list(generation_ids), 'predictor': _identity(predictor), 'baseline': _identity(baseline),
        'arms': arms, 'hypotheses': hypotheses, 'clusters': cluster(hypotheses),
        'possible_tensions': possible_tensions(hypotheses), 'dev_metrics': dev_metrics,
        'comparison_type': 'exploratory' if previously_open else 'end_to_end',
        'rule': 'retain-all-gcai-alternatives-v1', 'fidelity': None,
        'generation_usage': usage, 'human_effort': None}
    GCAIComparisonProtocol.from_dict(protocol)
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        if _had_open_test(connection, project_id, manifest['dataset_id']) != previously_open:
            raise PersistenceError('STALE_REVISION', 'test exposure changed during freeze')
        _save(connection, project_id, protocol_id, 'gcai_comparison_protocol', protocol)
        store._gov_bump(connection, row)
    return protocol


def evaluate_comparison_once(store, *, project_id, protocol_id, actor_id, predictor, baseline,
                             expected_revision=None, expected_digest=None):
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        protocol = _load(connection, project_id, protocol_id, 'gcai_comparison_protocol')
        if protocol['actor_id'] != actor_id or protocol['predictor'] != _identity(predictor) or protocol['baseline'] != _identity(baseline):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor or predictor differs from frozen protocol')
        exploratory = protocol['comparison_type'] == 'exploratory' or _had_open_test(connection, project_id, protocol['dataset_id'])
        opening = {'project_id': project_id, 'protocol_id': protocol_id, 'protocol_digest': canonical_sha256(protocol),
                   'comparison_type': 'exploratory' if exploratory else 'end_to_end'}
        from mason.contracts.canonical import canonical_json_bytes, sha256_bytes
        raw = canonical_json_bytes(opening)
        connection.execute('INSERT INTO gcai_test_openings(project_id,protocol_id,canonical_json,digest_sha256) VALUES(?,?,?,?)',
                           (project_id, protocol_id, raw, sha256_bytes(raw)))
        state = store._gov_bump(connection, row)
    manifest, _, _ = read_train_inputs(store, project_id=project_id, input_id=protocol['input_id'], actor_id=actor_id)
    if canonical_sha256(manifest) != protocol['input_digest']:
        raise PersistenceError('STALE_REVISION', 'GCAI input manifest changed')
    test = read_split(store, project_id, protocol['dataset_id'], manifest_digest=protocol['dataset_digest'],
                      split='test', use='confirmatory', actor_id=actor_id, confirmatory=True)
    metrics = {key: evaluate(test, predictor, tuple(value)) for key,value in protocol['arms'].items()}
    metrics['baseline'] = evaluate(test, baseline, ())
    result = {'record_type': 'gcai_comparison_result', 'schema_version': '1.0', 'project_id': project_id,
              'artifact_id': protocol_id + '-result', 'protocol_id': protocol_id, 'protocol_digest': canonical_sha256(protocol),
              'comparison_type': opening['comparison_type'], 'metrics': metrics, 'fidelity': None,
              'generation_usage': protocol['generation_usage'], 'human_effort': None,
              'warning': 'Fixture metrics are not evidence of semantic fidelity or representativeness.'}
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, state.revision, state.digest_sha256)
        _save(connection, project_id, result['artifact_id'], 'gcai_comparison_result', result)
        store._gov_bump(connection, row)
    return result
