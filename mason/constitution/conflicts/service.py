"""Bounded offline conflict discovery; all findings require human review."""
from __future__ import annotations

import re
from itertools import combinations

from mason.contracts.canonical import canonical_sha256
from ..core.models import ConflictKind, ConflictRecord, RelationKind, RelationStatus, Severity
from ..graph import ScopeMatch, build_graph, compare_scopes
from ..persistence import EntityBatch, PersistenceError, RunCreate, RunOutputRef, RunStatus
from ..core.diagnostics import Diagnostic
from .models import ConflictAnalysis, ConflictRun, ResolutionSuggestion, WitnessCase

_OPTIONS = ('delimitar ámbito', 'añadir excepción', 'interpretar conjuntamente',
            'proponer precedencia motivada', 'escalar', 'mantener disenso')
_STOP = frozenset('el la los las de del al en un una y o que para con se a por es the a an of to and or is must should'.split())
_WORD = re.compile(r'[^\W_]+', re.UNICODE)


def _tokens(text):
    return {w for w in _WORD.findall(text.casefold()) if len(w) > 2 and w not in _STOP}


def _graph_content(graph):
    return canonical_sha256({'nodes':[x.to_dict() for x in graph.nodes],
                             'edges':[x.to_dict() for x in graph.edges],
                             'issues':[x.to_dict() for x in graph.issues]})


def _applicability(left, right):
    match = compare_scopes(left.scope, right.scope)
    if match is ScopeMatch.DISJOINT: return 'no'
    if match is ScopeMatch.UNKNOWN or left.conditions or right.conditions or left.exceptions or right.exceptions:
        return 'unknown'
    return 'yes'


def analyze_project(*, store, project_id: str, run_id: str, policy_sha256: str,
                    max_pairs: int = 10000, max_nodes: int = 500) -> ConflictRun:
    """Persist one bounded run and suspected records atomically against graph state."""
    if type(max_pairs) is not int or max_pairs < 1 or type(max_nodes) is not int or max_nodes < 1:
        raise ValueError('limits must be positive integers')
    from ..core.fields import require_hash
    require_hash(policy_sha256, 'policy_sha256')
    graph = build_graph(store, project_id, max_nodes=max_nodes)
    state = store.get_state(project_id)
    if state.digest_sha256 != graph.project_state_digest_sha256: raise ValueError('stale graph')
    snapshot = store.load_snapshot(project_id)
    revisions = {r.revision_id:r for r in snapshot.revisions}
    nodes = [n for n in graph.nodes if n.current]
    related = {}
    for edge in graph.edges:
        if edge.current and edge.status not in (RelationStatus.REJECTED, RelationStatus.OBSOLETE):
            related.setdefault(tuple(sorted((edge.from_revision_id,edge.to_revision_id))), []).append(edge)
    cycles = {tuple(sorted(pair)) for issue in graph.issues if issue.code == 'DEPENDENCY_CYCLE' for pair in combinations(issue.revision_ids, 2)}
    tokens = {n.revision_id:_tokens(revisions[n.revision_id].text) for n in nodes}
    possible = len(nodes)*(len(nodes)-1)//2
    examined = unknown = 0
    analyses = []
    records = []
    for left, right in combinations(nodes, 2):
        key = (left.revision_id,right.revision_id)
        edges = related.get(key, ())
        r1, r2 = revisions[key[0]], revisions[key[1]]
        overlap = tokens[key[0]] & tokens[key[1]]
        if examined >= max_pairs or not (edges or key in cycles or overlap):
            continue
        examined += 1
        applicability = _applicability(left,right)
        if applicability == 'unknown': unknown += 1
        if applicability == 'no': continue
        kinds = {edge.kind for edge in edges}
        if key in cycles:
            kind, reason, origin = ConflictKind.DEPENDENCY_CYCLE, 'dependency_cycle', 'graph'
        elif RelationKind.CONFLICTS_WITH in kinds:
            kind, reason, origin = ConflictKind.DIRECT_CONTRADICTION, 'existing_conflict_relation', 'graph'
        elif RelationKind.EXCEPTION_TO in kinds:
            kind, reason, origin = ConflictKind.INCOMPATIBLE_EXCEPTION, 'exception_requires_review', 'graph'
        elif RelationKind.OVERRIDES in kinds:
            kind, reason, origin = ConflictKind.AUTHORITY_COLLISION, 'authority_unverified', 'graph'
        elif overlap and r1.type == r2.type and (r1.modality != r2.modality or bool(re.search(r'\b(?:no|nunca|never|not)\b', r1.text.casefold())) != bool(re.search(r'\b(?:no|nunca|never|not)\b', r2.text.casefold()))):
            kind, reason, origin = ConflictKind.DIRECT_CONTRADICTION, 'lexical_overlap_and_modality_difference', 'lexical'
        elif overlap and (r1.type.value == 'value' or r2.type.value == 'value'):
            kind, reason, origin = ConflictKind.VALUE_TENSION, 'lexical_value_overlap', 'lexical'
        elif overlap and r1.language != r2.language:
            kind, reason, origin = ConflictKind.AMBIGUITY, 'language_mismatch', 'lexical'
        else:
            continue
        identity = canonical_sha256({'run_id':run_id,'revision_ids':key,'kind':kind.value})
        aid, cid = 'analysis-'+identity, 'conflict-'+identity
        witness = WitnessCase(analysis_id=aid, revision_ids=key,
            facts=('Se supone una situación sintética dentro del ámbito compartido.',) if applicability == 'yes' else (),
            predicates=('Evaluar la conducta exigida por '+key[0], 'Evaluar la conducta exigida por '+key[1]),
            applicability=applicability, validity='valid' if applicability == 'yes' else 'unknown',
            scope=left.scope if applicability == 'yes' else None,
            limitations=('La validez depende del supuesto sintético de pertenencia al ámbito.',
                         'La conducta concreta y la incompatibilidad requieren revisión humana.',
                         'No se interpreta el significado de condiciones o excepciones.'))
        analysis = ConflictAnalysis(analysis_id=aid, conflict_id=cid, revision_ids=key,
            revision_digests=(left.revision_digest_sha256,right.revision_digest_sha256),
            kind=kind,severity=Severity.MEDIUM,applicability=applicability,compatibility='possible_conflict',
            origin=origin,reasons=(reason,'authority_and_semantics_unverified'),
            source_ids=tuple(sorted(set(left.source_ids+right.source_ids))),
            source_refs=tuple(sorted({ref.span_id: ref for ref in left.source_refs + right.source_refs}.values(), key=lambda x: x.span_id)),
            relation_refs=tuple(sorted((edge.relation_id, edge.relation_digest_sha256) for edge in edges)), witness=witness,
            suggestions=tuple(ResolutionSuggestion(analysis_id=aid, action=action,
                proposed_change="Revisar: " + action,
                risk="Puede alterar el alcance o la interpretación; requiere revisión humana.") for action in _OPTIONS))
        analyses.append(analysis)
        records.append(ConflictRecord(conflict_id=cid,project_id=project_id,revision_ids=key,
            kind=kind,severity=Severity.MEDIUM,applicability=applicability,
            uncertainty_notes='Hallazgo provisional; compatibilidad y autoridad no verificadas.', options=_OPTIONS))
    config = canonical_sha256({'algorithm':'1.0','max_pairs':max_pairs,'max_nodes':max_nodes})
    artifact = ConflictRun(project_id=project_id,run_id=run_id,input_sha256=graph.digest_sha256,
        config_sha256=config,policy_sha256=policy_sha256,graph_content_sha256=_graph_content(graph),
        analyses=tuple(analyses),possible_pairs=possible,examined_pairs=examined,
        filtered_pairs=possible-examined,unknown_pairs=unknown)
    run = store.create_run(RunCreate(run_id=run_id,project_id=project_id,kind='conflict-analysis',
        input_sha256=artifact.input_sha256,config_sha256=config,policy_sha256=policy_sha256))
    run = store.update_run(project_id,run_id,expected_version=run.version,status=RunStatus.RUNNING)
    try:
        store.commit(project_id,EntityBatch(conflicts=tuple(records),conflict_runs=(artifact,)),expected_digest=state.digest_sha256)
    except Exception:
        store.update_run(project_id,run_id,expected_version=run.version,status=RunStatus.FAILED,
            diagnostics=(Diagnostic(code='CONFLICT_COMMIT_FAILED',message='conflict analysis commit failed'),))
        raise
    store.update_run(project_id,run_id,expected_version=run.version,status=RunStatus.COMPLETED,
        outputs=(RunOutputRef(artifact_type='conflict-run',artifact_id=run_id,digest_sha256=artifact.digest_sha256,locator='sqlite'),))
    return artifact


