"""Indexed, read-only graph queries."""

from __future__ import annotations

from collections import defaultdict

from ..core.models import RelationKind, RelationStatus, Scope
from .models import GraphEdge, GraphNode, GraphSnapshot
from .service import ScopeMatch, compare_scopes


class GraphIndex:
    def __init__(self, graph: GraphSnapshot) -> None:
        self.graph = graph
        self.nodes = {item.revision_id: item for item in graph.nodes}
        self.edges = {item.relation_id: item for item in graph.edges}
        self._adjacent: dict[str, list[GraphEdge]] = defaultdict(list)
        self._sources: dict[str, list[GraphNode]] = defaultdict(list)
        for edge in graph.edges:
            self._adjacent[edge.from_revision_id].append(edge)
            self._adjacent[edge.to_revision_id].append(edge)
        for node in graph.nodes:
            for source_id in node.source_ids:
                self._sources[source_id].append(node)

    def neighbors(self, revision_id: str, *, kind: RelationKind | None = None,
                  current_only: bool = False) -> tuple[GraphNode, ...]:
        if revision_id not in self.nodes:
            raise KeyError(revision_id)
        result: dict[str, GraphNode] = {}
        for edge in self._adjacent.get(revision_id, ()):
            if kind is not None and edge.kind is not kind:
                continue
            if current_only and (not edge.current or edge.status in (RelationStatus.REJECTED, RelationStatus.OBSOLETE)):
                continue
            if edge.from_revision_id == revision_id:
                other = edge.to_revision_id
            elif edge.kind in (RelationKind.EQUIVALENT_TO, RelationKind.CONFLICTS_WITH):
                other = edge.from_revision_id
            else:
                continue
            result[other] = self.nodes[other]
        return tuple(result[key] for key in sorted(result))

    def by_source(self, source_id: str, *, current_only: bool = False) -> tuple[GraphNode, ...]:
        return tuple(item for item in self._sources.get(source_id, ()) if item.current or not current_only)

    def by_scope(self, scope: Scope, *, include_unknown: bool = False,
                 current_only: bool = False) -> tuple[GraphNode, ...]:
        return tuple(item for item in self.graph.nodes
                     if (item.current or not current_only) and
                     (compare_scopes(item.scope, scope) is ScopeMatch.OVERLAP or
                      (include_unknown and compare_scopes(item.scope, scope) is ScopeMatch.UNKNOWN)))

    def relations(self, *, kind: RelationKind | None = None,
                  current_only: bool = False) -> tuple[GraphEdge, ...]:
        return tuple(item for item in self.graph.edges
                     if (kind is None or item.kind is kind) and
                     (not current_only or (item.current and item.status not in (RelationStatus.REJECTED, RelationStatus.OBSOLETE))))
