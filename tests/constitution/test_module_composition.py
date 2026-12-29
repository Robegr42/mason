from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mason.constitution import ConflictKind, ConflictRecord, PolicyReference, Severity, ConflictStatus
from mason.constitution.modules import (
    CompositionFindingCode, CompositionPolicy, CompositionRule, CompositionRuleRef,
    CompositionStatus, ConflictSignal, ModuleDependency, ModuleKind, ModuleManifest,
    ModuleRevisionRef, RuleKind, compose_view, create_authorized_composition_draft,
    freeze_composition_policy, get_composition_draft_link, get_composition_policy,
    get_composition_rule, get_composition_view, get_module_manifest, queue_module_review,
    register_composition_rule, register_module_manifest,
)
from mason.constitution.modules.models import ModuleSourcePermission
from mason.constitution.persistence import EntityBatch, PersistenceError, SQLiteStore
from mason.constitution.persistence.migrations import CURRENT_PHYSICAL_SCHEMA_VERSION, MIGRATIONS
from mason.constitution.releases import (
    active_release, change_active_release, export_release, get_release, prepare_ratification, ratify,
)
from mason.constitution.core.models import Scope
from tests.constitution.fixtures import PROJECT_ID, make_policy
from tests.constitution.module_fixtures import CORE_TEXT, OVERLAY_TEXT, ModuleEnvironment


