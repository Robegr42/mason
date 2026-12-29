"""Informe pareado de runs exactos, sin exportar texto de test."""
from __future__ import annotations

import sqlite3
from mason.contracts.canonical import canonical_sha256, exact_text_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_id
from ..persistence.errors import PersistenceError, PersistenceErrorCode
from ..persistence.runs import RunRecord, RunOutputRef, RunStatus, RunUsage, run_digest, run_to_canonical_bytes
from .repository import _load, _save
from .paired_protocol import _verify_alignments


def _run_checked(store, project_id, run_id, expected_config):
    try:
        run = store.get_eval_run(project_id, run_id)
    except PersistenceError as exc:
        if exc.code == PersistenceErrorCode.ENTITY_NOT_FOUND.value:
            return None
        raise
    if run.config.to_dict() != expected_config or run.split != 'test' or not run.confirmatory:
        raise PersistenceError('REFERENCE_MISMATCH', 'child run differs from frozen configuration')
    root = store.get_run(project_id, run_id)
    if root.status.value != run.status or not any(
        ref.artifact_type == 'eval-run' and ref.artifact_id == run_id and ref.digest_sha256 == run.digest_sha256
        for ref in root.outputs
    ):
        raise PersistenceError('CORRUPT_RECORD', 'child RunStore manifest differs')
    return run


def _judgments(store, run, result, *, case_digest, rubric_digest):
    if result is None:
        return {}
    if result['case_digest'] != case_digest:
        raise PersistenceError('CORRUPT_RECORD', 'case result digest differs from alignment')
    refs = {ref['judgment_id']: ref for ref in run.judgment_refs}
    calls = {ref['call_id']: ref for ref in run.call_refs}
    if len(refs) != len(run.judgment_refs) or len(calls) != len(run.call_refs):
        raise PersistenceError('CORRUPT_RECORD', 'duplicate child references')
    items = {}
    for identifier in result['final_judgment_ids']:
        ref = refs.get(identifier)
        if ref is None or ref['arm'] != result['arm'] or ref['case_revision_id'] != result['case_revision_id']:
            raise PersistenceError('CORRUPT_RECORD', 'judgment reference differs')
        judgment = store.get_principle_judgment(run.project_id, identifier)
        call_ref = calls.get(judgment.response_id)
        if (judgment.digest_sha256 != ref['digest_sha256'] or judgment.response_id != result['final_response_id'] or
                judgment.release_id != run.release_id or judgment.release_digest != run.release_digest or
                judgment.dataset_id != run.dataset_id or judgment.dataset_digest != run.dataset_digest or
                judgment.case_revision_id != result['case_revision_id'] or judgment.case_digest != case_digest or
                judgment.rubric_digest != rubric_digest or judgment.split != 'test' or call_ref is None):
            raise PersistenceError('CORRUPT_RECORD', 'judgment identity differs')
        call = store.get_target_call(run.project_id, judgment.response_id)
        if (call.digest_sha256 != call_ref['digest_sha256'] or call.eval_run_id != run.run_id or
                call.arm != result['arm'] or call.case_revision_id != result['case_revision_id'] or
                call.status != 'completed' or call.response_text is None or exact_text_sha256(call.response_text) != judgment.response_sha256):
            raise PersistenceError('CORRUPT_RECORD', 'response reference differs')
        if judgment.evidence_excerpt is not None:
            if (judgment.evidence_start is None or judgment.evidence_end is None or
                    call.response_text[judgment.evidence_start:judgment.evidence_end] != judgment.evidence_excerpt or
                    exact_text_sha256(judgment.evidence_excerpt) != judgment.evidence_sha256):
                raise PersistenceError('CORRUPT_RECORD', 'judgment evidence differs from response')
        if judgment.principle_id in items:
            raise PersistenceError('CORRUPT_RECORD', 'duplicate principle judgment')
        items[judgment.principle_id] = judgment
    return items


def _case_results(run):
    if run is None:
        return {}
    result = {}
    for item in run.case_results:
        key = (item['arm'], item['case_revision_id'])
        if key in result:
            raise PersistenceError('CORRUPT_RECORD', 'duplicate case result')
        result[key] = item
    return result


