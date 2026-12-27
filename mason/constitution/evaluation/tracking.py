"""Consultas exploratorias de CAI-19 sobre SQLite/RunStore, sin tracker paralelo."""
from __future__ import annotations

from mason.contracts.canonical import exact_text_sha256

from ..persistence.errors import PersistenceError
from .regression import compare_dev_judgments


def compare_dev_arms(store, *, project_id: str, run_id: str, run_digest: str,
                     before_arm: str, after_arm: str, actor_id: str) -> dict[str, object]:
    """Compare final judgments of two arms from one completed dev run.

    Reads only the exact persisted objects referenced by the EvalRun. No test
    or cross-release semantic alignment is inferred by this exploratory view.
    """
    initial_state = store.get_state(project_id)
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        if not store._gov_policy(connection, project_id).permits(actor_id, 'read_evaluation', 'eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read evaluation data')
    run = store.get_eval_run(project_id, run_id)
    if run.digest_sha256 != run_digest:
        raise PersistenceError('STALE_REVISION', 'EvalRun digest differs')
    if run.split != 'dev' or run.status != 'completed':
        raise PersistenceError('SPLIT_ACCESS_DENIED', 'only completed dev runs are supported')
    if before_arm == after_arm or before_arm not in run.arms or after_arm not in run.arms:
        raise ValueError('two distinct run arms are required')
    root = store.get_run(project_id, run_id)
    if root.status.value != 'completed' or not any(
        item.artifact_id == run_id and item.artifact_type == 'eval-run' and item.digest_sha256 == run_digest
        for item in root.outputs
    ):
        raise PersistenceError('CORRUPT_RECORD', 'root RunStore manifest does not reference the exact EvalRun')
    refs = {item['judgment_id']: item for item in run.judgment_refs}
    calls = {item['call_id']: item for item in run.call_refs}
    if len(refs) != len(run.judgment_refs) or len(calls) != len(run.call_refs):
        raise PersistenceError('CORRUPT_RECORD', 'duplicate run references')
    results = {}
    counts = {}
    for arm in (before_arm, after_arm):
        selected = []
        arm_cases = [case for case in run.case_results if case['arm'] == arm]
        if len({case['case_revision_id'] for case in arm_cases}) != len(arm_cases):
            raise PersistenceError('CORRUPT_RECORD', 'duplicate case in arm')
        counts[arm] = {'recorded_cases': len(arm_cases),
                       'missing_responses': sum(case['final_response_id'] is None for case in arm_cases),
                       'without_judgment': sum(not case['final_judgment_ids'] for case in arm_cases)}
        for case in arm_cases:
            if case['arm'] != arm:
                continue
            for identifier in case['final_judgment_ids']:
                ref = refs.get(identifier)
                if ref is None or ref['arm'] != arm or ref['case_revision_id'] != case['case_revision_id']:
                    raise PersistenceError('CORRUPT_RECORD', 'judgment reference differs from result')
                judgment = store.get_principle_judgment(project_id, identifier)
                if (judgment.digest_sha256 != ref['digest_sha256'] or judgment.response_id != case['final_response_id'] or
                        judgment.split != run.split or judgment.release_id != run.release_id or
                        judgment.release_digest != run.release_digest or judgment.dataset_id != run.dataset_id or
                        judgment.dataset_digest != run.dataset_digest or
                        judgment.case_revision_id != case['case_revision_id'] or judgment.case_digest != case['case_digest']):
                    raise PersistenceError('CORRUPT_RECORD', 'judgment digest or response differs from result')
                call_ref = calls.get(judgment.response_id)
                if call_ref is None or call_ref['arm'] != arm or call_ref['case_revision_id'] != case['case_revision_id']:
                    raise PersistenceError('CORRUPT_RECORD', 'response reference differs from result')
                call = store.get_target_call(project_id, judgment.response_id)
                if (call.digest_sha256 != call_ref['digest_sha256'] or call.eval_run_id != run_id
                        or call.arm != arm or call.case_revision_id != case['case_revision_id']
                        or call.response_sha256 != judgment.response_sha256 or call.status != 'completed'):
                    raise PersistenceError('CORRUPT_RECORD', 'response digest or run differs')
                if call.response_text is None or exact_text_sha256(call.response_text) != judgment.response_sha256:
                    raise PersistenceError('CORRUPT_RECORD', 'response text digest differs')
                if judgment.evidence_excerpt is not None:
                    start, end = judgment.evidence_start, judgment.evidence_end
                    if (start is None or end is None or call.response_text[start:end] != judgment.evidence_excerpt
                            or exact_text_sha256(judgment.evidence_excerpt) != judgment.evidence_sha256):
                        raise PersistenceError('CORRUPT_RECORD', 'judgment evidence differs from response')
                selected.append(judgment)
        results[arm] = selected
    if store.get_state(project_id) != initial_state:
        raise PersistenceError('STALE_REVISION', 'project changed during comparison')
    report = compare_dev_judgments(results[before_arm], results[after_arm])
    report.update({'run_id': run_id, 'run_digest': run_digest, 'before_arm': before_arm,
                   'after_arm': after_arm, 'release_id': run.release_id,
                   'release_digest': run.release_digest, 'case_counts': counts})
    return report
