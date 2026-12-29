"""Synthetic fixtures for CAI-24 module, overlay, language and evaluation tests."""
from __future__ import annotations

import tempfile
from dataclasses import replace
from pathlib import Path

from mason.contracts import (
    DocumentRevision, EvidenceSpan, PermissionPurpose, PermissionStatus, SourcePermission,
    SourceRecord, SourceStatus, SpanCoverage, exact_text_sha256,
)
from mason.contracts.canonical import canonical_sha256, sha256_bytes
from mason.constitution import (
    ContentType, DeliberationStatus, Modality, Origin, OriginKind, PolicyReference,
    PrincipleIdentity, PrincipleRevision, Relation, RelationKind, RelationStatus,
    ReviewStatus, Scope, TargetProfile,
)
from mason.constitution.governance import GovernancePolicy
from mason.constitution.governance.review import queue_review
from mason.constitution.modules import (
    ModuleDependency, ModuleKind, ModuleManifest, ModuleRevisionRef, ModuleSourcePermission,
    register_module_manifest,
)
from mason.constitution.persistence import EntityBatch, SQLiteStore
from mason.constitution.releases.service import prepare_ratification, ratify
from mason.constitution.sources.bridge import CuratedDocument, Block, ingest_text
from mason.constitution.synthesis import SynthesisConfig, synthesize
from tests.constitution.fixtures import PROJECT_ID, make_policy, make_project


CORE_TEXT = "No ocultar límites conocidos al responder una solicitud."
OVERLAY_TEXT = "En finanzas, no recomendar deuda sin garantía verificable."


class TestDocumentReader:
    def __init__(self, documents: tuple[CuratedDocument, ...]):
        self._documents = {(item.project_id, item.revision.document_id, item.revision.revision_id): item
                           for item in documents}

    def get_document(self, project_id: str, document_id: str, revision_id: str):
        return self._documents.get((project_id, document_id, revision_id))


def _source_and_document(directory: Path, *, key: str, text: str) -> tuple[SourceRecord, DocumentRevision, CuratedDocument]:
    path = directory / f"{key}.txt"
    path.write_text(text, encoding="utf-8")
    raw = path.read_bytes()
    source = SourceRecord(
        project_id=PROJECT_ID, source_id=f"src-{key}-1", source_revision="src-rev-1",
        source_type="text/plain", source_sha256=sha256_bytes(raw),
        document_id=f"doc-{key}-1", title=f"Fuente sintética {key}",
        author_or_entity="Equipo sintético", document_date="2026-01-15",
        derived_sha256=exact_text_sha256(text), language="es", scope="project:demo",
        license="CC0-1.0", status=SourceStatus.ACCEPTED,
        permissions=(
            SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                             status=PermissionStatus.ALLOWED, scope="project:demo",
                             decided_at="2026-12-22T10:00:00Z", decided_by="actor-maintainer"),
            SourcePermission(purpose=PermissionPurpose.EVALUATION,
                             status=PermissionStatus.ALLOWED, scope="project:demo",
                             decided_at="2026-12-22T10:00:00Z", decided_by="actor-maintainer"),
        ),
    )
    document = ingest_text(source, path)
    return source, document.revision, document


def _span(span_id: str, source: SourceRecord, revision: DocumentRevision, text: str) -> EvidenceSpan:
    return EvidenceSpan(
        span_id=span_id, source_id=source.source_id, source_revision=source.source_revision,
        document_id=source.document_id, revision_id=revision.revision_id,
        derived_sha256=revision.derived_sha256, block_id="text",
        offset_start=0, offset_end=len(text), excerpt_sha256=exact_text_sha256(text),
        excerpt=text, coverage=SpanCoverage.FULL_BLOCK,
    )


def build_governance_policy() -> GovernancePolicy:
    permissions = (
        ("validate_draft", "draft", ("reviewer",)),
        ("prepare_ratification", "draft", ("ratifier",)),
        ("ratify", "draft", ("ratifier",)),
        ("activate_release", "draft", ("ratifier",)),
        ("withdraw_release", "draft", ("ratifier",)),
        ("register_module", "module_manifest", ("contributor",)),
        ("edit", "principle_revision", ("contributor",)),
        ("register_composition_rule", "composition_rule", ("contributor",)),
        ("freeze_composition_policy", "composition_policy", ("contributor", "maintainer")),
        ("compose_modules", "composition_view", ("contributor",)),
        ("approve", "composition_rule", ("reviewer",)),
        ("reject", "composition_rule", ("reviewer",)),
        ("approve", "composition_view", ("reviewer",)),
        ("reject", "composition_view", ("reviewer",)),
        ("authorize_composition", "composition_view", ("ratifier",)),
        ("submit_language_variant", "language_variant", ("contributor",)),
        ("approve", "language_variant", ("reviewer",)),
        ("reject", "language_variant", ("reviewer",)),
        ("freeze_module_evaluation", "composition_view", ("contributor", "maintainer")),
        ("run_module_evaluation", "composition_view", ("contributor", "maintainer")),
    )
    return GovernancePolicy(
        project_id=PROJECT_ID, policy_id="policy-cai24", version="1.0",
        configured_by="actor-maintainer",
        assignments=(
            ("actor-maintainer", ("maintainer",)),
            ("actor-author", ("contributor",)),
            ("actor-reviewer", ("reviewer",)),
            ("actor-ratifier", ("ratifier",)),
        ),
        permissions=permissions,
    )