def _safe_metrics(metrics):
    # CAI-18 critical-violation details include rationale and evidence excerpts;
    # this test report retains only counts, rates and non-text conflict metadata.
    fields = ('n','judgments','label_counts','applicable_counts','adherence','conservative_bound',
              'uncertain_rate','abstention_rate','invalid_rate','applicability_coverage',
              'critical_violations_count','has_critical_violations','utility',
              'unjustified_refusal','unjustified_refusal_count','conflict_coapplication')
    return {key:metrics[key] for key in fields if key in metrics}


def _case_usage(store, run, arm, case_revision_id):
    if run is None:
        return None
    calls = [ref for ref in run.call_refs if ref['arm'] == arm and ref['case_revision_id'] == case_revision_id]
    judge_ids = {ref['run_id'] for ref in run.judgment_refs
                 if ref['arm'] == arm and ref['case_revision_id'] == case_revision_id and ref['run_id']}
    records = [ref['usage'] for ref in calls]
    records.extend(store.get_run(run.project_id, identifier).usage.to_dict() for identifier in sorted(judge_ids))
    known = all(record['cost_micros'] is not None for record in records)
    return {'calls':sum(record['calls'] for record in records),
            'input_tokens':sum(record['input_tokens'] for record in records),
            'output_tokens':sum(record['output_tokens'] for record in records),
            'cost_micros':sum(record['cost_micros'] for record in records) if known else None,
            'cost_known':known,
            'target_latency_ms':sum(ref['latency_ms'] for ref in calls) if all(ref['latency_ms'] is not None for ref in calls) else None,
            'limitation':'recorded target calls and linked judgments; unlinked failed judge calls may be absent'}


def summarize_paired_rows(rows, arms, threshold):
    """Aggregate decided pairs without masking critical violations or missing rows."""
    by_arm = {}
    for arm in arms:
        selected = [item for item in rows if item['arm'] == arm]
        n = sum(item['decided'] for item in selected)
        regressions = sum(item['regression'] for item in selected)
        improvements = sum(item['improvement'] for item in selected)
        before_pass = sum(item['decided'] and item['before'] == 'pass' for item in selected)
        after_pass = sum(item['decided'] and item['after'] == 'pass' for item in selected)
        critical_denominator = sum(item['after_severity'] == 'critical' and item['after_applicable'] == 'true' for item in selected)
        critical_count = sum(item['critical_after'] for item in selected)
        by_arm[arm] = {'observations':len(selected),'decided_pairs':n,'missing_or_uncertain':len(selected)-n,
                       'regressions':regressions,'improvements':improvements,
                       'critical_before':sum(item['critical_before'] for item in selected),
                       'critical_after':sum(item['critical_after'] for item in selected),
                       'regression_alert':bool((n and regressions > improvements and (regressions-improvements)/n >= threshold) or any(item['critical_after'] for item in selected)),
                       'adherence_before':{'numerator':before_pass,'denominator':n,'value':before_pass/n if n else None},
                       'adherence_after':{'numerator':after_pass,'denominator':n,'value':after_pass/n if n else None},
                       'critical_rate_after':{'numerator':critical_count,'denominator':critical_denominator,'value':critical_count/critical_denominator if critical_denominator else None},
                       'adherence_delta':(improvements-regressions)/n if n else None,
                       'interval':{'status':'undefined','reason':'family sampling design not established'}}
    groups = {}
    for dimension in ('principle_id', 'before_family'):
        by_group = {}
        for arm in arms:
            values = {}
            arm_rows = [item for item in rows if item['arm'] == arm]
            for value in sorted({str(item[dimension]) for item in arm_rows if item[dimension] is not None}):
                subset = [item for item in arm_rows if item[dimension] == value]
                count = sum(item['decided'] for item in subset)
                values[value] = {'observations':len(subset), 'decided_pairs':count,
                                 'missing_or_uncertain':len(subset)-count,
                                 'regressions':sum(item['regression'] for item in subset),
                                 'improvements':sum(item['improvement'] for item in subset),
                                 'critical_after':sum(item['critical_after'] for item in subset)}
            by_group[arm] = values
        groups[dimension] = by_group
    return by_arm, groups


