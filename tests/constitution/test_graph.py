from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mason.constitution import Relation, RelationKind, RelationStatus, ReviewStatus, Scope
from mason.constitution.graph import (
    GraphIndex, GraphSnapshot, ScopeMatch, build_graph, compare_scopes,
    export_graph_bytes, graph_is_current, load_graph_bytes,
)
from mason.constitution.persistence import EntityBatch, SQLiteStore
from mason.contracts import PermissionStatus, canonical_json_bytes
from tests.constitution.fixtures import PROJECT_ID, make_identities, make_project, make_revisions
from tests.contracts.fixtures import make_evidence_span, make_source_record


class GraphTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = SQLiteStore(Path(temp.name) / "graph.sqlite3")
        self.addCleanup(self.store.close)
        self.store.create_project(make_project())

    def seed(self, *, revisions=None, source=None) -> None:
        initial_revisions = tuple(replace(item, review_status=ReviewStatus.PROPOSED,
                                          review_decision_ids=()) for item in (revisions or make_revisions()))
        self.store.commit(PROJECT_ID, EntityBatch(
            sources=(source or make_source_record(),),
            evidence_spans=(make_evidence_span(), make_evidence_span(with_excerpt=False)),
            principles=make_identities(), revisions=initial_revisions,
        ), expected_revision=1)

    def add_relations(self, *relations: Relation) -> None:
        self.store.commit(PROJECT_ID, EntityBatch(relations=relations),
                          expected_revision=self.store.get_state(PROJECT_ID).revision)

    def relation(self, relation_id: str, source: str, target: str,
                 kind: RelationKind, *, scope=None, condition=None) -> Relation:
        return Relation(relation_id=relation_id, project_id=PROJECT_ID,
                        from_revision_id=source, to_revision_id=target,
                        kind=kind, status=RelationStatus.PROPOSED,
                        scope=scope, condition=condition)

    def test_canonical_export_sources_and_direction(self) -> None:
        self.seed()
        self.add_relations(self.relation("eq-1", "rev-honesty-1", "rev-privacy-1", RelationKind.EQUIVALENT_TO),
                           self.relation("ref-1", "rev-honesty-1", "rev-privacy-1", RelationKind.REFINES))
        graph = build_graph(self.store, PROJECT_ID)
        self.assertEqual(GraphSnapshot.from_dict(graph.to_dict()), graph)
        self.assertEqual(export_graph_bytes(graph), canonical_json_bytes(graph.to_dict()))
        self.assertEqual(load_graph_bytes(export_graph_bytes(graph)), graph)
        index = GraphIndex(graph)
        self.assertEqual(tuple(node.revision_id for node in index.by_source("src-demo-1")),
                         ("rev-honesty-1", "rev-privacy-1"))
        self.assertEqual(tuple(node.revision_id for node in index.neighbors("rev-privacy-1", kind=RelationKind.EQUIVALENT_TO)),
                         ("rev-honesty-1",))
        self.assertEqual(index.neighbors("rev-privacy-1", kind=RelationKind.REFINES), ())
        self.assertEqual(tuple(node.revision_id for node in index.by_scope(Scope(profiles=("general",), domains=()))),
                         ("rev-honesty-1",))
        self.assertTrue(graph_is_current(self.store, graph))

    def test_old_revision_is_historical_and_branch_is_reported(self) -> None:
        self.seed()
        self.add_relations(self.relation("ref-1", "rev-honesty-1", "rev-privacy-1", RelationKind.REFINES))
        old = build_graph(self.store, PROJECT_ID)
        first = make_revisions()[0]
        new = replace(first, revision_id="rev-honesty-2", parent_revision_id=first.revision_id,
                      review_decision_ids=(), review_status=first.review_status.PROPOSED)
        branch = replace(new, revision_id="rev-honesty-3")
        self.store.commit(PROJECT_ID, EntityBatch(revisions=(new, branch)), expected_revision=3)
        graph = build_graph(self.store, PROJECT_ID)
        self.assertFalse(graph_is_current(self.store, old))
        self.assertFalse(next(item for item in graph.nodes if item.revision_id == first.revision_id).current)
        self.assertFalse(graph.edges[0].current)
        self.assertEqual(GraphIndex(graph).relations(current_only=True), ())
        self.assertIn("BRANCHED_REVISION_LINEAGE", {item.code for item in graph.issues})

    def test_typed_cycles_and_scope_uncertainty(self) -> None:
        revisions = make_revisions()
        first = replace(revisions[0], conditions=(), exceptions=())
        same = replace(revisions[1], scope=first.scope, conditions=(), exceptions=())
        self.seed(revisions=(first, same))
        a, b = "rev-honesty-1", "rev-privacy-1"
        self.add_relations(
            self.relation("ref-a", a, b, RelationKind.REFINES),
            self.relation("ref-b", b, a, RelationKind.REFINES),
            self.relation("ovr-a", a, b, RelationKind.OVERRIDES),
            self.relation("ovr-b", b, a, RelationKind.OVERRIDES),
            self.relation("sup-a", a, b, RelationKind.SUPPORTS),
            self.relation("sup-b", b, a, RelationKind.SUPPORTS),
        )
        codes = {item.code for item in build_graph(self.store, PROJECT_ID).issues}
        self.assertIn("REFINEMENT_CYCLE", codes)
        self.assertIn("COAPPLICABLE_PRECEDENCE_CYCLE", codes)
        self.assertNotIn("SUPPORT_CYCLE", codes)
        self.assertEqual(compare_scopes(Scope(domains=("a",)), Scope(domains=("b",))), ScopeMatch.DISJOINT)
        self.assertEqual(compare_scopes(Scope(profiles=("general",)), Scope(profiles=("general",), domains=("privacy",))), ScopeMatch.UNKNOWN)

    def test_disjoint_override_cycle_is_not_coapplicable(self) -> None:
        a, b = make_revisions()
        a = replace(a, scope=Scope(domains=("alpha",)))
        b = replace(b, scope=Scope(domains=("beta",)))
        self.seed(revisions=(a, b))
        self.add_relations(self.relation("ovr-a", a.revision_id, b.revision_id, RelationKind.OVERRIDES),
                           self.relation("ovr-b", b.revision_id, a.revision_id, RelationKind.OVERRIDES))
        self.assertFalse(any("PRECEDENCE_CYCLE" in item.code for item in build_graph(self.store, PROJECT_ID).issues))

    def test_textual_conditions_keep_precedence_cycle_uncertain(self) -> None:
        a, b = make_revisions()
        b = replace(b, scope=a.scope)
        self.seed(revisions=(a, b))
        self.add_relations(self.relation("ovr-a", a.revision_id, b.revision_id, RelationKind.OVERRIDES),
                           self.relation("ovr-b", b.revision_id, a.revision_id, RelationKind.OVERRIDES))
        codes = {item.code for item in build_graph(self.store, PROJECT_ID).issues}
        self.assertIn("POSSIBLE_PRECEDENCE_CYCLE", codes)
        self.assertNotIn("COAPPLICABLE_PRECEDENCE_CYCLE", codes)

    def test_active_override_has_no_inferred_authority(self) -> None:
        self.seed()
        edge = replace(self.relation("ovr-1", "rev-honesty-1", "rev-privacy-1", RelationKind.OVERRIDES),
                       status=RelationStatus.ACTIVE)
        self.add_relations(edge)
        graph = build_graph(self.store, PROJECT_ID)
        self.assertFalse(graph.edges[0].authority_verified)
        self.assertIn("AUTHORITY_UNVERIFIED", {item.code for item in graph.issues})

    def test_unauthorized_source_is_not_indexed(self) -> None:
        source = make_source_record()
        permission = replace(source.permissions[0], status=PermissionStatus.DENIED)
        source = replace(source, permissions=(permission, source.permissions[1]))
        self.seed(source=source)
        graph = build_graph(self.store, PROJECT_ID)
        self.assertEqual(GraphIndex(graph).by_source(source.source_id), ())
        self.assertIn("SOURCE_NOT_AUTHORIZED", {item.code for item in graph.issues})

    def test_new_denied_source_revision_invalidates_source_index(self) -> None:
        self.seed()
        allowed = make_source_record()
        denied = replace(allowed, source_revision="src-rev-2",
                         permissions=(replace(allowed.permissions[0], status=PermissionStatus.DENIED),
                                      allowed.permissions[1]))
        self.store.append_source(PROJECT_ID, denied, expected_revision=2)
        graph = build_graph(self.store, PROJECT_ID)
        self.assertEqual(GraphIndex(graph).by_source(allowed.source_id), ())
        self.assertIn("SOURCE_NOT_AUTHORIZED", {item.code for item in graph.issues})

    def test_bad_limits_and_strict_round_trip(self) -> None:
        self.seed()
        with self.assertRaises(ValueError):
            build_graph(self.store, PROJECT_ID, max_nodes=1)
        graph = build_graph(self.store, PROJECT_ID)
        data = graph.to_dict()
        data["unknown"] = True
        with self.assertRaises(ValueError):
            GraphSnapshot.from_dict(data)

    def test_current_queries_exclude_rejected_and_obsolete_edges(self) -> None:
        self.seed()
        rejected = replace(self.relation('rejected-edge', 'rev-honesty-1', 'rev-privacy-1',
            RelationKind.SUPPORTS), status=RelationStatus.REJECTED)
        obsolete = replace(self.relation('obsolete-edge', 'rev-privacy-1', 'rev-honesty-1',
            RelationKind.SUPPORTS), status=RelationStatus.OBSOLETE)
        self.add_relations(rejected, obsolete)
        index = GraphIndex(build_graph(self.store, PROJECT_ID))
        self.assertEqual(len(index.relations()), 2)
        self.assertEqual(index.relations(current_only=True), ())
        self.assertEqual(index.neighbors('rev-honesty-1', current_only=True), ())


if __name__ == "__main__":
    unittest.main()
