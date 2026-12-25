"""Portable canonical JSON export for a graph projection."""

from __future__ import annotations

from mason.contracts.canonical import canonical_json_bytes, parse_json_object

from .models import GraphSnapshot


def export_graph_bytes(graph: GraphSnapshot) -> bytes:
    return canonical_json_bytes(graph.to_dict())


def load_graph_bytes(raw: str | bytes) -> GraphSnapshot:
    return GraphSnapshot.from_dict(parse_json_object(raw))
