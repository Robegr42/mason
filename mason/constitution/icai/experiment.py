"""Freeze a dev-selected experiment before consuming its held-out test set."""
from __future__ import annotations

from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_id
from ..persistence.errors import PersistenceError
from ..preferences.splits import read_split
from .clustering import cluster
from .metrics import evaluate
from .models import ICAIExperiment, ICAIHypothesis, validate_train_references


def _identity(predictor):
    identity = getattr(predictor, 'identity', None)
    if type(identity) is not dict or not identity:
        raise ValueError('predictor must declare a nonempty JSON identity')
    return parse_json_object(canonical_json_bytes(identity))


def _criterion(h):
    return {'statement': h['statement'], 'scope': h['scope'],
            'conditions': h['conditions'], 'exceptions': h['exceptions']}


def _item(h):
    return {'statement': h.statement, 'scope': h.scope, 'conditions': list(h.conditions),
            'exceptions': list(h.exceptions), 'support_ids': list(h.support_ids),
            'counterexample_ids': list(h.counterexample_ids), 'uncertainty': h.uncertainty}


def _load(connection, table, project_id, experiment_id):
    row = connection.execute(f'SELECT canonical_json, digest_sha256 FROM {table} WHERE project_id=? AND experiment_id=?',
                             (project_id, experiment_id)).fetchone()
    if row is None:
        raise PersistenceError('ENTITY_NOT_FOUND', 'ICAI artifact unavailable')
    raw = bytes(row['canonical_json'])
    if sha256_bytes(raw) != row['digest_sha256']:
        raise PersistenceError('CORRUPT_RECORD', 'ICAI artifact digest mismatch')
    data = parse_json_object(raw)
    if canonical_json_bytes(data) != raw or data.get('project_id') != project_id or data.get('experiment_id') != experiment_id:
        raise PersistenceError('CORRUPT_RECORD', 'ICAI artifact identity mismatch')
    if table == 'icai_experiments':
        try:
            ICAIExperiment.from_dict(data)
        except (ValueError, KeyError, TypeError) as exc:
            raise PersistenceError('CORRUPT_RECORD', 'invalid ICAI experiment') from exc
    return data


def _insert(connection, table, data):
    raw = canonical_json_bytes(data)
    connection.execute(f'INSERT INTO {table}(project_id,experiment_id,canonical_json,digest_sha256) VALUES(?,?,?,?)',
                       (data['project_id'], data['experiment_id'], raw, sha256_bytes(raw)))