class PureCompositionTests(unittest.TestCase):
    def _manifest(self, module_id, kind, ref, scope, *, dependencies=()):
        return ModuleManifest(
            manifest_id=f"manifest-{module_id}", module_id=module_id, version="1.0",
            kind=kind, project_id=PROJECT_ID, author_id="actor-author",
            release_id=f"release-{module_id}", release_digest_sha256="a" * 64,
            scope=scope, authority_ref=f"auth-{module_id}",
            authority_policy=make_policy("policy-authority-1"),
            revisions=(ModuleRevisionRef(
                principle_id=f"principle-{module_id}", revision_id=f"revision-{module_id}",
                revision_digest_sha256="b" * 64,
            ),),
            source_permissions=(ModuleSourcePermission(
                source_id=f"src-{module_id}", source_revision="rev-1",
                source_digest_sha256="c" * 64, purpose="constitutional_sources", status="allowed",
            ),),
            dependencies=tuple(dependencies),
        )

    def _revision(self, module_id, *, text="texto", modality="prohibition", conditions=(), exceptions=(),
                  scope=None, review_status="approved"):
        return {
            "principle_id": f"principle-{module_id}", "revision_id": f"revision-{module_id}",
            "project_id": PROJECT_ID, "text": text, "type": "hard_constraint",
            "modality": modality, "language": "es",
            "scope": scope or Scope(profiles=("general",), domains=()),
            "conditions": tuple(conditions), "exceptions": tuple(exceptions),
            "review_status": review_status,
            "digest": "b" * 64,
        }

    def test_missing_dependency_and_revision_collision_and_condition_conflict(self):
        core_scope = Scope(profiles=("general",), domains=())
        overlay_scope = Scope(profiles=("general",), domains=("finance",))
        core = self._manifest("core", ModuleKind.CORE, "core", core_scope)
        missing = ModuleDependency(module_id="ghost", version="1.0", manifest_id="manifest-ghost",
                                   digest_sha256="d" * 64)
        overlay = replace(
            self._manifest("overlay", ModuleKind.OVERLAY, "overlay", overlay_scope),
            dependencies=(missing,),
            revisions=(ModuleRevisionRef(principle_id="principle-overlay", revision_id="revision-overlay",
                                         revision_digest_sha256="b" * 64),),
        )
        policy = CompositionPolicy(
            policy_id="policy-1", version="1.0", project_id=PROJECT_ID, author_id="actor-author",
            base=core.ref, overlays=(overlay.ref,), rules=(), scope=overlay_scope,
            combined_authority_ref="auth-combined", governance_policy_sha256="e" * 64,
        )
        revisions = {"revision-core": self._revision("core"), "revision-overlay": self._revision("overlay")}
        view = compose_view(project_id=PROJECT_ID, author_id="actor-author", policy=policy,
                            manifests=(core, overlay), current_revisions=revisions)
        self.assertEqual(view.status, CompositionStatus.BLOCKED)
        self.assertIn(CompositionFindingCode.MISSING_DEPENDENCY,
                      {item.code for item in view.findings})

        # Collision of revision ids across modules is explicit and blocking.
        collision_manifest = replace(
            overlay, manifest_id="manifest-collision", module_id="collision",
            dependencies=(), revisions=core.revisions,
        )
        policy_collision = replace(policy, overlays=(collision_manifest.ref,))
        collision = compose_view(
            project_id=PROJECT_ID, author_id="actor-author", policy=policy_collision,
            manifests=(core, collision_manifest), current_revisions=revisions,
        )
        self.assertIn(CompositionFindingCode.REVISION_COLLISION,
                      {item.code for item in collision.findings})

        # Identical text with incompatible modality requires review.
        same_text_revisions = {
            "revision-core": self._revision("core", text="mismo texto", modality="prohibition"),
            "revision-overlay": self._revision("overlay", text="mismo texto", modality="obligation"),
        }
        conflict_view = compose_view(
            project_id=PROJECT_ID, author_id="actor-author", policy=policy,
            manifests=(core, overlay), current_revisions=same_text_revisions,
        )
        self.assertIn(CompositionFindingCode.CONDITION_CONFLICT,
                      {item.code for item in conflict_view.findings})
        self.assertEqual(conflict_view.status, CompositionStatus.BLOCKED)  # missing dependency is blocking too

        # Explicit CAI-09 style signal produces requires_review when otherwise clean.
        policy_ok = replace(policy, overlays=(replace(overlay, dependencies=()).ref,))
        clean = replace(overlay, dependencies=())
        conflicted = compose_view(
            project_id=PROJECT_ID, author_id="actor-author", policy=policy_ok,
            manifests=(core, clean), current_revisions=revisions,
            conflict_signals=(ConflictSignal(conflict_id="conflict-1",
                                             revision_ids=("revision-core", "revision-overlay")),),
        )
        self.assertEqual(conflicted.status, CompositionStatus.REQUIRES_REVIEW)
        self.assertIn(CompositionFindingCode.CONFLICT_REQUIRES_REVIEW,
                      {item.code for item in conflicted.findings})

    def test_cross_domain_exception_escalation_blocks_without_authority(self):
        core_scope = Scope(profiles=("general",), domains=())
        overlay_scope = Scope(profiles=("general",), domains=("finance",))
        core = self._manifest("core", ModuleKind.CORE, "core", core_scope)
        overlay = self._manifest("overlay", ModuleKind.OVERLAY, "overlay", overlay_scope)
        rule = CompositionRule(
            rule_id="rule-exception", project_id=PROJECT_ID, author_id="actor-author",
            rule_kind=RuleKind.EXCEPTION_SCOPE, source_module_id="overlay",
            subject_revision_id="revision-overlay", target_revision_id="revision-core",
            scope=Scope(profiles=("general",), domains=("operations",)),
            authority_ref="auth-rule", rationale="intento fuera de ámbito",
        )
        # A malformed rule reference digest is detected before any rule is applied.
        bad_policy = CompositionPolicy(
            policy_id="policy-bad", version="1.0", project_id=PROJECT_ID, author_id="actor-author",
            base=core.ref, overlays=(overlay.ref,),
            rules=(CompositionRuleRef(rule_id=rule.rule_id, digest_sha256="f" * 64,
                                      review_decision_id="decision-rule"),),
            scope=Scope(profiles=("general",), domains=("finance", "operations")),
            combined_authority_ref="auth-combined", governance_policy_sha256="e" * 64,
        )
        revisions = {"revision-core": self._revision("core"), "revision-overlay": self._revision("overlay")}
        relation = {
            "relation_id": "rel-overlay-to-core", "from_revision_id": "revision-overlay",
            "to_revision_id": "revision-core", "kind": "exception_to", "status": "active",
            "scope": Scope(profiles=("general",), domains=("finance",)), "condition": None,
            "digest_sha256": "9" * 64,
        }
        view = compose_view(
            project_id=PROJECT_ID, author_id="actor-author", policy=bad_policy,
            manifests=(core, overlay), rules=(rule,), current_revisions=revisions,
            source_relations=(relation,),
        )
        self.assertIn(CompositionFindingCode.PRECEDENCE_UNAUTHORIZED,
                      {item.code for item in view.findings})
        self.assertNotIn("rel-overlay-to-core", {item.relation_id for item in view.relations})

        good_policy = replace(
            bad_policy,
            rules=(CompositionRuleRef(rule_id=rule.rule_id, digest_sha256=rule.digest_sha256,
                                      review_decision_id="decision-rule"),),
        )
        escalated = compose_view(
            project_id=PROJECT_ID, author_id="actor-author", policy=good_policy,
            manifests=(core, overlay), rules=(rule,), current_revisions=revisions,
            source_relations=(relation,),
        )
        self.assertEqual(escalated.status, CompositionStatus.BLOCKED)
        self.assertIn(CompositionFindingCode.EXCEPTION_SCOPE_ESCALATION,
                      {item.code for item in escalated.findings})
        self.assertNotIn("rel-overlay-to-core", {item.relation_id for item in escalated.relations})