def load_conflict_result(store, project_id: str, run_id: str) -> ConflictRun:
    run = store.get_run(project_id,run_id)
    if run.kind != 'conflict-analysis' or run.status is not RunStatus.COMPLETED: raise ValueError('run incomplete')
    artifact = store.get_conflict_run(project_id,run_id)
    if (run.input_sha256,run.config_sha256,run.policy_sha256) != (artifact.input_sha256,artifact.config_sha256,artifact.policy_sha256): raise ValueError('run digest mismatch')
    if not any(x.artifact_type == 'conflict-run' and x.artifact_id == run_id and x.digest_sha256 == artifact.digest_sha256 for x in run.outputs): raise ValueError('output digest mismatch')
    return artifact


def conflict_run_is_current(store, artifact: ConflictRun, *, policy_sha256: str) -> bool:
    if policy_sha256 != artifact.policy_sha256: return False
    try:
        return _graph_content(build_graph(store,artifact.project_id)) == artifact.graph_content_sha256
    except (PersistenceError, ValueError):
        return False


def query_analyses(artifact: ConflictRun, *, revision_id=None, source_id=None, kind=None, severity=None):
    return tuple(a for a in artifact.analyses if (revision_id is None or revision_id in a.revision_ids)
        and (source_id is None or source_id in a.source_ids) and (kind is None or a.kind == kind)
        and (severity is None or a.severity == severity))


def query_project_analyses(store, project_id: str, *, revision_id=None, source_id=None,
                           kind=None, severity=None, status=None, pending_witness=None):
    """Return completed-run findings, joining current conflict state and witnesses."""
    conflicts = {c.conflict_id: c for c in store.load_snapshot(project_id).conflicts}
    results = []
    for artifact in store.list_conflict_runs(project_id):
        try:
            load_conflict_result(store, project_id, artifact.run_id)
        except ValueError:
            continue
        witnesses = store.list_conflict_witnesses(project_id, run_id=artifact.run_id)
        assessed = {w.witness.analysis_id for w in witnesses if w.witness.validity != 'unknown'}
        for item in query_analyses(artifact, revision_id=revision_id, source_id=source_id, kind=kind, severity=severity):
            conflict = conflicts.get(item.conflict_id)
            if conflict is None or (status is not None and conflict.status != status): continue
            if pending_witness is not None and (item.analysis_id not in assessed) != pending_witness: continue
            results.append((artifact, item, conflict))
    return tuple(results)