def freeze(store, *, project_id, dataset_id, manifest_digest, actor_id, experiment_id,
           hypotheses, predictor, baseline, max_selected, expected_revision=None, expected_digest=None):
    """Score hypotheses on dev, then atomically freeze the selection and settings."""
    require_id(experiment_id, 'experiment_id')
    if type(hypotheses) is not tuple or not hypotheses or any(not isinstance(h, ICAIHypothesis) for h in hypotheses):
        raise ValueError('nonempty tuple of hypotheses required')
    if type(max_selected) is not int or not 1 <= max_selected <= 50 or len(hypotheses) > 50:
        raise ValueError('invalid hypothesis limits')
    if len({h.hypothesis_id for h in hypotheses}) != len(hypotheses):
        raise ValueError('duplicate hypothesis')
    predictor_identity, baseline_identity = _identity(predictor), _identity(baseline)
    run_ids = {h.generator_run_id for h in hypotheses}
    if len(run_ids) != 1:
        raise ValueError('hypotheses must come from one generation run')
    run = store.get_run(project_id, next(iter(run_ids)))
    with store._read_transaction() as connection:
        row = connection.execute('SELECT canonical_json,digest_sha256 FROM icai_generations WHERE project_id=? AND run_id=?',
                                 (project_id, run.run_id)).fetchone()
        if row is None or sha256_bytes(bytes(row['canonical_json'])) != row['digest_sha256']:
            raise PersistenceError('REFERENCE_MISMATCH', 'generation artifact is unavailable')
        generation = parse_json_object(bytes(row['canonical_json']))
    if (generation['project_id'] != project_id or generation['run_id'] != run.run_id or
        generation['dataset_id'] != dataset_id or generation['manifest_digest'] != manifest_digest or
        generation['actor_id'] != actor_id or generation['hypotheses'] != [h.to_dict() for h in hypotheses]):
        raise PersistenceError('REFERENCE_MISMATCH', 'generation artifact does not match experiment')
    from ..persistence.runs import RunStatus
    if run.status is not RunStatus.COMPLETED or run.kind != 'icai-generation' or len(run.outputs) != 1:
        raise ValueError('generation run is unavailable or incomplete')
    for h in hypotheses:
        expected_id = 'hyp-' + canonical_sha256({'run_id': run.run_id, 'hypothesis': _item(h)})
        if h.hypothesis_id != expected_id:
            raise ValueError('hypothesis identity does not match generation output')
    payload = {'hypotheses': [_item(h) for h in hypotheses]}
    if canonical_sha256(payload) != run.outputs[0].digest_sha256:
        raise ValueError('hypotheses do not match the generation run output')
    common = dict(manifest_digest=manifest_digest, actor_id=actor_id)
    train = read_split(store, project_id, dataset_id, split='train', use='generation', **common)
    sample_ids = {entry['annotation_id'] for entry in generation['sample']}
    sampled_train = tuple((p, a) for p, a in train if a.annotation_id in sample_ids)
    if {a.annotation_id for _, a in sampled_train} != sample_ids:
        raise PersistenceError('REFERENCE_MISMATCH', 'generation sample is no longer available')
    for h in hypotheses:
        validate_train_references(h, sampled_train)
    dev = read_split(store, project_id, dataset_id, split='dev', use='selection', **common)
    baseline_metrics = evaluate(dev, baseline, ())
    scores = []
    for members in cluster(hypotheses):
        representative = members[0]
        metrics = evaluate(dev, predictor, (_criterion(representative.to_dict()),))
        overall = metrics['overall']
        # Undefined accuracy sorts after all defined scores. Preserve whole clusters.
        score = overall['accuracy'] if overall['accuracy'] is not None else -1.0
        scores.append((score, overall['coverage'] or 0.0, representative.hypothesis_id, members, metrics))
    scores.sort(key=lambda row: (-row[0], -row[1], row[2]))
    baseline_accuracy = baseline_metrics['overall']['accuracy']
    baseline_coverage = baseline_metrics['overall']['coverage'] or 0.0
    eligible = [row for row in scores if row[0] >= 0 and (baseline_accuracy is None or
                row[0] > baseline_accuracy or (row[0] == baseline_accuracy and row[1] > baseline_coverage))]
    chosen = []
    scopes = set()
    while eligible and len(chosen) < max_selected:
        # Prefer an unseen scope; accuracy/coverage ordering breaks ties deterministically.
        index = next((i for i, row in enumerate(eligible) if row[3][0].scope not in scopes), 0)
        row = eligible.pop(index)
        chosen.append(row)
        scopes.add(row[3][0].scope)
    experiment_run_id = 'icai-' + canonical_sha256({'project_id': project_id, 'experiment_id': experiment_id})
    data = {'record_type': 'icai_experiment', 'schema_version': '1.0', 'project_id': project_id,
            'experiment_id': experiment_id, 'dataset_id': dataset_id, 'manifest_digest': manifest_digest,
            'actor_id': actor_id, 'generator_run_id': run.run_id, 'experiment_run_id': experiment_run_id,
            'predictor': predictor_identity, 'baseline': baseline_identity,
            'generator': {'seed': run.seed, 'provider_id': run.provider_id, 'model_id': run.model_id,
                          'prompt_sha256': run.prompt_sha256, 'config_sha256': run.config_sha256},
            'train_support': sorted([{'annotation_id': a.annotation_id, 'digest_sha256': a.digest_sha256}
                                     for _, a in train if a.annotation_id in {i for h in hypotheses for i in h.support_ids + h.counterexample_ids}],
                                    key=lambda item: item['annotation_id']),
            'selection_algorithm': 'dev-accuracy-coverage-scope-v1', 'max_selected': max_selected,
            'clusters': [{'members': [h.to_dict() for h in members], 'dev_metrics': metrics}
                         for _, _, _, members, metrics in scores],
            'selected_ids': [members[0].hypothesis_id for _, _, _, members, _ in chosen],
            'dev_baseline': baseline_metrics,
            'warning': 'Small, potentially biased samples; hypotheses are not authority.'}
    ICAIExperiment.from_dict(data)
    from ..persistence.runs import RunCreate, RunStatus
    created = store.create_run(RunCreate(run_id=experiment_run_id, project_id=project_id,
        kind='icai-experiment', parent_run_id=run.run_id, input_sha256=manifest_digest,
        config_sha256=canonical_sha256({'predictor': predictor_identity, 'baseline': baseline_identity,
                                      'max_selected': max_selected, 'algorithm': 'dev-accuracy-coverage-scope-v1'}),
        policy_sha256=run.policy_sha256, seed=run.seed))
    running = store.update_run(project_id, experiment_run_id, expected_version=created.version, status=RunStatus.RUNNING)
    try:
        with store._transaction() as connection:
            project = store._require_project_row(connection, project_id)
            store._validate_expected(connection, project, expected_revision, expected_digest)
            _insert(connection, 'icai_experiments', data)
            store._gov_bump(connection, project)
    except BaseException:
        store.update_run(project_id, experiment_run_id, expected_version=running.version, status=RunStatus.FAILED)
        raise
    return data


