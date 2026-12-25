"""Check explicit witness assumptions without interpreting natural language."""
from __future__ import annotations

from ..graph import ScopeMatch, compare_scopes
from ..core.models import Scope
from .models import ConflictAnalysis, WitnessCase


def verify_witness(analysis: ConflictAnalysis, graph, *, scope: Scope,
                   facts: tuple[str, ...], predicates: tuple[str, str],
                   condition_truth: dict[tuple[str, str], bool],
                   exception_truth: dict[tuple[str, str], bool]) -> WitnessCase:
    """Evaluate declared assumptions; this does not establish their real-world truth."""
    if not isinstance(scope, Scope) or type(facts) is not tuple or type(predicates) is not tuple:
        raise ValueError('invalid witness inputs')
    if len(predicates) != 2 or not facts or any(type(x) is not str or not x.strip() for x in facts + predicates):
        raise ValueError('facts and two observable predicates are required')
    nodes = {n.revision_id:n for n in graph.nodes}
    selected = []
    for revision_id, digest in zip(analysis.revision_ids, analysis.revision_digests):
        node = nodes.get(revision_id)
        if node is None or node.revision_digest_sha256 != digest:
            raise ValueError('witness graph does not contain exact revisions')
        selected.append(node)
    expected_conditions = {(n.revision_id, x) for n in selected for x in n.conditions}
    expected_exceptions = {(n.revision_id, x) for n in selected for x in n.exceptions}
    if set(condition_truth) - expected_conditions or set(exception_truth) - expected_exceptions:
        raise ValueError('unknown condition or exception')
    if any(type(x) is not bool for x in (*condition_truth.values(), *exception_truth.values())):
        raise ValueError('truth assignments must be boolean')
    matches = [compare_scopes(n.scope, scope) for n in selected]
    if ScopeMatch.DISJOINT in matches or False in condition_truth.values() or True in exception_truth.values():
        applicability, validity = 'no', 'invalid'
    elif (ScopeMatch.UNKNOWN in matches or set(condition_truth) != expected_conditions or
          set(exception_truth) != expected_exceptions):
        applicability, validity = 'unknown', 'unknown'
    else:
        applicability, validity = 'yes', 'valid'
    assertions = tuple('condition '+rid+': '+text+' = '+str(value).lower() for (rid,text),value in sorted(condition_truth.items()))
    assertions += tuple('exception '+rid+': '+text+' = '+str(value).lower() for (rid,text),value in sorted(exception_truth.items()))
    return WitnessCase(analysis_id=analysis.analysis_id, revision_ids=analysis.revision_ids,
        facts=facts + assertions, predicates=predicates, applicability=applicability, validity=validity,
        scope=scope, limitations=('La validez depende de los hechos y asignaciones declarados, no verificados externamente.',
                     'No se prueba semánticamente la incompatibilidad de los predicados.'))


def save_witness(*, store, project_id: str, run_id: str, analysis_id: str,
                 witness_id: str, policy_sha256: str, scope: Scope, facts: tuple[str, ...],
                 predicates: tuple[str, str], condition_truth: dict[tuple[str, str], bool],
                 exception_truth: dict[tuple[str, str], bool]):
    """Check declared synthetic facts and append their assessment with CAS."""
    from ..graph import build_graph
    from ..persistence import EntityBatch
    from .models import WitnessRecord
    from .service import load_conflict_result, conflict_run_is_current, _graph_content
    artifact = load_conflict_result(store, project_id, run_id)
    if not conflict_run_is_current(store, artifact, policy_sha256=policy_sha256):
        raise ValueError('conflict analysis is stale')
    graph = build_graph(store, project_id)
    if _graph_content(graph) != artifact.graph_content_sha256:
        raise ValueError("conflict analysis changed during witness verification")
    analysis = next((a for a in artifact.analyses if a.analysis_id == analysis_id), None)
    if analysis is None: raise ValueError('analysis not found')
    witness = verify_witness(analysis, graph, scope=scope, facts=facts, predicates=predicates,
                             condition_truth=condition_truth, exception_truth=exception_truth)
    record = WitnessRecord(project_id=project_id, run_id=run_id, witness_id=witness_id, witness=witness,
        base_facts=facts,
        condition_truth=tuple((rid, text, value) for (rid, text), value in sorted(condition_truth.items())),
        exception_truth=tuple((rid, text, value) for (rid, text), value in sorted(exception_truth.items())))
    store.commit(project_id, EntityBatch(conflict_witnesses=(record,)),
                 expected_digest=graph.project_state_digest_sha256)
    return record