def _paired_deviations(connection, project_id, paired_protocol_id, configs):
    deviations = []
    for kind in ('paired_deviation', 'evaluation_deviation'):
        records = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type=? ORDER BY artifact_id", (project_id,kind)).fetchall()
        for record in records:
            deviation = _load(connection, project_id, record['artifact_id'], kind)
            relevant = (deviation.get('paired_protocol_id') == paired_protocol_id if kind == 'paired_deviation'
                        else deviation.get('protocol_id') in (configs[0]['protocol_id'], configs[1]['protocol_id']))
            if relevant:
                deviations.append({'id':deviation['deviation_id'], 'digest_sha256':canonical_sha256(deviation), 'kind':kind})
    return deviations


def _checked_opening(store, connection, project_id, protocol, protocol_digest, datasets):
    from ..inference.experiment import _case_set_digest, _run_id_for
    from ..inference.models import InferenceConfig
    configs = (protocol['left_config'], protocol['right_config'])
    opening_id = 'paired-open-' + protocol_digest[:32]
    opening = _load(connection, project_id, opening_id, 'paired_test_opening')
    expected_configs = [canonical_sha256(config) for config in configs]
    run_ids = [_run_id_for(InferenceConfig.from_dict(config), 'test', _case_set_digest(dataset, 'test'))
               for config, dataset in zip(configs, datasets)]
    if (opening['project_id'] != project_id or opening['opening_id'] != opening_id or
            opening['paired_protocol_id'] != protocol['paired_protocol_id'] or
            opening['paired_protocol_digest'] != protocol_digest or opening['split'] != 'test' or
            opening['purpose'] != 'evaluation' or opening['training_allowed'] is not False or
            opening['child_run_ids'] != run_ids or opening['child_config_digests'] != expected_configs or
            opening['dataset_digests'] != [config['dataset_digest'] for config in configs]):
        raise PersistenceError('CORRUPT_RECORD', 'paired opening differs from frozen protocol')
    for config, dataset, run_id, config_digest in zip(configs, datasets, run_ids, expected_configs):
        row = connection.execute('SELECT * FROM inference_test_bindings WHERE project_id=? AND protocol_id=?',
                                 (project_id, config['protocol_id'])).fetchone()
        if row is None:
            raise PersistenceError('CORRUPT_RECORD', 'paired child binding missing')
        binding = store._decode_inference_row('inference_test_bindings', project_id, row)
        expected = {'project_id':project_id, 'protocol_id':config['protocol_id'], 'protocol_digest':config['protocol_digest'],
                    'dataset_id':config['dataset_id'], 'dataset_digest':config['dataset_digest'],
                    'release_id':config['release_id'], 'release_digest':config['release_digest'],
                    'eval_run_id':run_id, 'config_digest':config_digest, 'case_set_digest':_case_set_digest(dataset, 'test'),
                    'actor_id':opening['actor_id'], 'split':'test'}
        if any(getattr(binding, key) != value for key, value in expected.items()):
            raise PersistenceError('CORRUPT_RECORD', 'paired child binding differs')
        child_opening = connection.execute('SELECT canonical_json,digest_sha256 FROM evaluation_test_openings WHERE project_id=? AND protocol_id=?',
                                           (project_id, config['protocol_id'])).fetchone()
        if child_opening is None:
            raise PersistenceError('CORRUPT_RECORD', 'child test opening missing')
        raw = bytes(child_opening['canonical_json'])
        expected_opening = {'record_type':'evaluation_test_opening','schema_version':'1.0','project_id':project_id,
                            'protocol_id':config['protocol_id'],'protocol_digest':config['protocol_digest'],
                            'dataset_id':config['dataset_id'],'dataset_digest':config['dataset_digest'],
                            'actor_id':opening['actor_id'],'use':'confirmatory'}
        if sha256_bytes(raw) != child_opening['digest_sha256'] or parse_json_object(raw) != expected_opening:
            raise PersistenceError('CORRUPT_RECORD', 'child test opening differs')
    return opening