def get_experiment(store, project_id, experiment_id):
    with store._read_transaction() as connection:
        return _load(connection, 'icai_experiments', project_id, experiment_id)


def get_result(store, project_id, experiment_id):
    with store._read_transaction() as connection:
        return _load(connection, 'icai_results', project_id, experiment_id)


def evaluate_test_once(store, *, project_id, experiment_id, actor_id, predictor, baseline,
                       expected_revision=None, expected_digest=None):
    """Burn the unique test opening before reading test; failures cannot be retried."""
    with store._transaction() as connection:
        project = store._require_project_row(connection, project_id)
        store._validate_expected(connection, project, expected_revision, expected_digest)
        data = _load(connection, 'icai_experiments', project_id, experiment_id)
        if data['actor_id'] != actor_id or data['predictor'] != _identity(predictor) or data['baseline'] != _identity(baseline):
            raise ValueError('actor or predictor differs from frozen experiment')
        opening = {'record_type': 'icai_test_opening', 'schema_version': '1.0',
                   'project_id': project_id, 'experiment_id': experiment_id,
                   'experiment_digest': canonical_sha256(data), 'actor_id': actor_id}
        _insert(connection, 'icai_test_openings', opening)
        state = store._gov_bump(connection, project)
    try:
        return _evaluate_claimed(store, project_id, experiment_id, actor_id, predictor, baseline, data, state)
    except BaseException:
        from ..persistence.runs import RunStatus
        run = store.get_run(project_id, data['experiment_run_id'])
        if run.status is RunStatus.RUNNING:
            store.update_run(project_id, run.run_id, expected_version=run.version, status=RunStatus.PARTIAL)
        raise