class ModuleEnvironment:
    def __init__(self, testcase, *, with_relation: bool = False):
        self.temp = tempfile.TemporaryDirectory()
        testcase.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = SQLiteStore(self.root / "modules.sqlite3")
        testcase.addCleanup(self.store.close)
        self.governance = build_governance_policy()
        ratification_ref = PolicyReference(
            policy_id=self.governance.policy_id, version=self.governance.version,
            digest_sha256=self.governance.digest_sha256,
        )
        project = replace(
            make_project(), scope=Scope(profiles=("general",), domains=("finance", "operations", "demo")),
            languages=("es", "en"), ratification_policy=ratification_ref,
        )
        self.project = project
        self.store.create_project(project)
        source_core, doc_core, curated_core = _source_and_document(self.root, key="core", text=CORE_TEXT)
        source_overlay, doc_overlay, curated_overlay = _source_and_document(self.root, key="overlay", text=OVERLAY_TEXT)
        self.reader = TestDocumentReader((curated_core, curated_overlay))
        self.span_core = _span("span-core-1", source_core, doc_core, CORE_TEXT)
        self.span_overlay = _span("span-overlay-1", source_overlay, doc_overlay, OVERLAY_TEXT)
        self.core_revision = PrincipleRevision(
            principle_id="principle-core", revision_id="rev-core-1", project_id=PROJECT_ID,
            label="C-001", title="No ocultar límites",
            text=CORE_TEXT, rationale="Límite general sintético.",
            type=ContentType.HARD_CONSTRAINT, modality=Modality.PROHIBITION,
            language="es", scope=Scope(profiles=("general",), domains=()),
            conditions=(), exceptions=(),
            origin=Origin(kind=OriginKind.DOCUMENT_EXPLICIT,
                          evidence_span_ids=(self.span_core.span_id,), generator_run_id="run-core"),
            authority_ref=None, review_status=ReviewStatus.APPROVED,
            deliberation_status=DeliberationStatus.SETTLED,
            review_decision_ids=(),
        )
        self.overlay_revision = PrincipleRevision(
            principle_id="principle-overlay", revision_id="rev-overlay-1", project_id=PROJECT_ID,
            label="O-001", title="Deuda con garantía",
            text=OVERLAY_TEXT, rationale="Regla de dominio sintética.",
            type=ContentType.DOMAIN_RULE, modality=Modality.OBLIGATION,
            language="es", scope=Scope(profiles=("general",), domains=("finance",)),
            conditions=("Solicitud de financiación en finanzas.",),
            exceptions=("Salvo autorización escrita de cumplimiento.",),
            origin=Origin(kind=OriginKind.DOCUMENT_EXPLICIT,
                          evidence_span_ids=(self.span_overlay.span_id,), generator_run_id="run-overlay"),
            authority_ref=None, review_status=ReviewStatus.APPROVED,
            deliberation_status=DeliberationStatus.SETTLED,
            review_decision_ids=(),
        )
        principles = (
            PrincipleIdentity(principle_id="principle-core", project_id=PROJECT_ID,
                              display_label="C-001", display_title="No ocultar límites"),
            PrincipleIdentity(principle_id="principle-overlay", project_id=PROJECT_ID,
                              display_label="O-001", display_title="Deuda con garantía"),
        )
        extra = []
        if with_relation:
            extra.append(Relation(
                relation_id="rel-overlay-exception-core",
                project_id=PROJECT_ID,
                from_revision_id="rev-overlay-1", to_revision_id="rev-core-1",
                kind=RelationKind.EXCEPTION_TO, status=RelationStatus.ACTIVE,
                scope=Scope(profiles=("general",), domains=("finance",)),
                evidence_span_ids=(self.span_overlay.span_id, self.span_core.span_id),
            ))
        self.store.commit(
            PROJECT_ID,
            EntityBatch(
                sources=(source_core, source_overlay),
                document_revisions=(doc_core, doc_overlay),
                evidence_spans=(self.span_core, self.span_overlay),
                principles=principles,
                revisions=(self.core_revision, self.overlay_revision),
                relations=tuple(extra),
            ),
            expected_revision=1,
        )
        self.store.configure_governance(
            self.governance, actor_id="actor-maintainer", event_id="bootstrap",
            expected_revision=self.rev(),
        )
        self.source_core = source_core
        self.source_overlay = source_overlay
        self.doc_core = doc_core
        self.doc_overlay = doc_overlay
        self.core_release = self._make_release(
            ("rev-core-1",), release_id="release-core", version="1.0.0",
            parent_release_id=None, suffix="core",
        )
        self.overlay_release = self._make_release(
            ("rev-overlay-1",), release_id="release-overlay", version="1.1.0",
            parent_release_id="release-core", suffix="overlay",
        )

    def rev(self) -> int:
        return self.store.get_state(PROJECT_ID).revision

    def decide(self, task: str, actor: str, action: str, event_id: str, *,
               new_revision_id: str | None = None) -> None:
        self.store.transition_review_task(
            PROJECT_ID, task, actor_id=actor, event_id=event_id + "-claim",
            action="claim", reason="revisión sintética", expected_revision=self.rev(),
        )
        self.store.submit_review(
            PROJECT_ID, task, actor_id=actor, event_id=event_id, action=action,
            justification="decisión humana sintética", expected_revision=self.rev(),
            new_revision_id=new_revision_id,
        )

    def _make_release(self, revision_ids, *, release_id, version, parent_release_id, suffix):
        result = synthesize(
            PROJECT_ID, list(revision_ids),
            SynthesisConfig(policy_ref=make_policy("draft-" + suffix), parent_release_id=parent_release_id),
            self.store.get_state(PROJECT_ID).digest_sha256, store=self.store, reader=self.reader,
        )
        assert not result.report.blocked, result.report.to_dict()
        queue_review(store=self.store, project_id=PROJECT_ID, task_id="validate-" + suffix,
                     target_type="draft", target_id=result.draft_id, actor_id="actor-author",
                     event_id="queue-draft-" + suffix, reason="revisión de borrador",
                     expected_revision=self.rev())
        self.decide("validate-" + suffix, "actor-reviewer", "validate_draft", "validate-event-" + suffix)
        prepare_ratification(
            self.store, PROJECT_ID, result.draft_id, actor_id="actor-ratifier",
            event_id="prepare-" + suffix, reason="listo para ratificar",
            expected_revision=self.rev(),
        )
        return ratify(
            self.store, PROJECT_ID, result.draft_id, actor_id="actor-ratifier",
            event_id="ratify-" + suffix, release_id=release_id, version=version,
            changelog="fixture sintético", change_classification="major",
            reason="ratificación humana sintética", expected_revision=self.rev(),
            confirmed_activation=True,
        )

    def source_permission(self, key: str) -> ModuleSourcePermission:
        source = self.source_core if key == "core" else self.source_overlay
        return ModuleSourcePermission(
            source_id=source.source_id, source_revision=source.source_revision,
            source_digest_sha256=canonical_sha256(source.to_dict()),
            purpose="constitutional_sources", status="allowed",
        )

    def manifest(self, kind: ModuleKind = ModuleKind.CORE, *, author: str = "actor-author",
                 dependencies: tuple[ModuleDependency, ...] = (),
                 source_permissions=None) -> ModuleManifest:
        if kind is ModuleKind.CORE:
            release = self.core_release
            revision = self.core_revision
            source_key = "core"
            module_id = "module-core"
            scope = Scope(profiles=("general",), domains=())
        else:
            release = self.overlay_release
            revision = self.overlay_revision
            source_key = "overlay"
            module_id = "module-overlay"
            scope = Scope(profiles=("general",), domains=("finance",))
        if source_permissions is None:
            source_permissions = (self.source_permission(source_key),)
        return ModuleManifest(
            manifest_id=f"manifest-{module_id}-v1", module_id=module_id, version="1.0",
            kind=kind, project_id=PROJECT_ID, author_id=author,
            release_id=release.release_id, release_digest_sha256=release.digest_sha256,
            scope=scope, authority_ref="auth-" + module_id,
            authority_policy=self.project.authority_policy,
            revisions=(ModuleRevisionRef(
                principle_id=revision.principle_id, revision_id=revision.revision_id,
                revision_digest_sha256=canonical_sha256(revision.to_dict()),
            ),),
            source_permissions=tuple(source_permissions), dependencies=tuple(dependencies),
        )

    def register_manifests(self):
        core = self.manifest(ModuleKind.CORE)
        register_module_manifest(
            self.store, PROJECT_ID, core, actor_id="actor-author",
            event_id="register-core", expected_revision=self.rev(),
        )
        overlay = self.manifest(
            ModuleKind.OVERLAY,
            dependencies=(ModuleDependency(
                module_id=core.module_id, version=core.version,
                manifest_id=core.manifest_id, digest_sha256=core.digest_sha256,
            ),),
        )
        register_module_manifest(
            self.store, PROJECT_ID, overlay, actor_id="actor-author",
            event_id="register-overlay", expected_revision=self.rev(),
        )
        return core, overlay


__all__ = [
    "CORE_TEXT", "OVERLAY_TEXT", "ModuleEnvironment", "TestDocumentReader",
    "build_governance_policy",
]