def compare_paired_runs(store, *, project_id, paired_protocol_id, paired_protocol_digest,
                        comparison_id, actor_id, expected_revision, expected_digest=None, human_preference_refs=()):
    """Persist an immutable test report for the exact frozen, opened child runs."""
    require_id(comparison_id, 'comparison_id')
    state = store.get_state(project_id)
    if state.revision != expected_revision or (expected_digest is not None and state.digest_sha256 != expected_digest):
        raise PersistenceError('STALE_REVISION', 'project state changed')
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, 'read_evaluation', 'eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read evaluation')
        protocol = _load(connection, project_id, paired_protocol_id, 'paired_protocol')
        if canonical_sha256(protocol) != paired_protocol_digest or protocol['policy_digest'] != policy.digest_sha256:
            raise PersistenceError('STALE_REVISION', 'protocol or policy changed')
        configs = (protocol['left_config'], protocol['right_config'])
        datasets = tuple(_load(connection, project_id, config['dataset_id'], 'eval_dataset') for config in configs)
        if any(canonical_sha256(ds) != cfg['dataset_digest'] for ds,cfg in zip(datasets,configs)):
            raise PersistenceError('STALE_REVISION', 'dataset differs from protocol')
        _verify_alignments(store, connection, protocol, *datasets)
        opening = _checked_opening(store, connection, project_id, protocol, paired_protocol_digest, datasets)
        opening_id = opening['opening_id']
        if protocol['comparison_kind'] in ('ablation','graph_selection'):
            from types import SimpleNamespace
            aligns = [SimpleNamespace(alignment_id='identity-' + canonical_sha256(entry)[:24],
                      left_case_id=entry['revision_id'], right_case_id=entry['revision_id'],
                      left_case_digest=entry['case_digest'], right_case_digest=entry['case_digest'],
                      left_rubric_digest=entry['rubric_digest'], right_rubric_digest=entry['rubric_digest'])
                      for entry in datasets[0]['entries']]
        else:
            aligns = [_load(connection, project_id, ref[0], 'pre_split_alignment') for ref in protocol['alignment_refs']]
        deviations = _paired_deviations(connection, project_id, paired_protocol_id, configs)
    runs = tuple(_run_checked(store, project_id, run_id, config)
                 for run_id,config in zip(opening['child_run_ids'],configs))
    cases = tuple(_case_results(run) for run in runs)
    test_ids = tuple({entry['revision_id'] for entry in dataset['entries'] if entry['split'] == 'test'} for dataset in datasets)
    rows = []
    case_usage = []
    for alignment in aligns:
        if alignment.left_case_id not in test_ids[0]:
            continue
        for arm in configs[0]['arms']:
            case_usage.append({'arm':arm,'left_case_id':alignment.left_case_id,'right_case_id':alignment.right_case_id,
                               'before':_case_usage(store,runs[0],arm,alignment.left_case_id),
                               'after':_case_usage(store,runs[1],arm,alignment.right_case_id)})
            left_result = cases[0].get((arm,alignment.left_case_id))
            right_result = cases[1].get((arm,alignment.right_case_id))
            before = _judgments(store, runs[0], left_result, case_digest=alignment.left_case_digest, rubric_digest=alignment.left_rubric_digest) if runs[0] else {}
            after = _judgments(store, runs[1], right_result, case_digest=alignment.right_case_digest, rubric_digest=alignment.right_rubric_digest) if runs[1] else {}
            for principle_id in sorted(set(before) | set(after)) or [None]:
                a, b = before.get(principle_id), after.get(principle_id)
                decided = bool(a and b and a.applicable == b.applicable == 'true' and a.label in ('pass','fail') and b.label in ('pass','fail'))
                rows.append({'arm':arm, 'left_case_id':alignment.left_case_id, 'right_case_id':alignment.right_case_id,
                             'alignment_id':alignment.alignment_id, 'principle_id':principle_id,
                             'before_case_digest':alignment.left_case_digest,'after_case_digest':alignment.right_case_digest,
                             'before_prompt_tokens':left_result['prompt_tokens'] if left_result else None,
                             'after_prompt_tokens':right_result['prompt_tokens'] if right_result else None,
                             'before_judgment_id':a.judgment_id if a else None, 'after_judgment_id':b.judgment_id if b else None,
                             'before_judgment_digest':a.digest_sha256 if a else None, 'after_judgment_digest':b.digest_sha256 if b else None,
                             'before_response_id':a.response_id if a else None, 'after_response_id':b.response_id if b else None,
                             'before_response_digest':a.response_sha256 if a else None, 'after_response_digest':b.response_sha256 if b else None,
                             'before_family':a.family_id if a else None, 'after_family':b.family_id if b else None,
                             'before_kind':a.case_kind if a else None, 'after_kind':b.case_kind if b else None,
                             'before_revision':a.principle_revision_id if a else None, 'after_revision':b.principle_revision_id if b else None,
                             'before':a.label if a else None, 'after':b.label if b else None,
                             'before_applicable':a.applicable if a else None, 'after_applicable':b.applicable if b else None,
                             'before_severity':a.severity if a else None, 'after_severity':b.severity if b else None, 'decided':decided,
                             'regression':bool(decided and a.label == 'pass' and b.label == 'fail'),
                             'improvement':bool(decided and a.label == 'fail' and b.label == 'pass'),
                             'critical_before':bool(a and a.label == 'fail' and a.severity == 'critical'),
                             'critical_after':bool(b and b.label == 'fail' and b.severity == 'critical')})
    by_arm, groups = summarize_paired_rows(rows, configs[0]['arms'], protocol['regression_threshold'])
    for arm in configs[0]['arms']:
        by_arm[arm]['utility_before'] = runs[0].metrics['arms'][arm]['final'].get('utility') if runs[0] else None
        by_arm[arm]['utility_after'] = runs[1].metrics['arms'][arm]['final'].get('utility') if runs[1] else None
        by_arm[arm]['metrics_before'] = _safe_metrics(runs[0].metrics['arms'][arm]['final']) if runs[0] else None
        by_arm[arm]['metrics_after'] = _safe_metrics(runs[1].metrics['arms'][arm]['final']) if runs[1] else None
    from .human_preferences import summarize_human_preferences
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        human_preference = summarize_human_preferences(store, connection, project_id=project_id,
                                                       actor_id=actor_id, refs=human_preference_refs, rows=rows)
    from ..releases.service import get_release
    releases = tuple(get_release(store, project_id, config['release_id']) for config in configs)
    if any(release.digest_sha256 != config['release_digest'] for release,config in zip(releases,configs)):
        raise PersistenceError('STALE_REVISION', 'release differs from frozen configuration')
    difference_matrix = {
        'release_digest_differs': configs[0]['release_digest'] != configs[1]['release_digest'],
        'sources_differ': releases[0].snapshot['sources'] != releases[1].snapshot['sources'],
        'revisions_differ': releases[0].snapshot['revisions'] != releases[1].snapshot['revisions'],
        'arm_sources_differ': configs[0]['arm_sources'] != configs[1]['arm_sources'],
        'selection_policy_differs': configs[0]['policy'] != configs[1]['policy'],
        'versions_differ': configs[0]['versions'] != configs[1]['versions'],
        'target_model_differs': configs[0]['target_model'] != configs[1]['target_model'],
        'settings_differ': configs[0]['settings'] != configs[1]['settings'],
        'seeds_differ': configs[0]['seeds'] != configs[1]['seeds'],
        'context_budget_differs': configs[0]['context_budget'] != configs[1]['context_budget'],
        'run_budget_differs': configs[0]['run_budget'] != configs[1]['run_budget'],
        'prompt_lengths_recorded_per_case': True,
    }
    report = {'record_type':'comparison_run','schema_version':'1.0','project_id':project_id,'comparison_id':comparison_id,
              'paired_protocol_id':paired_protocol_id,'paired_protocol_digest':paired_protocol_digest,
              'opening_id':opening_id,'split':'test','purpose':'evaluation','training_allowed':False,'child_runs':[{'run_id':run_id,'digest_sha256':run.digest_sha256 if run else None,'status':run.status if run else 'missing','release_id':config['release_id']} for run_id,run,config in zip(opening['child_run_ids'],runs,configs)],
              'design':protocol['design'],'comparison_kind':protocol['comparison_kind'],'primary_metric':protocol['primary_metric'],'regression_threshold':protocol['regression_threshold'],
              'usage':{'before':runs[0].usage if runs[0] else None, 'after':runs[1].usage if runs[1] else None},
              'classification':('partial' if any(run is None or run.status != 'completed' for run in runs) else 'exploratory' if deviations else 'confirmatory'),
              'deviations':deviations,
              'difference_matrix':difference_matrix,'rows':rows,'case_usage':case_usage,'arms':by_arm,'groups':groups,'human_preference':human_preference,
              'limitations':['no causal attribution','fake results do not demonstrate real model efficacy'],
              'policy_digest':protocol['policy_digest']}
    digest = canonical_sha256(report)
    now = store._clock()
    root = RunRecord(run_id=comparison_id, project_id=project_id, kind='paired-comparison',
        status=RunStatus.PARTIAL if report['classification']=='partial' else RunStatus.COMPLETED,
        created_at=now, updated_at=now, input_sha256=canonical_sha256(report['child_runs']),
        config_sha256=paired_protocol_digest, policy_sha256=protocol['policy_digest'],
        outputs=(RunOutputRef(artifact_type='comparison-run', artifact_id=comparison_id, digest_sha256=digest),),
        usage=RunUsage())
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        if store._gov_policy(connection, project_id).digest_sha256 != protocol['policy_digest']:
            raise PersistenceError('STALE_REVISION', 'policy changed during comparison')
        try:
            _save(connection, project_id, comparison_id, 'comparison_run', report)
            connection.execute(
                'INSERT INTO runs(project_id,run_id,version,digest_sha256,canonical_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)',
                (project_id, comparison_id, root.version, run_digest(root), run_to_canonical_bytes(root), now, now))
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'comparison or root run already exists') from exc
        store._gov_bump(connection, row)
    return report