def _evaluate_claimed(store, project_id, experiment_id, actor_id, predictor, baseline, data, state):
    test = read_split(store, project_id, data['dataset_id'], manifest_digest=data['manifest_digest'],
                      split='test', use='confirmatory', actor_id=actor_id, confirmatory=True)
    members = [member for group in data['clusters'] for member in group['members']]
    selected = {item['hypothesis_id']: item for item in members}
    statements = tuple(_criterion(selected[identifier]) for identifier in data['selected_ids'])
    result = {'record_type': 'icai_test_result', 'schema_version': '1.0',
              'project_id': project_id, 'experiment_id': experiment_id,
              'experiment_digest': canonical_sha256(data),
              'selection_metrics': evaluate(test, predictor, statements),
              'baseline_metrics': evaluate(test, baseline, ()),
              'warning': 'Small, potentially biased samples; fake predictions do not establish real-world validity.'}
    with store._transaction() as connection:
        project = store._require_project_row(connection, project_id)
        store._validate_expected(connection, project, state.revision, state.digest_sha256)
        _insert(connection, 'icai_results', result)
        store._gov_bump(connection, project)
    from ..persistence.runs import RunOutputRef, RunStatus
    run = store.get_run(project_id, data['experiment_run_id'])
    store.update_run(project_id, run.run_id, expected_version=run.version, status=RunStatus.COMPLETED,
                     outputs=(RunOutputRef(artifact_type='icai-experiment', artifact_id=experiment_id,
                                           digest_sha256=canonical_sha256(data)),
                              RunOutputRef(artifact_type='icai-test-result', artifact_id=experiment_id,
                                           digest_sha256=canonical_sha256(result))))
    return result


def proposed_candidates(data):
    """Build proposed candidates, preserving exactly the selected train support."""
    from ..core.models import Candidate, Origin, OriginKind
    members = {item['hypothesis_id']: item for group in data['clusters'] for item in group['members']}
    candidates = []
    for identifier in data['selected_ids']:
        item = members[identifier]
        candidates.append(Candidate(candidate_id='candidate-' + canonical_sha256({'experiment': data['experiment_id'], 'hypothesis': identifier}),
            project_id=data['project_id'], origin=Origin(kind=OriginKind.FEEDBACK,
                feedback_ids=tuple(item['support_ids']), generator_run_id=item['generator_run_id']),
            suggested_statement=item['statement'], suggested_scope=item['scope'],
            conditions=tuple(item['conditions']), exceptions=tuple(item['exceptions']),
            doubts=(item['uncertainty'],), schema_version='1.1'))
    return tuple(candidates)


def validate_feedback_candidates(store, project_id, candidates, expected_digest):
    """Validate feedback candidates against a current frozen selection before CAS."""
    from ..core.models import OriginKind
    feedback = tuple(c for c in candidates if c.origin.kind is OriginKind.FEEDBACK)
    if not feedback:
        return
    if expected_digest is None:
        raise PersistenceError('INVALID_BATCH', 'feedback candidates require a state digest CAS')
    with store._read_transaction() as connection:
        rows = connection.execute('SELECT experiment_id FROM icai_experiments WHERE project_id=?', (project_id,)).fetchall()
        experiments = [_load(connection, 'icai_experiments', project_id, r['experiment_id']) for r in rows]
    for candidate in feedback:
        matches = [data for data in experiments if candidate in proposed_candidates(data)]
        if len(matches) != 1:
            raise PersistenceError('REFERENCE_MISMATCH', 'feedback candidate is not a selected ICAI hypothesis')
        data = matches[0]
        train = read_split(store, project_id, data['dataset_id'], manifest_digest=data['manifest_digest'],
                           split='train', use='generation', actor_id=data['actor_id'])
        allowed = {annotation.annotation_id for _, annotation in train if annotation.binary_eligible}
        if not set(candidate.origin.feedback_ids) <= allowed:
            raise PersistenceError('REFERENCE_MISMATCH', 'feedback is not authorized binary train data')


def materialize(store, *, project_id, experiment_id, expected_digest):
    from ..persistence.ports import EntityBatch
    data = get_experiment(store, project_id, experiment_id)
    candidates = proposed_candidates(data)
    if not candidates:
        raise ValueError('no hypotheses were selected')
    return store.commit(project_id, EntityBatch(candidates=candidates), expected_digest=expected_digest)