class ModuleCompositionServiceTests(unittest.TestCase):
    def test_core_immutability_candidate_view_review_authority_and_new_release_lineage(self):
        env = ModuleEnvironment(self)
        core_manifest, overlay_manifest = env.register_manifests()
        core_before = get_release(env.store, PROJECT_ID, env.core_release.release_id)
        overlay_before = get_release(env.store, PROJECT_ID, env.overlay_release.release_id)
        core_snapshot = core_before.snapshot
        overlay_snapshot = overlay_before.snapshot

        policy_doc = CompositionPolicy(
            policy_id="policy-compose", version="1.0", project_id=PROJECT_ID,
            author_id="actor-author", base=core_manifest.ref,
            overlays=(overlay_manifest.ref,), rules=(),
            scope=Scope(profiles=("general",), domains=("finance",)),
            combined_authority_ref="auth-combined",
            governance_policy_sha256=env.governance.digest_sha256,
        )
        freeze_composition_policy(
            env.store, PROJECT_ID, policy_doc, actor_id="actor-author",
            event_id="freeze-compose", expected_revision=env.rev(),
        )
        view = env.store and None
        from mason.constitution.modules import compose_project_modules
        view = compose_project_modules(
            env.store, PROJECT_ID, policy_doc.policy_id, actor_id="actor-author",
            event_id="compose-view", expected_revision=env.rev(),
        )
        self.assertEqual(view.status, CompositionStatus.CANDIDATE, view.findings)
        self.assertEqual({item.revision_id: item.module_id for item in view.revisions},
                         {"rev-core-1": "module-core", "rev-overlay-1": "module-overlay"})
        self.assertEqual(view.source_release_refs, tuple(sorted((
            ("module-core", core_manifest.manifest_id, "release-core", core_manifest.release_digest_sha256),
            ("module-overlay", overlay_manifest.manifest_id, "release-overlay", overlay_manifest.release_digest_sha256),
        ))))
        # The local CLI reads the same immutable view artifact.
        from typer.testing import CliRunner
        from mason.cli import app
        database = env.store._ensure_open().execute("PRAGMA database_list").fetchone()[2]
        cli = CliRunner().invoke(app, ["constitution", "modules", "show-view",
                                       str(database), PROJECT_ID, view.view_id, "actor-author"])
        self.assertEqual(cli.exit_code, 0, cli.output)
        self.assertEqual(json.loads(cli.stdout)["view_id"], view.view_id)
        # Candidate view is not a release and cannot be exported or activated.
        with self.assertRaises(PersistenceError) as not_release:
            get_release(env.store, PROJECT_ID, view.view_id)
        self.assertEqual(not_release.exception.code, "ENTITY_NOT_FOUND")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(PersistenceError):
                export_release(env.store, PROJECT_ID, view.view_id, root=directory, package_name="view")
            self.assertEqual(list(Path(directory).iterdir()), [])
        with self.assertRaises(PersistenceError):
            change_active_release(env.store, PROJECT_ID, view.view_id, actor_id="actor-ratifier",
                                  event_id="bad-activate", reason="no", expected_revision=env.rev())

        # Draft creation requires both human review and explicit combined authority.
        with self.assertRaises(PersistenceError):
            create_authorized_composition_draft(
                env.store, PROJECT_ID, view.view_id, view.digest_sha256,
                actor_id="actor-ratifier", event_id="bad-draft", reason="sin revisión",
                expected_revision=env.rev(), draft_policy_ref=make_policy("draft-composed"),
            )
        queue_module_review(
            env.store, project_id=PROJECT_ID, target_type="composition_view",
            target_id=view.view_id, task_id="review-view", actor_id="actor-author",
            event_id="queue-view", reason="revisar composición", expected_revision=env.rev(),
        )
        env.decide("review-view", "actor-reviewer", "approve", "approve-view")
        with self.assertRaises(PersistenceError):
            create_authorized_composition_draft(
                env.store, PROJECT_ID, view.view_id, view.digest_sha256,
                actor_id="actor-ratifier", event_id="still-bad-draft", reason="falta autoridad",
                expected_revision=env.rev(), draft_policy_ref=make_policy("draft-composed"),
            )
        queue_module_review(
            env.store, project_id=PROJECT_ID, target_type="composition_view",
            target_id=view.view_id, task_id="authorize-view-task", actor_id="actor-author",
            event_id="queue-authorize-view", reason="autorizar autoridad combinada",
            expected_revision=env.rev(),
        )
        env.store.transition_review_task(
            PROJECT_ID, "authorize-view-task", actor_id="actor-ratifier",
            event_id="claim-authorize-view", action="claim", reason="autoridad",
            expected_revision=env.rev(),
        )
        env.store.submit_review(
            PROJECT_ID, "authorize-view-task", actor_id="actor-ratifier",
            event_id="authorize-view", action="authorize_composition",
            justification="autoridad combinada explícita", expected_revision=env.rev(),
        )
        created = create_authorized_composition_draft(
            env.store, PROJECT_ID, view.view_id, view.digest_sha256,
            actor_id="actor-ratifier", event_id="create-composed-draft",
            reason="composición revisada y autorizada", expected_revision=env.rev(),
            draft_policy_ref=make_policy("draft-composed"), reader=env.reader,
        )
        self.assertEqual(created.draft.parent_release_id, "release-overlay")
        self.assertEqual(get_composition_draft_link(env.store, PROJECT_ID, created.draft.draft_id), created.link)
        queue_review = __import__("mason.constitution.governance.review", fromlist=["queue_review"]).queue_review
        queue_review(
            store=env.store, project_id=PROJECT_ID, task_id="composed-validate",
            target_type="draft", target_id=created.draft.draft_id, actor_id="actor-author",
            event_id="queue-composed-draft", reason="validar borrador compuesto",
            expected_revision=env.rev(),
        )
        env.decide("composed-validate", "actor-reviewer", "validate_draft", "validate-composed")
        prepare_ratification(
            env.store, PROJECT_ID, created.draft.draft_id, actor_id="actor-ratifier",
            event_id="prepare-composed", reason="listo", expected_revision=env.rev(),
        )
        new_release = ratify(
            env.store, PROJECT_ID, created.draft.draft_id, actor_id="actor-ratifier",
            event_id="ratify-composed", release_id="release-composed", version="1.2.0",
            changelog="composición de módulos", change_classification="minor",
            reason="ratificación humana de composición", expected_revision=env.rev(),
            confirmed_activation=True,
        )
        self.assertEqual(active_release(env.store, PROJECT_ID), new_release)
        lineage = new_release.snapshot["module_lineage"]
        self.assertEqual(lineage["view_id"], view.view_id)
        self.assertEqual(lineage["view_digest_sha256"], view.digest_sha256)
        self.assertEqual({item["module_id"] for item in lineage["modules"]},
                         {"module-core", "module-overlay"})
        self.assertEqual({item["release_id"] for item in lineage["source_releases"]},
                         {"release-core", "release-overlay"})
        # Original releases and their digests remain immutable.
        self.assertEqual(get_release(env.store, PROJECT_ID, "release-core"), core_before)
        self.assertEqual(get_release(env.store, PROJECT_ID, "release-overlay"), overlay_before)
        self.assertEqual(get_release(env.store, PROJECT_ID, "release-core").snapshot, core_snapshot)
        self.assertEqual(get_release(env.store, PROJECT_ID, "release-overlay").snapshot, overlay_snapshot)

    def test_conflict_requires_review_rejection_blocks_draft_and_cas_corruption_checked(self):
        env = ModuleEnvironment(self)
        core_manifest, overlay_manifest = env.register_manifests()
        # A suspicious CAI-09 conflict record involving both modules requires review.
        conflict = ConflictRecord(
            conflict_id="conflict-module-1", project_id=PROJECT_ID,
            revision_ids=("rev-core-1", "rev-overlay-1"),
            kind=ConflictKind.CONDITIONAL_COAPPLICATION, severity=Severity.HIGH,
            applicability="Caso sintético compartido.", witness_condition="Solicitud de finanzas.",
            uncertainty_notes="No verificada.", options=("revisar",),
            status=ConflictStatus.SUSPECTED,
        )
        env.store.commit(PROJECT_ID, EntityBatch(conflicts=(conflict,)), expected_revision=env.rev())
        policy_doc = CompositionPolicy(
            policy_id="policy-conflict", version="1.0", project_id=PROJECT_ID,
            author_id="actor-author", base=core_manifest.ref,
            overlays=(overlay_manifest.ref,), rules=(),
            scope=Scope(profiles=("general",), domains=("finance",)),
            combined_authority_ref="auth-combined",
            governance_policy_sha256=env.governance.digest_sha256,
        )
        stale_revision = env.rev()
        freeze_composition_policy(
            env.store, PROJECT_ID, policy_doc, actor_id="actor-author",
            event_id="freeze-conflict-policy", expected_revision=stale_revision,
        )
        # Stale CAS on composition does not write a view.
        from mason.constitution.modules import compose_project_modules
        with self.assertRaises(PersistenceError) as stale:
            compose_project_modules(
                env.store, PROJECT_ID, policy_doc.policy_id, actor_id="actor-author",
                event_id="compose-stale", expected_revision=stale_revision,
            )
        self.assertEqual(stale.exception.code, "STALE_REVISION")
        view = compose_project_modules(
            env.store, PROJECT_ID, policy_doc.policy_id, actor_id="actor-author",
            event_id="compose-conflict", expected_revision=env.rev(),
        )
        self.assertEqual(view.status, CompositionStatus.REQUIRES_REVIEW)
        self.assertIn(CompositionFindingCode.CONFLICT_REQUIRES_REVIEW,
                      {item.code for item in view.findings})
        # A rejection by the reviewer prevents draft creation even after approval.
        queue_module_review(
            env.store, project_id=PROJECT_ID, target_type="composition_view",
            target_id=view.view_id, task_id="reject-view", actor_id="actor-author",
            event_id="queue-reject-view", reason="revisar", expected_revision=env.rev(),
        )
        env.decide("reject-view", "actor-reviewer", "reject", "reject-view-decision")
        with self.assertRaises(PersistenceError):
            create_authorized_composition_draft(
                env.store, PROJECT_ID, view.view_id, view.digest_sha256,
                actor_id="actor-ratifier", event_id="draft-rejected", reason="rechazada",
                expected_revision=env.rev(), draft_policy_ref=make_policy("draft-rejected"),
            )

        # Corrupting an immutable module artifact payload is detected on read.
        with env.store._transaction() as connection:
            connection.execute(
                "UPDATE module_artifacts SET canonical_json=? WHERE project_id=? AND artifact_type='module_manifest' AND artifact_id=?",
                (b'{"corrupt":true}', PROJECT_ID, core_manifest.manifest_id),
            )
        with self.assertRaises(PersistenceError) as corrupt:
            get_module_manifest(env.store, PROJECT_ID, core_manifest.manifest_id)
        self.assertEqual(corrupt.exception.code, "CORRUPT_RECORD")

    def test_exception_scope_stays_in_overlay_and_source_permission_fails_closed(self):
        env = ModuleEnvironment(self, with_relation=True)
        core_manifest, overlay_manifest = env.register_manifests()
        policy_doc = CompositionPolicy(
            policy_id="policy-exception", version="1.0", project_id=PROJECT_ID,
            author_id="actor-author", base=core_manifest.ref,
            overlays=(overlay_manifest.ref,), rules=(),
            scope=Scope(profiles=("general",), domains=("finance",)),
            combined_authority_ref="auth-combined",
            governance_policy_sha256=env.governance.digest_sha256,
        )
        freeze_composition_policy(
            env.store, PROJECT_ID, policy_doc, actor_id="actor-author",
            event_id="freeze-exception", expected_revision=env.rev(),
        )
        from mason.constitution.modules import compose_project_modules
        view = compose_project_modules(
            env.store, PROJECT_ID, policy_doc.policy_id, actor_id="actor-author",
            event_id="compose-exception", expected_revision=env.rev(),
        )
        self.assertEqual(view.status, CompositionStatus.REQUIRES_REVIEW)
        self.assertIn(CompositionFindingCode.EXCEPTION_UNAUTHORIZED,
                      {item.code for item in view.findings})
        self.assertEqual(view.relations, ())

        rule = CompositionRule(
            rule_id="rule-overlay-exception", project_id=PROJECT_ID, author_id="actor-author",
            rule_kind=RuleKind.EXCEPTION_SCOPE, source_module_id="module-overlay",
            subject_revision_id="rev-overlay-1", target_revision_id="rev-core-1",
            scope=Scope(profiles=("general",), domains=("finance",)),
            authority_ref="auth-overlay-exception", rationale="Excepción limitada a finanzas.",
        )
        register_composition_rule(
            env.store, PROJECT_ID, rule, actor_id="actor-author",
            event_id="register-rule", expected_revision=env.rev(),
        )
        queue_module_review(
            env.store, project_id=PROJECT_ID, target_type="composition_rule",
            target_id=rule.rule_id, task_id="review-rule", actor_id="actor-author",
            event_id="queue-rule", reason="revisar regla de excepción", expected_revision=env.rev(),
        )
        env.decide("review-rule", "actor-reviewer", "approve", "approve-rule")
        rule_decision = "approve-rule"
        policy_with_rule = CompositionPolicy(
            policy_id="policy-exception-v2", version="1.0", project_id=PROJECT_ID,
            author_id="actor-author", base=core_manifest.ref,
            overlays=(overlay_manifest.ref,),
            rules=(CompositionRuleRef(rule_id=rule.rule_id, digest_sha256=rule.digest_sha256,
                                      review_decision_id=rule_decision),),
            scope=Scope(profiles=("general",), domains=("finance",)),
            combined_authority_ref="auth-combined",
            governance_policy_sha256=env.governance.digest_sha256,
        )
        freeze_composition_policy(
            env.store, PROJECT_ID, policy_with_rule, actor_id="actor-author",
            event_id="freeze-exception-v2", expected_revision=env.rev(),
        )
        authorised_view = compose_project_modules(
            env.store, PROJECT_ID, policy_with_rule.policy_id, actor_id="actor-author",
            event_id="compose-exception-v2", expected_revision=env.rev(),
        )
        self.assertNotIn(CompositionStatus.BLOCKED, (authorised_view.status,))
        relation = next(item for item in authorised_view.relations if item.relation_id == "rel-overlay-exception-core")
        self.assertTrue(relation.cross_module)
        self.assertEqual(relation.authorized_by_rule_id, rule.rule_id)
        self.assertEqual(relation.scope, Scope(profiles=("general",), domains=("finance",)))
        core_entry = next(item for item in authorised_view.revisions if item.revision_id == "rev-core-1")
        self.assertEqual(core_entry.module_id, "module-core")
        # A manifest declaring a denied source permission is rejected at registration.
        bad_manifest = replace(
            env.manifest(ModuleKind.CORE),
            manifest_id="manifest-bad-source",
            source_permissions=(ModuleSourcePermission(
                source_id=env.source_core.source_id, source_revision=env.source_core.source_revision,
                source_digest_sha256=__import__("mason.contracts.canonical", fromlist=["canonical_sha256"]).canonical_sha256(env.source_core.to_dict()),
                purpose="constitutional_sources", status="denied",
            ),),
        )
        state_before = env.rev()
        with self.assertRaises(PersistenceError) as denied:
            register_module_manifest(
                env.store, PROJECT_ID, bad_manifest, actor_id="actor-author",
                event_id="register-bad-source", expected_revision=state_before,
            )
        self.assertEqual(denied.exception.code, "SOURCE_NOT_AUTHORIZED")
        self.assertEqual(env.rev(), state_before)


