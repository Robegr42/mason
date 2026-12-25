"""Deterministic graph construction and typed diagnostics; no normative writes."""

from __future__ import annotations

from collections import defaultdict
from enum import Enum

from mason.contracts import PermissionPurpose, PermissionStatus, SourceStatus
from mason.contracts.canonical import canonical_sha256

from ..core.models import RelationKind, RelationStatus, Scope
from ..core.validation import assert_valid_snapshot
from ..persistence import PersistenceError, PersistenceStore
from .models import GraphEdge, GraphIssue, GraphNode, GraphSnapshot, GraphSourceRef


class ScopeMatch(str, Enum):
    OVERLAP = "overlap"
    DISJOINT = "disjoint"
    UNKNOWN = "unknown"


def compare_scopes(left: Scope, right: Scope) -> ScopeMatch:
    """Compare explicit labels only; never infer an ontology from their names."""
    for name in ("profiles", "domains"):
        a, b = set(getattr(left, name)), set(getattr(right, name))
        if a and b and a.isdisjoint(b):
            return ScopeMatch.DISJOINT
    if set(left.profiles) == set(right.profiles) and set(left.domains) == set(right.domains):
        return ScopeMatch.OVERLAP
    return ScopeMatch.UNKNOWN


def _cycles(edges: tuple[GraphEdge, ...], kind: RelationKind) -> tuple[tuple[str, ...], ...]:
    outgoing: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        if edge.kind is kind and edge.status not in (RelationStatus.REJECTED, RelationStatus.OBSOLETE):
            outgoing[edge.from_revision_id].append(edge.to_revision_id)
    for targets in outgoing.values():
        targets.sort()
    seen: set[str] = set()
    on_stack: dict[str, int] = {}
    path: list[str] = []
    found: set[tuple[str, ...]] = set()

    def visit(node: str) -> None:
        seen.add(node)
        on_stack[node] = len(path)
        path.append(node)
        for target in outgoing.get(node, ()):
            if target in on_stack:
                cycle = tuple(path[on_stack[target]:])
                rotations = [cycle[index:] + cycle[:index] for index in range(len(cycle))]
                found.add(min(rotations))
            elif target not in seen:
                visit(target)
        path.pop()
        del on_stack[node]

    for node in sorted(outgoing):
        if node not in seen:
            visit(node)
    return tuple(sorted(found))


def _cycle_issue(cycle: tuple[str, ...], edges: tuple[GraphEdge, ...], kind: RelationKind,
                 nodes: dict[str, GraphNode]) -> GraphIssue | None:
    pairs = tuple(zip(cycle, cycle[1:] + cycle[:1]))
    members = [edge for source, target in pairs for edge in edges
               if edge.kind is kind and edge.from_revision_id == source and edge.to_revision_id == target
               and edge.status not in (RelationStatus.REJECTED, RelationStatus.OBSOLETE)]
    relation_ids = tuple(sorted({item.relation_id for item in members}))
    if kind is RelationKind.OVERRIDES:
        matches = [compare_scopes(nodes[source].scope, nodes[target].scope) for source, target in pairs]
        if ScopeMatch.DISJOINT in matches:
            return None
        if any(nodes[revision_id].conditions or nodes[revision_id].exceptions for revision_id in cycle):
            matches.append(ScopeMatch.UNKNOWN)
        for edge in members:
            if edge.scope is not None:
                matches.extend((compare_scopes(edge.scope, nodes[edge.from_revision_id].scope),
                                compare_scopes(edge.scope, nodes[edge.to_revision_id].scope)))
            if edge.condition is not None:
                matches.append(ScopeMatch.UNKNOWN)
        if ScopeMatch.DISJOINT in matches:
            return None
        code = "COAPPLICABLE_PRECEDENCE_CYCLE" if all(item is ScopeMatch.OVERLAP for item in matches) else "POSSIBLE_PRECEDENCE_CYCLE"
    else:
        code = {RelationKind.REFINES: "REFINEMENT_CYCLE",
                RelationKind.DEPENDS_ON: "DEPENDENCY_CYCLE",
                RelationKind.DERIVED_FROM: "LINEAGE_CYCLE",
                RelationKind.SUPERSEDES: "LINEAGE_CYCLE"}[kind]
    return GraphIssue(code=code, revision_ids=cycle, relation_ids=relation_ids)


