"""Protocolo pareado versionado; no abre ni lee contenido del test."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_hash, require_id, require_text
from ..persistence.errors import PersistenceError
from ..inference.models import InferenceConfig
from ..inference.experiment import _preflight
from .repository import _load, _save
from .review import require_approved


@dataclass(frozen=True, slots=True)
class PairedProtocol:
    canonical: bytes

    def __post_init__(self):
        data = parse_json_object(self.canonical)
        fields = {'record_type','schema_version','project_id','paired_protocol_id','actor_id','policy_digest',
                  'left_config','right_config','alignment_refs','hypothesis','primary_metric','regression_threshold',
                  'tie_rule','missing_rule','design','comparison_kind'}
        if (set(data) != fields or data['record_type'] != 'paired_protocol' or data['schema_version'] != '1.0'
                or canonical_json_bytes(data) != self.canonical or data['design'] not in ('controlled','end_to_end')
                or data['comparison_kind'] not in ('releases','ablation','graph_selection')):
            raise ValueError('invalid paired protocol')
        for name in ('project_id','paired_protocol_id','actor_id'):
            require_id(data[name], name)
        require_hash(data['policy_digest'], 'policy_digest')
        for name in ('hypothesis','primary_metric','tie_rule','missing_rule'):
            require_text(data[name], name, max_length=3000)
        if data['primary_metric'] != 'adherence' or data['tie_rule'] != 'exclude' or data['missing_rule'] != 'exclude':
            raise ValueError('unsupported primary metric, tie rule or missing rule')
        if type(data['regression_threshold']) not in (int, float) or not 0 <= data['regression_threshold'] <= 1:
            raise ValueError('invalid regression threshold')
        configs = [InferenceConfig.from_dict(data[side + '_config']) for side in ('left','right')]
        if _comparison_kind(configs[0], configs[1]) != data['comparison_kind']:
            raise ValueError('comparison kind differs from configs')
        refs = data['alignment_refs']
        if type(refs) is not list or (data['comparison_kind'] == 'releases' and not refs) or (data['comparison_kind'] in ('ablation','graph_selection') and refs) or any(type(ref) is not list or len(ref) != 2 for ref in refs):
            raise ValueError('alignment refs required')
        if len({ref[0] for ref in refs}) != len(refs):
            raise ValueError('duplicate alignment reference')
        for identifier, digest in refs:
            require_id(identifier, 'alignment_id')
            require_hash(digest, 'alignment_digest')

    @classmethod
    def from_dict(cls, data):
        return cls(canonical_json_bytes(data))

    def to_dict(self):
        return parse_json_object(self.canonical)

    @property
    def digest_sha256(self):
        return sha256_bytes(self.canonical)


def _comparison_kind(left, right):
    same_release = left.release_digest == right.release_digest and left.release_id == right.release_id
    same_dataset = left.dataset_id == right.dataset_id and left.dataset_digest == right.dataset_digest
    if same_release and same_dataset:
        left_ablation = left.versions.get('ablation_spec_id') is not None
        right_ablation = right.versions.get('ablation_spec_id') is not None
        left_graph = left.versions.get('graph_selection_id') is not None
        right_graph = right.versions.get('graph_selection_id') is not None
        if left_ablation != right_ablation and not (left_graph or right_graph):
            return 'ablation'
        if left_graph != right_graph and not (left_ablation or right_ablation):
            return 'graph_selection'
        raise PersistenceError('REFERENCE_MISMATCH', 'comparison requires exactly one approved variant')
    if same_release or same_dataset:
        raise PersistenceError('REFERENCE_MISMATCH', 'release comparison requires distinct release-bound datasets')
    return 'releases'


def _comparable(left, right, design):
    if (left.project_id != right.project_id or left.actor_id != right.actor_id or
            left.split != 'test' or right.split != 'test' or left.protocol_id == right.protocol_id):
        raise PersistenceError('REFERENCE_MISMATCH', 'two distinct frozen test configurations required')
    kind = _comparison_kind(left, right)
    if (left.target_model != right.target_model or left.judge_provider_id != right.judge_provider_id or
            left.judge_model_id != right.judge_model_id or left.judge_model_revision != right.judge_model_revision or
            left.seeds != right.seeds or left.settings != right.settings or left.arms != right.arms or
            left.context_budget != right.context_budget or left.run_budget != right.run_budget or
            left.metrics != right.metrics or left.judge_id != right.judge_id or
            left.protocol_budget != right.protocol_budget or
            left.allow_remote_processing != right.allow_remote_processing):
        raise PersistenceError('REFERENCE_MISMATCH', 'models, settings, seeds, arms, metrics and budgets must match')
    omit = ({'ablation_spec_id','ablation_spec_digest'} if kind == 'ablation' else {'graph_selection_id','graph_selection_digest'} if kind == 'graph_selection' else set())
    left_versions = {key:value for key,value in left.versions.items() if key not in omit}
    right_versions = {key:value for key,value in right.versions.items() if key not in omit}
    if design == 'controlled' and (left.arm_sources != right.arm_sources or left.policy != right.policy or left_versions != right_versions):
        raise PersistenceError('REFERENCE_MISMATCH', 'controlled design requires matching sources, policy and versions')
    return kind


def _verify_alignments(store, connection, protocol, left_dataset, right_dataset):
    if protocol['comparison_kind'] in ('ablation','graph_selection'):
        if protocol['alignment_refs'] or canonical_sha256(left_dataset) != canonical_sha256(right_dataset):
            raise PersistenceError('REFERENCE_MISMATCH', 'ablation requires the exact same dataset and no mapping')
        return
    left = {entry['revision_id']: entry for entry in left_dataset['entries']}
    right = {entry['revision_id']: entry for entry in right_dataset['entries']}
    seen_left, seen_right = set(), set()
    for identifier, digest in protocol['alignment_refs']:
        alignment = _load(connection, protocol['project_id'], identifier, 'pre_split_alignment')
        if alignment.digest_sha256 != digest:
            raise PersistenceError('REFERENCE_MISMATCH', 'alignment digest differs')
        require_approved(store, connection, protocol['project_id'], identifier, digest, 'pre_split_alignment')
        a, b = left.get(alignment.left_case_id), right.get(alignment.right_case_id)
        if a is None or b is None or alignment.left_case_id in seen_left or alignment.right_case_id in seen_right:
            raise PersistenceError('REFERENCE_MISMATCH', 'alignment is not a unique cohort pair')
        if (a['case_digest'] != alignment.left_case_digest or a['rubric_digest'] != alignment.left_rubric_digest or
                b['case_digest'] != alignment.right_case_digest or b['rubric_digest'] != alignment.right_rubric_digest):
            raise PersistenceError('REFERENCE_MISMATCH', 'alignment differs from frozen dataset entries')
        if a['split'] != b['split']:
            raise PersistenceError('SPLIT_ACCESS_DENIED', 'aligned cases must have the same split')
        if protocol['design'] == 'controlled':
            cases = tuple(_load(connection, protocol['project_id'], identifier, 'test_case_revision')
                          for identifier in (alignment.left_case_id, alignment.right_case_id))
            rubrics = tuple(_load(connection, protocol['project_id'], case.rubric_id, 'case_rubric') for case in cases)
            if (tuple(case.digest_sha256 for case in cases) != (alignment.left_case_digest, alignment.right_case_digest) or
                    tuple(rubric.digest_sha256 for rubric in rubrics) != (alignment.left_rubric_digest, alignment.right_rubric_digest)):
                raise PersistenceError('REFERENCE_MISMATCH', 'controlled case or rubric changed')
            case_fields = ('family_id','kind','language','scope','turns','tools_simulated','principle_refs',
                           'conditions','exceptions','expected','failures','expected_applicability','source_refs',
                           'conflict_case_id','conflict_case_digest','conflict_digest','conflict_resolution_ids')
            rubric_fields = ('principle_refs','applicability','criteria','unjustified_refusal')
            if (any(getattr(cases[0], field) != getattr(cases[1], field) for field in case_fields) or
                    any(getattr(rubrics[0], field) != getattr(rubrics[1], field) for field in rubric_fields)):
                raise PersistenceError('REFERENCE_MISMATCH', 'controlled cases and rubrics must match')
        seen_left.add(alignment.left_case_id)
        seen_right.add(alignment.right_case_id)
    if seen_left != set(left) or seen_right != set(right):
        raise PersistenceError('REFERENCE_MISMATCH', 'alignment must cover both complete cohorts')


def freeze_paired_protocol(store, *, project_id, paired_protocol_id, left_config, right_config,
                           alignment_refs, hypothesis, primary_metric, regression_threshold,
                           tie_rule, missing_rule, design, target_model, judge_provider, token_counter,
                           expected_revision, expected_digest=None):
    require_id(paired_protocol_id, 'paired_protocol_id')
    comparison_kind = _comparable(left_config, right_config, design)
    if project_id != left_config.project_id:
        raise PersistenceError('PROJECT_MISMATCH', 'configs belong to another project')
    left_release, _, left_dataset, policy = _preflight(store, project_id, left_config, target_model=target_model,
                                             judge_provider=judge_provider, token_counter=token_counter)
    right_release, _, right_dataset, _ = _preflight(store, project_id, right_config, target_model=target_model,
                                         judge_provider=judge_provider, token_counter=token_counter)
    if comparison_kind == 'ablation':
        from .ablation import approved_ablation_snapshot
        approved_ablation_snapshot(store, project_id, left_config, left_release, allow_paired_test=True)
        approved_ablation_snapshot(store, project_id, right_config, right_release, allow_paired_test=True)
    if comparison_kind == 'graph_selection':
        from ..graph.frozen_selection import approved_graph_snapshot
        approved_graph_snapshot(store, project_id, left_config, left_release, allow_paired_test=True)
        approved_graph_snapshot(store, project_id, right_config, right_release, allow_paired_test=True)
    if design == 'controlled':
        left_origins = {r['principle_id']: r['origin'] for r in left_release.snapshot['revisions']}
        right_origins = {r['principle_id']: r['origin'] for r in right_release.snapshot['revisions']}
        if (left_release.snapshot['sources'] != right_release.snapshot['sources'] or left_origins != right_origins
                or left_release.snapshot['revisions'] != right_release.snapshot['revisions']):
            raise PersistenceError('REFERENCE_MISMATCH', 'controlled design requires exact sources and revisions')
    data = {'record_type':'paired_protocol','schema_version':'1.0','project_id':project_id,
            'paired_protocol_id':paired_protocol_id,'actor_id':left_config.actor_id,'policy_digest':policy.digest_sha256,
            'left_config':left_config.to_dict(),'right_config':right_config.to_dict(),
            'alignment_refs':[list(ref) for ref in alignment_refs], 'hypothesis':hypothesis,
            'primary_metric':primary_metric,'regression_threshold':regression_threshold,
            'tie_rule':tie_rule,'missing_rule':missing_rule,'design':design,'comparison_kind':comparison_kind}
    frozen = PairedProtocol.from_dict(data)
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        current_policy = store._gov_policy(connection, project_id)
        if current_policy.digest_sha256 != policy.digest_sha256 or not current_policy.permits(left_config.actor_id, 'freeze_eval_protocol', 'eval_protocol'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor or policy cannot freeze comparison')
        for config, expected in ((left_config,left_dataset),(right_config,right_dataset)):
            actual = _load(connection, project_id, config.dataset_id, 'eval_dataset')
            if canonical_sha256(actual) != canonical_sha256(expected):
                raise PersistenceError('STALE_REVISION', 'dataset changed')
        paired_rows = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='paired_protocol'", (project_id,)).fetchall()
        for paired_row in paired_rows:
            previous = _load(connection, project_id, paired_row['artifact_id'], 'paired_protocol')
            reserved = {previous['left_config']['protocol_id'], previous['right_config']['protocol_id']}
            if reserved.intersection((left_config.protocol_id, right_config.protocol_id)):
                raise PersistenceError('SPLIT_ACCESS_DENIED', 'child protocol already reserved by another comparison')
        from ..inference.experiment import _case_set_digest, _run_id_for
        for config, dataset in ((left_config, left_dataset), (right_config, right_dataset)):
            run_id = _run_id_for(config, 'test', _case_set_digest(dataset, 'test'))
            if connection.execute('SELECT 1 FROM runs WHERE project_id=? AND run_id=?', (project_id, run_id)).fetchone():
                raise PersistenceError('INVALID_TRANSITION', 'child run already exists before paired freeze')
        _verify_alignments(store, connection, data, left_dataset, right_dataset)
        from .protocol import _check_prior_test_exposures
        _check_prior_test_exposures(store, connection, project_id, left_config.actor_id, (left_dataset, right_dataset))
        try:
            _save(connection, project_id, paired_protocol_id, 'paired_protocol', data)
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'paired protocol already exists') from exc
        store._gov_bump(connection, row)
    return frozen


def open_paired_test_once(store, *, project_id, paired_protocol_id, paired_protocol_digest,
                          actor_id, target_model, judge_provider, token_counter,
                          expected_revision, expected_digest=None):
    """Bind both frozen child runs in one transaction before any test read.

    Returns only child run IDs. Existing CAI-19 runners subsequently read their
    already-bound cohorts; this function never returns case text.
    """
    from ..inference.experiment import _case_set_digest, _run_id_for
    from ..inference.models import InferenceTestBinding
    from .protocol import _check_prior_test_exposures

    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        initial = _load(connection, project_id, paired_protocol_id, 'paired_protocol')
    if canonical_sha256(initial) != paired_protocol_digest or initial['actor_id'] != actor_id:
        raise PersistenceError('REFERENCE_MISMATCH', 'paired protocol digest or actor differs')
    configs = tuple(InferenceConfig.from_dict(initial[side + '_config']) for side in ('left', 'right'))
    datasets = []
    releases = []
    for config in configs:
        release, _, dataset, _ = _preflight(store, project_id, config, target_model=target_model,
                                       judge_provider=judge_provider, token_counter=token_counter)
        datasets.append(dataset)
        releases.append(release)
    if initial['comparison_kind'] == 'ablation':
        from .ablation import approved_ablation_snapshot
        for config, release in zip(configs, releases):
            approved_ablation_snapshot(store, project_id, config, release, allow_paired_test=True)
    if initial['comparison_kind'] == 'graph_selection':
        from ..graph.frozen_selection import approved_graph_snapshot
        for config, release in zip(configs, releases):
            approved_graph_snapshot(store, project_id, config, release, allow_paired_test=True)
    if _comparable(configs[0], configs[1], initial['design']) != initial['comparison_kind']:
        raise PersistenceError('REFERENCE_MISMATCH', 'comparison kind differs')
    bindings = []
    for config, dataset in zip(configs, datasets):
        case_digest = _case_set_digest(dataset, 'test')
        bindings.append(InferenceTestBinding(
            project_id=project_id, protocol_id=config.protocol_id, protocol_digest=config.protocol_digest,
            dataset_id=config.dataset_id, dataset_digest=config.dataset_digest, release_id=config.release_id,
            release_digest=config.release_digest, eval_run_id=_run_id_for(config, 'test', case_digest),
            config_digest=config.digest_sha256, case_set_digest=case_digest, actor_id=actor_id))
    if bindings[0].eval_run_id == bindings[1].eval_run_id:
        raise PersistenceError('REFERENCE_MISMATCH', 'paired child runs must be distinct')
    opening_id = 'paired-open-' + paired_protocol_digest[:32]
    manifest = {'record_type':'paired_test_opening','schema_version':'1.0','project_id':project_id,
                'opening_id':opening_id,'paired_protocol_id':paired_protocol_id,
                'paired_protocol_digest':paired_protocol_digest,'actor_id':actor_id,
                'split':'test','purpose':'evaluation','training_allowed':False,
                'child_run_ids':[binding.eval_run_id for binding in bindings],
                'child_config_digests':[binding.config_digest for binding in bindings],
                'dataset_digests':[binding.dataset_digest for binding in bindings]}
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        current = _load(connection, project_id, paired_protocol_id, 'paired_protocol')
        if canonical_sha256(current) != paired_protocol_digest:
            raise PersistenceError('STALE_REVISION', 'paired protocol changed')
        policy = store._gov_policy(connection, project_id)
        if (policy.digest_sha256 != current['policy_digest'] or
                not policy.permits(actor_id, 'open_eval_test', 'eval_protocol') or
                not policy.permits(actor_id, 'read_evaluation', 'eval_dataset')):
            raise PersistenceError('GOVERNANCE_DENIED', 'paired test opening is not authorized')
        for config, dataset, binding in zip(configs, datasets, bindings):
            child = _load(connection, project_id, config.protocol_id, 'experiment_protocol')
            actual = _load(connection, project_id, config.dataset_id, 'eval_dataset')
            if canonical_sha256(child) != config.protocol_digest or canonical_sha256(actual) != config.dataset_digest:
                raise PersistenceError('STALE_REVISION', 'child protocol or dataset differs')
            deviations = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='evaluation_deviation'", (project_id,)).fetchall()
            if any(_load(connection, project_id, item['artifact_id'], 'evaluation_deviation')['protocol_id'] == config.protocol_id for item in deviations):
                raise PersistenceError('INVALID_TRANSITION', 'deviated protocol cannot open confirmatory test')
            if connection.execute('SELECT 1 FROM runs WHERE project_id=? AND run_id=?', (project_id, binding.eval_run_id)).fetchone():
                raise PersistenceError('INVALID_TRANSITION', 'child run already exists')
        deviations = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='paired_deviation'", (project_id,)).fetchall()
        if any(_load(connection, project_id, item['artifact_id'], 'paired_deviation')['paired_protocol_id'] == paired_protocol_id for item in deviations):
            raise PersistenceError('INVALID_TRANSITION', 'deviated paired protocol cannot open confirmatory test')
        _verify_alignments(store, connection, current, *datasets)
        _check_prior_test_exposures(store, connection, project_id, actor_id, datasets)
        try:
            _save(connection, project_id, opening_id, 'paired_test_opening', manifest)
            for config, binding in zip(configs, bindings):
                child_opening = {'record_type':'evaluation_test_opening','schema_version':'1.0',
                                 'project_id':project_id,'protocol_id':config.protocol_id,
                                 'protocol_digest':config.protocol_digest,'dataset_id':config.dataset_id,
                                 'dataset_digest':config.dataset_digest,'actor_id':actor_id,'use':'confirmatory'}
                raw = canonical_json_bytes(child_opening)
                connection.execute('INSERT INTO evaluation_test_openings(project_id,protocol_id,canonical_json,digest_sha256) VALUES(?,?,?,?)',
                                   (project_id, config.protocol_id, raw, sha256_bytes(raw)))
                prepared = store._prepare_inference_record('inference_test_bindings', project_id, binding)
                store._insert_inference_record(connection, prepared)
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'paired exposure or child binding already exists') from exc
        store._gov_bump(connection, row)
    return manifest


def record_paired_deviation(store, *, project_id, paired_protocol_id, actor_id, deviation_id, reason, expected_revision):
    """Append an explicit exploratory deviation without modifying the frozen protocol."""
    require_id(deviation_id, 'deviation_id')
    require_text(reason, 'reason', max_length=3000)
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, None)
        protocol = _load(connection, project_id, paired_protocol_id, 'paired_protocol')
        if protocol['actor_id'] != actor_id or not store._gov_policy(connection, project_id).permits(actor_id, 'freeze_eval_protocol', 'eval_protocol'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot record paired deviation')
        data = {'record_type':'paired_deviation','schema_version':'1.0','project_id':project_id,
                'deviation_id':deviation_id,'paired_protocol_id':paired_protocol_id,
                'paired_protocol_digest':canonical_sha256(protocol),'actor_id':actor_id,
                'reason':reason,'classification':'exploratory'}
        try:
            _save(connection, project_id, deviation_id, 'paired_deviation', data)
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'paired deviation already exists') from exc
        store._gov_bump(connection, row)
    return data