class ModuleMigrationTests(unittest.TestCase):
    def test_migration_0019_is_versioned_idempotent_and_keeps_state_digest(self):
        self.assertGreaterEqual(CURRENT_PHYSICAL_SCHEMA_VERSION, 19)
        versions = [item.version for item in MIGRATIONS]
        self.assertIn(19, versions)
        self.assertEqual(versions, sorted(versions))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "migration.sqlite3"
            with SQLiteStore(path) as store:
                from tests.constitution.fixtures import make_project
                store.create_project(make_project())
                state = store.get_state(PROJECT_ID)
            raw = sqlite3.connect(path)
            try:
                meta = dict(raw.execute("SELECT key, value FROM store_meta").fetchall())
                tables = {row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            finally:
                raw.close()
            self.assertEqual(meta["physical_schema_version"], "19")
            self.assertEqual(meta["migration:19:name"], "modules_overlays_languages")
            self.assertIn("module_artifacts", tables)
            # Reopening is idempotent and preserves state digest when no module rows exist.
            with SQLiteStore(path) as reopened:
                self.assertEqual(reopened.get_state(PROJECT_ID), state)

    def test_missing_intermediate_migration_history_fails_closed(self):
        from unittest.mock import patch
        from mason.constitution.persistence import migrations as migration_module
        from mason.constitution.persistence.migrations import Migration
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "merged.sqlite3"
            with SQLiteStore(path) as store:
                from tests.constitution.fixtures import make_project
                store.create_project(make_project())
            intermediate = Migration(version=18, name="intermediate_cai23", statements=())
            with patch.object(migration_module, "MIGRATIONS", migration_module.MIGRATIONS + (intermediate,)):
                with self.assertRaises(PersistenceError) as ambiguous:
                    SQLiteStore(path)
            self.assertEqual(ambiguous.exception.code, "CORRUPT_STORE")
            self.assertIn("migration order is ambiguous", ambiguous.exception.message)