def build_graph(store: PersistenceStore, project_id: str, *, max_nodes: int = 500,
                max_edges: int = 2000) -> GraphSnapshot:
    if type(max_nodes) is not int or max_nodes < 1 or type(max_edges) is not int or max_edges < 1:
        raise ValueError("graph limits must be positive integers")
    before = store.get_state(project_id)
    snapshot = store.load_snapshot(project_id)
    assert_valid_snapshot(snapshot)
    if len(snapshot.revisions) > max_nodes or len(snapshot.relations) > max_edges:
        raise ValueError("graph exceeds configured size limit")
    revisions = {item.revision_id: item for item in snapshot.revisions}
    children: dict[str, list[str]] = defaultdict(list)
    for revision in snapshot.revisions:
        if revision.parent_revision_id is not None:
            children[revision.parent_revision_id].append(revision.revision_id)
    issues: list[GraphIssue] = []
    by_principle: dict[str, list[str]] = defaultdict(list)
    for revision in snapshot.revisions:
        if not children[revision.revision_id]:
            by_principle[revision.principle_id].append(revision.revision_id)
    for leaves in by_principle.values():
        if len(leaves) > 1:
            issues.append(GraphIssue(code="BRANCHED_REVISION_LINEAGE", revision_ids=tuple(sorted(leaves))))
    nodes: list[GraphNode] = []
    for revision in sorted(snapshot.revisions, key=lambda item: item.revision_id):
        sources: list[GraphSourceRef] = []
        for span_id in revision.origin.evidence_span_ids:
            try:
                span = store.get_evidence_span(project_id, span_id)
                source = store.get_source(project_id, span.source_id, span.source_revision)
            except PersistenceError:
                issues.append(GraphIssue(code="SOURCE_REFERENCE_UNAVAILABLE", revision_ids=(revision.revision_id,)))
                continue
            permitted = any(item.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES
                            and item.status is PermissionStatus.ALLOWED for item in source.permissions)
            revisions_of_source = store.list_sources(project_id, source_id=source.source_id)
            current_permission = all(
                item.status is SourceStatus.ACCEPTED and
                any(permission.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES
                    and permission.status is PermissionStatus.ALLOWED for permission in item.permissions)
                for item in revisions_of_source
            )
            if source.project_id != project_id or source.status is not SourceStatus.ACCEPTED or not permitted or not current_permission:
                issues.append(GraphIssue(code="SOURCE_NOT_AUTHORIZED", revision_ids=(revision.revision_id,)))
                continue
            sources.append(GraphSourceRef(source_id=source.source_id,
                source_revision=source.source_revision, source_digest_sha256=canonical_sha256(source.to_dict()),
                span_id=span.span_id, span_digest_sha256=canonical_sha256(span.to_dict())))
        nodes.append(GraphNode(principle_id=revision.principle_id, revision_id=revision.revision_id,
            revision_digest_sha256=canonical_sha256(revision.to_dict()),
            parent_revision_id=revision.parent_revision_id, scope=revision.scope,
            conditions=revision.conditions, exceptions=revision.exceptions,
            source_refs=tuple(sorted(sources, key=lambda item: item.span_id)),
            current=not children[revision.revision_id],
            review_status=revision.review_status.value))
    node_index = {item.revision_id: item for item in nodes}
    edges: list[GraphEdge] = []
    for relation in sorted(snapshot.relations, key=lambda item: item.relation_id):
        current = node_index[relation.from_revision_id].current and node_index[relation.to_revision_id].current
        sensitive = relation.kind in (RelationKind.OVERRIDES, RelationKind.EXCEPTION_TO)
        if sensitive and relation.status is RelationStatus.ACTIVE:
            issues.append(GraphIssue(code="AUTHORITY_UNVERIFIED", revision_ids=(relation.from_revision_id,
                relation.to_revision_id), relation_ids=(relation.relation_id,)))
        edges.append(GraphEdge(relation_id=relation.relation_id,
            relation_digest_sha256=canonical_sha256(relation.to_dict()),
            from_revision_id=relation.from_revision_id, to_revision_id=relation.to_revision_id,
            kind=relation.kind, status=relation.status, scope=relation.scope, condition=relation.condition,
            current=current, authority_verified=False))
    edge_tuple = tuple(edges)
    for kind in (RelationKind.REFINES, RelationKind.DEPENDS_ON, RelationKind.OVERRIDES,
                 RelationKind.DERIVED_FROM, RelationKind.SUPERSEDES):
        for cycle in _cycles(edge_tuple, kind):
            issue = _cycle_issue(cycle, edge_tuple, kind, node_index)
            if issue is not None:
                issues.append(issue)
    after = store.get_state(project_id)
    if before != after:
        raise ValueError("STALE_GRAPH_INPUT: project changed during graph construction")
    return GraphSnapshot(project_id=project_id, project_state_digest_sha256=before.digest_sha256,
        nodes=tuple(nodes), edges=edge_tuple,
        issues=tuple(sorted(issues, key=lambda item: (item.code, item.revision_ids, item.relation_ids))))


def graph_is_current(store: PersistenceStore, graph: GraphSnapshot) -> bool:
    try:
        return store.get_state(graph.project_id).digest_sha256 == graph.project_state_digest_sha256
    except PersistenceError:
        return False