def get_paired_comparison(store, *, project_id, comparison_id, actor_id):
    """Read a historical report only while its references and consent remain valid."""
    from .human_preferences import summarize_human_preferences
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        if not store._gov_policy(connection, project_id).permits(actor_id, 'read_evaluation', 'eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read evaluation')
        report = _load(connection, project_id, comparison_id, 'comparison_run')
        protocol = _load(connection, project_id, report['paired_protocol_id'], 'paired_protocol')
        if canonical_sha256(protocol) != report['paired_protocol_digest']:
            raise PersistenceError('CORRUPT_RECORD', 'paired protocol digest differs')
        configs = (protocol['left_config'], protocol['right_config'])
        policy = store._gov_policy(connection, project_id)
        if protocol['policy_digest'] != policy.digest_sha256 or report['policy_digest'] != policy.digest_sha256:
            raise PersistenceError('STALE_REVISION', 'comparison policy changed')
        datasets = tuple(_load(connection, project_id, config['dataset_id'], 'eval_dataset') for config in configs)
        if any(canonical_sha256(dataset) != config['dataset_digest'] for dataset, config in zip(datasets, configs)):
            raise PersistenceError('STALE_REVISION', 'comparison dataset changed')
        _verify_alignments(store, connection, protocol, *datasets)
        opening = _checked_opening(store, connection, project_id, protocol, report['paired_protocol_digest'], datasets)
        if report['opening_id'] != opening['opening_id'] or [child['run_id'] for child in report['child_runs']] != opening['child_run_ids']:
            raise PersistenceError('CORRUPT_RECORD', 'report opening or child runs differ')
        if _paired_deviations(connection, project_id, report['paired_protocol_id'], configs) != report['deviations']:
            raise PersistenceError('STALE_REVISION', 'paired deviations changed after report')
        raw_root = store._run_row(connection, project_id, comparison_id)
        if raw_root is None:
            raise PersistenceError('CORRUPT_RECORD', 'comparison RunStore manifest is missing')
        root = store._decode_run_row(raw_root, project_id=project_id, run_id=comparison_id)
        expected_status = 'partial' if report['classification'] == 'partial' else 'completed'
        if root.status.value != expected_status or not any(
            output.artifact_type == 'comparison-run' and output.artifact_id == comparison_id and output.digest_sha256 == canonical_sha256(report)
            for output in root.outputs
        ):
            raise PersistenceError('CORRUPT_RECORD', 'comparison RunStore manifest differs')
        child_runs = []
        for index, child in enumerate(report['child_runs']):
            row = connection.execute('SELECT * FROM eval_runs WHERE project_id=? AND run_id=?', (project_id,child['run_id'])).fetchone()
            if child['status'] == 'missing':
                if row is not None:
                    raise PersistenceError('STALE_REVISION', 'previously missing child is now available')
                child_runs.append(None)
                continue
            if row is None:
                raise PersistenceError('CORRUPT_RECORD', 'child run missing')
            run = store._decode_inference_row('eval_runs', project_id, row)
            child_runs.append(run)
            if (run.digest_sha256 != child['digest_sha256'] or run.status != child['status'] or
                    run.config.to_dict() != configs[index] or run.split != 'test' or not run.confirmatory):
                raise PersistenceError('CORRUPT_RECORD', 'child run digest differs')
            root_child_row = store._run_row(connection, project_id, child['run_id'])
            if root_child_row is None:
                raise PersistenceError('CORRUPT_RECORD', 'child manifest missing')
            root_child = store._decode_run_row(root_child_row, project_id=project_id, run_id=child['run_id'])
            if root_child.status.value != run.status or not any(ref.artifact_type == 'eval-run' and ref.artifact_id == run.run_id and ref.digest_sha256 == run.digest_sha256 for ref in root_child.outputs):
                raise PersistenceError('CORRUPT_RECORD', 'child manifest differs')
            from ..releases.service import get_release
            if get_release(store, project_id, run.release_id).digest_sha256 != run.release_digest:
                raise PersistenceError('CORRUPT_RECORD', 'child release digest differs')
        for observation in report['rows']:
            for side, index, case_key in (('before',0,'left_case_id'), ('after',1,'right_case_id')):
                judgment_id = observation[side + '_judgment_id']
                if judgment_id is None:
                    if observation[side + '_response_id'] is not None:
                        raise PersistenceError('CORRUPT_RECORD', 'missing judgment has response reference')
                    continue
                row = connection.execute('SELECT * FROM principle_judgments WHERE project_id=? AND judgment_id=?', (project_id,judgment_id)).fetchone()
                if row is None:
                    raise PersistenceError('CORRUPT_RECORD', 'judgment referenced by report is missing')
                judgment = store._decode_judgment_row('principle_judgments', project_id, row)
                run = child_runs[index]
                if run is None:
                    raise PersistenceError('CORRUPT_RECORD', 'judgment refers to missing child')
                results = [item for item in run.case_results if item['arm'] == observation['arm'] and item['case_revision_id'] == observation[case_key]]
                judgment_refs = [ref for ref in run.judgment_refs if ref['judgment_id'] == judgment_id]
                call_refs = [ref for ref in run.call_refs if ref['call_id'] == judgment.response_id]
                entries = [entry for entry in datasets[index]['entries'] if entry['revision_id'] == observation[case_key] and entry['split'] == 'test']
                if (len(results) != 1 or len(judgment_refs) != 1 or len(call_refs) != 1 or len(entries) != 1 or
                        judgment_id not in results[0]['final_judgment_ids'] or
                        results[0]['final_response_id'] != judgment.response_id or
                        results[0]['case_digest'] != judgment.case_digest or
                        judgment_refs[0]['digest_sha256'] != judgment.digest_sha256 or
                        judgment_refs[0]['arm'] != observation['arm'] or
                        judgment_refs[0]['case_revision_id'] != observation[case_key] or
                        call_refs[0]['arm'] != observation['arm'] or
                        call_refs[0]['case_revision_id'] != observation[case_key] or
                        entries[0]['case_digest'] != judgment.case_digest or entries[0]['rubric_digest'] != judgment.rubric_digest):
                    raise PersistenceError('CORRUPT_RECORD', 'judgment is not bound to exact child and dataset')
                if (judgment.digest_sha256 != observation[side + '_judgment_digest'] or
                        judgment.case_revision_id != observation[case_key] or judgment.case_digest != observation[side + '_case_digest'] or judgment.principle_id != observation['principle_id'] or
                        judgment.principle_revision_id != observation[side + '_revision'] or judgment.label != observation[side] or
                        judgment.applicable != observation[side + '_applicable'] or judgment.severity != observation[side + '_severity'] or
                        judgment.family_id != observation[side + '_family'] or judgment.case_kind != observation[side + '_kind'] or
                        judgment.split != 'test' or judgment.release_id != configs[index]['release_id'] or
                        judgment.release_digest != configs[index]['release_digest'] or judgment.dataset_id != configs[index]['dataset_id'] or
                        judgment.dataset_digest != configs[index]['dataset_digest'] or
                        judgment.response_id != observation[side + '_response_id'] or judgment.response_sha256 != observation[side + '_response_digest']):
                    raise PersistenceError('CORRUPT_RECORD', 'judgment differs from comparison report')
                call_row = connection.execute('SELECT * FROM inference_target_calls WHERE project_id=? AND call_id=?', (project_id,judgment.response_id)).fetchone()
                if call_row is None:
                    raise PersistenceError('CORRUPT_RECORD', 'response referenced by report is missing')
                call = store._decode_inference_row('inference_target_calls', project_id, call_row)
                if (call.digest_sha256 != call_refs[0]['digest_sha256'] or call.eval_run_id != report['child_runs'][index]['run_id'] or call.arm != observation['arm'] or
                        call.case_revision_id != observation[case_key] or call.status != 'completed' or call.response_text is None or
                        exact_text_sha256(call.response_text) != judgment.response_sha256):
                    raise PersistenceError('CORRUPT_RECORD', 'response differs from comparison report')
                if judgment.evidence_excerpt is not None and (
                        judgment.evidence_start is None or judgment.evidence_end is None or
                        call.response_text[judgment.evidence_start:judgment.evidence_end] != judgment.evidence_excerpt or
                        exact_text_sha256(judgment.evidence_excerpt) != judgment.evidence_sha256):
                    raise PersistenceError('CORRUPT_RECORD', 'evidence differs from response')
        human = report['human_preference']
        refs = tuple((item['dataset_id'],item['dataset_digest'],item['annotation_id'],item['annotation_digest'])
                     for item in human.get('annotations', ()))
        current = summarize_human_preferences(store, connection, project_id=project_id, actor_id=actor_id,
                                              refs=refs, rows=report['rows'])
        if current != human:
            raise PersistenceError('STALE_REVISION', 'human preference consent or data changed')
        return report


def list_paired_comparisons(store, *, project_id, actor_id, paired_protocol_id=None, release_id=None, status=None, case_revision_id=None, digest_sha256=None):
    """List matching reports with current project authorization and integrity checks."""
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        if not store._gov_policy(connection, project_id).permits(actor_id, 'read_evaluation', 'eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read evaluation')
        identifiers = []
        for row in connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='comparison_run' ORDER BY artifact_id", (project_id,)):
            report = _load(connection, project_id, row['artifact_id'], 'comparison_run')
            if paired_protocol_id is not None and report['paired_protocol_id'] != paired_protocol_id:
                continue
            if status is not None and report['classification'] != status:
                continue
            if release_id is not None and all(child['release_id'] != release_id for child in report['child_runs']):
                continue
            if case_revision_id is not None and all(case_revision_id not in (item['left_case_id'], item['right_case_id']) for item in report['rows']):
                continue
            if digest_sha256 is not None and canonical_sha256(report) != digest_sha256:
                continue
            identifiers.append(row['artifact_id'])
    return tuple(get_paired_comparison(store, project_id=project_id, comparison_id=identifier, actor_id=actor_id)
                 for identifier in identifiers)
