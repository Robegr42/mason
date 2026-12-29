"""Governed module manifest, composition, language and draft linkage service (CAI-24)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from mason.contracts import PermissionPurpose, PermissionStatus, SourceStatus
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes

from ..core.fields import require_id, require_hash, require_text
from ..core.models import (
    DecisionAction,
    DecisionTargetType,
    DraftStatus,
    PolicyReference,
    ReviewStatus,
)
from ..core.validation import ConstitutionSnapshot
from ..governance.review import queue_review
from ..persistence.errors import PersistenceError, PersistenceErrorCode
from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
from ..releases.service import active_release, get_release, list_release_events
from ..synthesis.service import SynthesisResult, synthesize
from ..synthesis.models import SynthesisConfig
from .composition import ConflictSignal, build_view_snapshot, compose_view
from .language import LanguageProjectionError, LanguageProjectionResult, project_language_snapshot
from .models import (
    CompositionDraftLink,
    CompositionPolicy,
    CompositionRule,
    CompositionRuleRef,
    CompositionStatus,
    CompositionView,
    LanguageEquivalence,
    LanguageSelectionPolicy,
    LanguageVariant,
    ModuleKind,
    ModuleManifest,
    ModuleRef,
    ModuleRevisionRef,
    ModuleSourcePermission,
)


MODULE_TARGET_TYPES = frozenset({
    "module_manifest", "composition_policy", "composition_rule",
    "composition_view", "language_variant",
})


def _deny(message: str, code: str = "GOVERNANCE_DENIED") -> None:
    raise PersistenceError(code, message)


def _parse_event_row(row) -> dict[str, object]:
    raw = bytes(row["canonical_json"])
    if sha256_bytes(raw) != row["digest_sha256"]:
        _deny("governance event digest mismatch", "CORRUPT_RECORD")
    value = parse_json_object(raw)
    if canonical_json_bytes(value) != raw:
        _deny("governance event is not canonical", "CORRUPT_RECORD")
    return value


def _decision_row(connection, project_id: str, event_id: str):
    spec = _SPECS_BY_APPEND_ATTR["decisions"]
    row = connection.execute(
        "SELECT * FROM review_decisions WHERE project_id=? AND event_id=?",
        (project_id, event_id),
    ).fetchone()
    if row is None:
        return None
    raw = bytes(row["canonical_json"])
    if sha256_bytes(raw) != row["digest_sha256"]:
        _deny("review decision digest mismatch", "CORRUPT_RECORD")
    from ..core.models import ReviewDecision
    from ..core.serialization import load_from_json
    try:
        decision = load_from_json(ReviewDecision, raw)
    except Exception as exc:
        raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, "invalid review decision") from exc
    if decision.project_id != project_id or decision.event_id != event_id:
        _deny("review decision identity mismatch", "CORRUPT_RECORD")
    return decision


def _latest_module_review(connection, project_id: str, target_type: str, target_id: str,
                          digest: str, *, actions: Iterable[str]) -> tuple[dict[str, object], object] | None:
    wanted = set(actions)
    rows = connection.execute(
        "SELECT * FROM governance_events WHERE project_id=? AND event_type='decided' ORDER BY sequence DESC",
        (project_id,),
    ).fetchall()
    for row in rows:
        event = _parse_event_row(row)
        details = event.get("details", {})
        if (details.get("module_target_type") != target_type
                or details.get("module_target_id") != target_id
                or details.get("target_digest") != digest
                or details.get("action") not in wanted):
            continue
        decision_id = details.get("decision_id")
        if type(decision_id) is not str:
            _deny("module review event lacks decision id", "CORRUPT_RECORD")
        decision = _decision_row(connection, project_id, decision_id)
        if decision is None:
            _deny("module review decision is missing", "CORRUPT_RECORD")
        expected_action = {"approve": DecisionAction.APPROVE, "reject": DecisionAction.REJECT,
                           "authorize_composition": DecisionAction.AUTHORIZE_COMPOSITION}[details["action"]]
        if (decision.target_type.value != target_type or decision.target_id != target_id
                or decision.action is not expected_action):
            _deny("module review decision targets another object", "CORRUPT_RECORD")
        return details, decision
    return None


def _require_module_review(connection, store, project_id: str, target_type: str, target_id: str,
                           digest: str, *, action: str = "approve") -> str:
    policy = store._gov_policy(connection, project_id)
    lookup_actions = ("approve", "reject") if action == "approve" else (action,)
    latest = _latest_module_review(connection, project_id, target_type, target_id, digest,
                                   actions=lookup_actions)
    if latest is None:
        _deny(f"{target_type} lacks current human {action} decision")
    details, decision = latest
    if details.get("policy_digest") != policy.digest_sha256:
        _deny("module review was made under a different governance policy", "STALE_REVISION")
    if action == "approve" and details.get("action") != "approve":
        _deny("latest module review rejected the artifact")
    if action == "authorize_composition" and details.get("action") != "authorize_composition":
        _deny("module composition authority was not granted")
    if decision.policy_ref is None or decision.policy_ref.digest_sha256 != policy.digest_sha256:
        _deny("module review policy reference differs", "STALE_REVISION")
    return decision.event_id


def queue_module_review(store, *, project_id: str, target_type: str, target_id: str,
                        task_id: str, actor_id: str, event_id: str, reason: str,
                        expected_revision: int, options: tuple[str, ...] = ()):
    if target_type not in MODULE_TARGET_TYPES:
        raise ValueError("unsupported module review target type")
    return queue_review(store=store, project_id=project_id, task_id=task_id,
                        target_type=target_type, target_id=target_id, actor_id=actor_id,
                        event_id=event_id, reason=reason, expected_revision=expected_revision,
                        options=options)


def _release_snapshot_entries(release) -> dict[str, dict[str, object]]:
    return {
        entry["revision_id"]: entry
        for section in release.snapshot["composition"]["sections"]
        for entry in section["entries"]
        if entry.get("basis") == "approved_revision"
    }


def _release_sources(release) -> dict[tuple[str, str], dict[str, object]]:
    return {
        (item["source_id"], item["source_revision"]): item
        for item in release.snapshot.get("sources", [])
    }


def _validate_manifest_against_release(store, connection, project_id: str, manifest: ModuleManifest) -> None:
    release = get_release(store, project_id, manifest.release_id)
    if release.digest_sha256 != manifest.release_digest_sha256:
        _deny("module manifest source release digest differs", "STALE_REVISION")
    if any(event.get("release_id") == manifest.release_id and event.get("event_type") == "withdrawn"
           for event in list_release_events(store, project_id)):
        _deny("module manifest source release was withdrawn", "RELEASE_STALE")
    entries = _release_snapshot_entries(release)
    expected_sources: set[tuple[str, str, str]] = set()
    for ref in manifest.revisions:
        entry = entries.get(ref.revision_id)
        if (entry is None or entry.get("principle_id") != ref.principle_id
                or entry.get("revision_digest_sha256") != ref.revision_digest_sha256):
            _deny("module revision is not in the exact source release", "REFERENCE_MISMATCH")
        for source in entry.get("source_refs", []):
            expected_sources.add((source["source_id"], source["source_revision"], source["source_digest_sha256"]))
    declared_allowed = {
        (item.source_id, item.source_revision, item.source_digest_sha256)
        for item in manifest.source_permissions
        if item.purpose == "constitutional_sources" and item.status == "allowed"
    }
    if not expected_sources <= declared_allowed:
        _deny("module manifest omits an allowed constitutional source permission", "SOURCE_NOT_AUTHORIZED")
    sources = _release_sources(release)
    for item in manifest.source_permissions:
        key = (item.source_id, item.source_revision)
        declared = sources.get(key)
        if declared is None or canonical_sha256(declared) != item.source_digest_sha256:
            _deny("module manifest source does not match the source release", "REFERENCE_MISMATCH")
        if item.purpose != "constitutional_sources" or item.status != "allowed":
            _deny("module manifest declares an unusable source permission", "SOURCE_NOT_AUTHORIZED")
        stored = store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["sources"], project_id)
        versions = [source for source in stored if source.source_id == item.source_id]
        if not versions or any(
            version.status is not SourceStatus.ACCEPTED
            or not any(
                permission.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES
                and permission.status is PermissionStatus.ALLOWED
                for permission in version.permissions
            )
            for version in versions
        ):
            _deny("module source lacks current constitutional permission", "SOURCE_NOT_AUTHORIZED")
    # The manifest package is validated against the exact current project too.
    current_revisions = {
        item.revision_id: item
        for item in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id)
    }
    parents = {item.parent_revision_id for item in current_revisions.values() if item.parent_revision_id}
    for ref in manifest.revisions:
        revision = current_revisions.get(ref.revision_id)
        if (revision is None or ref.revision_id in parents
                or revision.review_status is not ReviewStatus.APPROVED
                or canonical_sha256(revision.to_dict()) != ref.revision_digest_sha256):
            _deny("module revision is stale or not approved", "STALE_REVISION")


def register_module_manifest(store, project_id: str, manifest: ModuleManifest, *,
                             actor_id: str, event_id: str, expected_revision: int,
                             expected_digest: str | None = None) -> ModuleManifest:
    require_id(project_id, "project_id")
    require_id(actor_id, "actor_id")
    require_id(event_id, "event_id")
    if not isinstance(manifest, ModuleManifest):
        raise ValueError("manifest must be ModuleManifest")
    if manifest.project_id != project_id:
        raise PersistenceError(PersistenceErrorCode.PROJECT_MISMATCH, "manifest belongs to another project")
    if manifest.author_id != actor_id:
        raise ValueError("manifest author must match actor_id")
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, "register_module", "module_manifest"):
            _deny("actor cannot register module manifests")
        project = store._decode_project(row)
        if project.authority_policy != manifest.authority_policy:
            _deny("manifest authority policy differs from project policy", "AUTHORITY_UNVERIFIED")
        _validate_manifest_against_release(store, connection, project_id, manifest)
        existing = connection.execute(
            "SELECT 1 FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
            (project_id, "module_manifest", manifest.manifest_id),
        ).fetchone()
        if existing is not None:
            _deny("module manifest already exists", "DUPLICATE_ENTITY")
        store._insert_module_artifact(
            connection, project_id, "module_manifest", manifest.manifest_id, manifest,
            subject_id=manifest.module_id,
        )
        store._gov_event(connection, project_id, event_id, None, actor_id,
                         "module_manifest_registered", {
                             "artifact_id": manifest.manifest_id,
                             "digest_sha256": manifest.digest_sha256,
                             "module_id": manifest.module_id,
                             "release_id": manifest.release_id,
                             "policy_digest": policy.digest_sha256,
                         })
        store._gov_bump(connection, row)
    return manifest


def register_composition_rule(store, project_id: str, rule: CompositionRule, *,
                              actor_id: str, event_id: str, expected_revision: int,
                              expected_digest: str | None = None) -> CompositionRule:
    require_id(project_id, "project_id")
    require_id(actor_id, "actor_id")
    require_id(event_id, "event_id")
    if not isinstance(rule, CompositionRule):
        raise ValueError("rule must be CompositionRule")
    if rule.project_id != project_id:
        raise PersistenceError(PersistenceErrorCode.PROJECT_MISMATCH, "rule belongs to another project")
    if rule.author_id != actor_id:
        raise ValueError("rule author must match actor_id")
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, "register_composition_rule", "composition_rule"):
            _deny("actor cannot register composition rules")
        revisions = {item.revision_id: item for item in
                     store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id)}
        parents = {item.parent_revision_id for item in revisions.values() if item.parent_revision_id}
        for rid in (rule.subject_revision_id, rule.target_revision_id):
            revision = revisions.get(rid)
            if revision is None or rid in parents or revision.review_status is not ReviewStatus.APPROVED:
                _deny("rule references an unavailable or historical revision", "REFERENCE_MISMATCH")
        existing = connection.execute(
            "SELECT 1 FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
            (project_id, "composition_rule", rule.rule_id),
        ).fetchone()
        if existing is not None:
            _deny("composition rule already exists", "DUPLICATE_ENTITY")
        store._insert_module_artifact(
            connection, project_id, "composition_rule", rule.rule_id, rule,
            subject_id=rule.source_module_id,
        )
        store._gov_event(connection, project_id, event_id, None, actor_id,
                         "composition_rule_registered", {
                             "artifact_id": rule.rule_id,
                             "digest_sha256": rule.digest_sha256,
                             "rule_kind": rule.rule_kind.value,
                             "policy_digest": policy.digest_sha256,
                         })
        store._gov_bump(connection, row)
    return rule


def freeze_composition_policy(store, project_id: str, policy_doc: CompositionPolicy, *,
                              actor_id: str, event_id: str, expected_revision: int,
                              expected_digest: str | None = None) -> CompositionPolicy:
    require_id(project_id, "project_id")
    require_id(actor_id, "actor_id")
    require_id(event_id, "event_id")
    if not isinstance(policy_doc, CompositionPolicy):
        raise ValueError("policy_doc must be CompositionPolicy")
    if policy_doc.project_id != project_id:
        raise PersistenceError(PersistenceErrorCode.PROJECT_MISMATCH, "composition policy belongs to another project")
    if policy_doc.author_id != actor_id:
        raise ValueError("policy author must match actor_id")
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, "freeze_composition_policy", "composition_policy"):
            _deny("actor cannot freeze composition policy")
        if policy_doc.governance_policy_sha256 != policy.digest_sha256:
            _deny("composition policy was built against another governance policy", "STALE_REVISION")
        base = store._module_get_connection(connection, project_id, "module_manifest", policy_doc.base.manifest_id)
        if (base.module_id, base.version, base.digest_sha256) != (
            policy_doc.base.module_id, policy_doc.base.version, policy_doc.base.digest_sha256
        ) or base.kind is not ModuleKind.CORE:
            _deny("composition policy base manifest differs", "REFERENCE_MISMATCH")
        for ref in policy_doc.overlays:
            manifest = store._module_get_connection(connection, project_id, "module_manifest", ref.manifest_id)
            if (manifest.module_id, manifest.version, manifest.digest_sha256) != (
                ref.module_id, ref.version, ref.digest_sha256
            ) or manifest.kind is not ModuleKind.OVERLAY:
                _deny("composition policy overlay manifest differs", "REFERENCE_MISMATCH")
        for rule_ref in policy_doc.rules:
            rule = store._module_get_connection(connection, project_id, "composition_rule", rule_ref.rule_id)
            if rule.digest_sha256 != rule_ref.digest_sha256:
                _deny("composition rule digest differs", "REFERENCE_MISMATCH")
            decision_id = _require_module_review(
                connection, store, project_id, "composition_rule", rule.rule_id,
                rule.digest_sha256, action="approve",
            )
            if decision_id != rule_ref.review_decision_id:
                _deny("composition rule decision differs from the frozen reference", "STALE_REVISION")
        existing = connection.execute(
            "SELECT 1 FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
            (project_id, "composition_policy", policy_doc.policy_id),
        ).fetchone()
        if existing is not None:
            _deny("composition policy already exists", "DUPLICATE_ENTITY")
        store._insert_module_artifact(
            connection, project_id, "composition_policy", policy_doc.policy_id, policy_doc,
            subject_id=policy_doc.base.manifest_id,
        )
        store._gov_event(connection, project_id, event_id, None, actor_id,
                         "composition_policy_frozen", {
                             "artifact_id": policy_doc.policy_id,
                             "digest_sha256": policy_doc.digest_sha256,
                             "policy_digest": policy.digest_sha256,
                         })
        store._gov_bump(connection, row)
    return policy_doc


def _governance_event(connection, project_id: str, event_id: str) -> None:
    # Read-only verification of release events for composition freshness.
    rows = connection.execute(
        "SELECT canonical_json,digest_sha256 FROM release_events WHERE project_id=?",
        (project_id,),
    ).fetchall()
    for row in rows:
        raw = bytes(row["canonical_json"])
        if sha256_bytes(raw) != row["digest_sha256"]:
            _deny("release event digest mismatch", "CORRUPT_RECORD")
        if canonical_json_bytes(parse_json_object(raw)) != raw:
            _deny("release event is not canonical", "CORRUPT_RECORD")


def _load_composition_inputs(store, connection, project_id: str, policy_doc: CompositionPolicy):
    refs = [policy_doc.base, *policy_doc.overlays]
    manifests = []
    rules = []
    release_state = {}
    revisions = {item.revision_id: item for item in
                 store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id)}
    parents = {item.parent_revision_id for item in revisions.values() if item.parent_revision_id}
    current_revisions = {
        rid: revision for rid, revision in revisions.items()
        if rid not in parents and revision.review_status is ReviewStatus.APPROVED
    }
    all_sources = store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["sources"], project_id)
    _governance_event(connection, project_id, "verify")
    withdrawn = {
        row["release_id"] for row in connection.execute(
            "SELECT canonical_json,digest_sha256 FROM release_events WHERE project_id=?",
            (project_id,),
        ).fetchall()
        if parse_json_object(bytes(row["canonical_json"])).get("event_type") == "withdrawn"
    }
    for ref in refs:
        manifest = store._module_get_connection(connection, project_id, "module_manifest", ref.manifest_id)
        if (manifest.module_id, manifest.version, manifest.digest_sha256) != (
            ref.module_id, ref.version, ref.digest_sha256
        ):
            _deny("manifest differs from frozen composition policy", "STALE_REVISION")
        manifests.append(manifest)
        release_row = connection.execute(
            "SELECT digest_sha256 FROM constitution_releases WHERE project_id=? AND release_id=?",
            (project_id, manifest.release_id),
        ).fetchone()
        source_ok = True
        for permission in manifest.source_permissions:
            versions = [s for s in all_sources if s.source_id == permission.source_id]
            if not versions or any(
                s.status is not SourceStatus.ACCEPTED
                or not any(
                    p.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES
                    and p.status is PermissionStatus.ALLOWED
                    for p in s.permissions
                )
                for s in versions
            ):
                source_ok = False
        release_state[manifest.manifest_id] = {
            "withdrawn": (release_row is None or manifest.release_id in withdrawn
                          or release_row["digest_sha256"] != manifest.release_digest_sha256),
            "sources_authorized": source_ok,
        }
    for rule_ref in policy_doc.rules:
        rule = store._module_get_connection(connection, project_id, "composition_rule", rule_ref.rule_id)
        if rule.digest_sha256 != rule_ref.digest_sha256:
            _deny("composition rule changed after policy freeze", "STALE_REVISION")
        rules.append(rule)
    relations = store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["relations"], project_id)
    conflicts = store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["conflicts"], project_id)
    signals = [
        ConflictSignal(conflict_id=item.conflict_id, revision_ids=tuple(item.revision_ids),
                       status=item.status.value, severity=item.severity.value)
        for item in conflicts
    ]
    known = {signal.conflict_id for signal in signals}
    for run in store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["conflict_runs"], project_id):
        for analysis in run.analyses:
            if analysis.conflict_id in known or analysis.compatibility != "possible_conflict":
                continue
            signals.append(ConflictSignal(conflict_id=analysis.conflict_id,
                                          revision_ids=tuple(analysis.revision_ids),
                                          status="suspected", severity=analysis.severity.value))
    return manifests, rules, current_revisions, relations, signals, release_state


def compose_project_modules(store, project_id: str, policy_id: str, *,
                            actor_id: str, event_id: str, expected_revision: int,
                            expected_digest: str | None = None) -> CompositionView:
    require_id(project_id, "project_id")
    require_id(policy_id, "policy_id")
    require_id(actor_id, "actor_id")
    require_id(event_id, "event_id")
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        governance = store._gov_policy(connection, project_id)
        if not governance.permits(actor_id, "compose_modules", "composition_view"):
            _deny("actor cannot compose module views")
        policy_doc = store._module_get_connection(connection, project_id, "composition_policy", policy_id)
        if not isinstance(policy_doc, CompositionPolicy):
            _deny("composition policy artifact is invalid", "CORRUPT_RECORD")
        if policy_doc.governance_policy_sha256 != governance.digest_sha256:
            _deny("governance policy changed after composition policy freeze", "STALE_REVISION")
        manifests, rules, current_revisions, relations, signals, release_state = _load_composition_inputs(
            store, connection, project_id, policy_doc
        )
        view = compose_view(
            project_id=project_id, author_id=actor_id, policy=policy_doc,
            manifests=tuple(manifests), rules=tuple(rules),
            current_revisions=current_revisions, source_relations=tuple(relations),
            conflict_signals=tuple(signals), release_state=release_state,
        )
        existing = connection.execute(
            "SELECT * FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
            (project_id, "composition_view", view.view_id),
        ).fetchone()
        if existing is not None:
            stored = store._decode_module_row(connection, project_id, "composition_view", existing)
            if stored.digest_sha256 != view.digest_sha256:
                _deny("composition view id collision with different content", "DUPLICATE_ENTITY")
            return stored
        store._insert_module_artifact(
            connection, project_id, "composition_view", view.view_id, view,
            subject_id=policy_doc.policy_id,
        )
        store._gov_event(connection, project_id, event_id, None, actor_id,
                         "composition_view_created", {
                             "view_id": view.view_id,
                             "digest_sha256": view.digest_sha256,
                             "status": view.status.value,
                             "policy_digest": policy_doc.digest_sha256,
                             "governance_policy_digest": governance.digest_sha256,
                         })
        store._gov_bump(connection, row)
    return view


def get_module_manifest(store, project_id: str, manifest_id: str) -> ModuleManifest:
    return store.get_module_artifact(project_id, "module_manifest", manifest_id)


def get_composition_policy(store, project_id: str, policy_id: str) -> CompositionPolicy:
    return store.get_module_artifact(project_id, "composition_policy", policy_id)


def get_composition_rule(store, project_id: str, rule_id: str) -> CompositionRule:
    return store.get_module_artifact(project_id, "composition_rule", rule_id)


def get_composition_view(store, project_id: str, view_id: str) -> CompositionView:
    return store.get_module_artifact(project_id, "composition_view", view_id)


def list_module_manifests(store, project_id: str) -> tuple[ModuleManifest, ...]:
    return store.list_module_artifacts(project_id, artifact_type="module_manifest")


def list_composition_views(store, project_id: str) -> tuple[CompositionView, ...]:
    return store.list_module_artifacts(project_id, artifact_type="composition_view")


def require_current_composition_view(store, connection, project_id: str, view: CompositionView) -> None:
    policy = store._gov_policy(connection, project_id)
    if (view.status is CompositionStatus.BLOCKED
            or view.governance_policy_sha256 != policy.digest_sha256):
        _deny("composition view is blocked or its governance policy changed", "STALE_REVISION")
    policy_doc = store._module_get_connection(connection, project_id, "composition_policy", view.policy_id)
    if not isinstance(policy_doc, CompositionPolicy) or policy_doc.digest_sha256 != view.policy_digest_sha256:
        _deny("composition policy changed", "STALE_REVISION")
    for composed in view.modules:
        manifest = store._module_get_connection(connection, project_id, "module_manifest", composed.manifest_id)
        if manifest.digest_sha256 != composed.manifest_digest_sha256:
            _deny("composition module manifest changed", "STALE_REVISION")
        release = get_release(store, project_id, manifest.release_id)
        if release.digest_sha256 != manifest.release_digest_sha256:
            _deny("composition source release changed", "STALE_REVISION")
        if any(event.get("release_id") == manifest.release_id and event.get("event_type") == "withdrawn"
               for event in list_release_events(store, project_id)):
            _deny("composition source release was withdrawn", "STALE_REVISION")
    revisions = {item.revision_id: item for item in
                 store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id)}
    parents = {item.parent_revision_id for item in revisions.values() if item.parent_revision_id}
    for mapping in view.revisions:
        revision = revisions.get(mapping.revision_id)
        if (revision is None or mapping.revision_id in parents
                or revision.review_status is not ReviewStatus.APPROVED
                or canonical_sha256(revision.to_dict()) != mapping.revision_digest_sha256):
            _deny("composition revision changed or became historical", "STALE_REVISION")


@dataclass(frozen=True, slots=True)
class CompositionDraftResult:
    draft: object
    composition: object
    report: object
    view: CompositionView
    link: CompositionDraftLink
    state: object


def create_authorized_composition_draft(
    store,
    project_id: str,
    view_id: str,
    view_digest_sha256: str,
    *,
    actor_id: str,
    event_id: str,
    reason: str,
    expected_revision: int,
    draft_policy_ref: PolicyReference,
    expected_digest: str | None = None,
    reader=None,
) -> CompositionDraftResult:
    for name, value in (("project_id", project_id), ("view_id", view_id), ("actor_id", actor_id), ("event_id", event_id)):
        require_id(value, name)
    require_hash(view_digest_sha256, "view_digest_sha256")
    require_text(reason, "reason", max_length=5000)
    if not isinstance(draft_policy_ref, PolicyReference):
        raise ValueError("draft_policy_ref must be PolicyReference")
    # Read and verify current view + both explicit human decisions before synthesis.
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, "authorize_composition", "composition_view"):
            _deny("actor cannot create an authorized composition draft")
        view = store._module_get_connection(connection, project_id, "composition_view", view_id)
        if not isinstance(view, CompositionView) or view.digest_sha256 != view_digest_sha256:
            _deny("composition view digest differs", "REFERENCE_MISMATCH")
        require_current_composition_view(store, connection, project_id, view)
        approve_id = _require_module_review(connection, store, project_id, "composition_view", view_id,
                                            view_digest_sha256, action="approve")
        authorize_id = _require_module_review(connection, store, project_id, "composition_view", view_id,
                                              view_digest_sha256, action="authorize_composition")
        active = connection.execute(
            "SELECT release_id FROM active_releases WHERE project_id=?",
            (project_id,),
        ).fetchone()
        parent_release_id = active["release_id"] if active else None
        state = store._state_from_row(connection, store, store._require_project_row(connection, project_id))
        if state.revision != expected_revision or (expected_digest is not None and state.digest_sha256 != expected_digest):
            _deny("project state changed before composition draft", "STALE_REVISION")
    revision_ids = sorted(item.revision_id for item in view.revisions)
    config = SynthesisConfig(policy_ref=draft_policy_ref, parent_release_id=parent_release_id)
    result: SynthesisResult = synthesize(
        project_id, revision_ids, config, state.digest_sha256, store=store,
        expected_revision=state.revision, reader=reader,
    )
    expected_manifest = sorted((item.principle_id, item.revision_id) for item in view.revisions)
    actual_manifest = sorted((item.principle_id, item.revision_id) for item in result.draft.manifest)
    if result.report.blocked or actual_manifest != expected_manifest:
        raise PersistenceError("COMPOSITION_BLOCKED",
                               "authorized composition draft is blocked or differs from the reviewed view")
    module_refs = tuple(
        (module.module_id, module.version, module.manifest_id, module.kind.value,
         module.manifest_digest_sha256)
        for module in view.modules
    )
    link = CompositionDraftLink(
        link_id="draft-link-" + canonical_sha256({"project_id": project_id, "draft_id": result.draft_id})[:24],
        project_id=project_id, author_id=actor_id, draft_id=result.draft_id,
        draft_content_sha256=result.report.draft_content_sha256,
        composition_id=result.composition.composition_id,
        composition_digest_sha256=result.composition.digest_sha256,
        view_id=view.view_id, view_digest_sha256=view.digest_sha256,
        policy_id=view.policy_id, policy_digest_sha256=view.policy_digest_sha256,
        governance_policy_sha256=view.governance_policy_sha256,
        review_decision_ids=(approve_id, authorize_id),
        module_refs=module_refs, source_release_refs=view.source_release_refs,
    )
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, result.state.revision, result.state.digest_sha256)
        policy = store._gov_policy(connection, project_id)
        if policy.digest_sha256 != view.governance_policy_sha256:
            _deny("governance policy changed before draft linkage", "STALE_REVISION")
        existing = connection.execute(
            "SELECT 1 FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
            (project_id, "composition_draft_link", link.link_id),
        ).fetchone()
        if existing is not None:
            _deny("composition draft link already exists", "DUPLICATE_ENTITY")
        store._insert_module_artifact(
            connection, project_id, "composition_draft_link", link.link_id, link,
            subject_id=result.draft_id,
        )
        store._gov_event(connection, project_id, event_id, None, actor_id,
                         "composition_draft_linked", {
                             "draft_id": result.draft_id,
                             "view_id": view.view_id,
                             "view_digest_sha256": view.digest_sha256,
                             "reason": reason,
                             "policy_digest": policy.digest_sha256,
                             "review_decision_ids": [approve_id, authorize_id],
                         })
        new_state = store._gov_bump(connection, row)
    return CompositionDraftResult(
        draft=result.draft, composition=result.composition, report=result.report,
        view=view, link=link, state=new_state,
    )


def get_composition_draft_link(store, project_id: str, draft_id: str) -> CompositionDraftLink | None:
    with store._read_transaction() as connection:
        return store._module_draft_link(connection, project_id, draft_id)


# ----------------------------------------------------------------------
# Language variants
# ----------------------------------------------------------------------

def register_language_variant(store, project_id: str, variant: LanguageVariant, *,
                              actor_id: str, event_id: str, expected_revision: int,
                              expected_digest: str | None = None) -> LanguageVariant:
    require_id(project_id, "project_id")
    require_id(actor_id, "actor_id")
    require_id(event_id, "event_id")
    if not isinstance(variant, LanguageVariant):
        raise ValueError("variant must be LanguageVariant")
    if variant.project_id != project_id:
        raise PersistenceError(PersistenceErrorCode.PROJECT_MISMATCH, "variant belongs to another project")
    if variant.author_id != actor_id:
        raise ValueError("variant author must match actor_id")
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, "submit_language_variant", "language_variant"):
            _deny("actor cannot register language variants")
        revisions = {item.revision_id: item for item in
                     store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id)}
        revisions_all = list(revisions.values())
        parents = {item.parent_revision_id for item in revisions_all if item.parent_revision_id}
        source = revisions.get(variant.source_revision_id)
        if (source is None or source.principle_id != variant.principle_id
                or source.project_id != project_id
                or source.review_status is not ReviewStatus.APPROVED
                or canonical_sha256(source.to_dict()) != variant.source_revision_digest_sha256
                or variant.source_revision_id in parents):
            _deny("language variant source revision is stale or not approved", "STALE_REVISION")
        existing = connection.execute(
            "SELECT 1 FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
            (project_id, "language_variant", variant.variant_id),
        ).fetchone()
        if existing is not None:
            _deny("language variant already exists", "DUPLICATE_ENTITY")
        store._insert_module_artifact(
            connection, project_id, "language_variant", variant.variant_id, variant,
            subject_id=variant.source_revision_id,
        )
        store._gov_event(connection, project_id, event_id, None, actor_id,
                         "language_variant_registered", {
                             "variant_id": variant.variant_id,
                             "digest_sha256": variant.digest_sha256,
                             "language": variant.language,
                             "equivalence": variant.equivalence.value,
                             "policy_digest": policy.digest_sha256,
                         })
        store._gov_bump(connection, row)
    return variant


def get_language_variant(store, project_id: str, variant_id: str) -> LanguageVariant:
    return store.get_module_artifact(project_id, "language_variant", variant_id)


def list_language_variants(store, project_id: str, *, revision_id: str | None = None,
                           language: str | None = None) -> tuple[LanguageVariant, ...]:
    variants = store.list_module_artifacts(project_id, artifact_type="language_variant",
                                           subject_id=revision_id)
    return tuple(
        item for item in variants
        if isinstance(item, LanguageVariant)
        and (language is None or item.language.casefold() == language.casefold())
    )


def approved_language_variant_ids(store, project_id: str) -> set[str]:
    """Return variants currently approved by the current governance policy."""
    approved: set[str] = set()
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        policy = store._gov_policy(connection, project_id)
        rows = connection.execute(
            "SELECT * FROM module_artifacts WHERE project_id=? AND artifact_type='language_variant'",
            (project_id,),
        ).fetchall()
        for row in rows:
            variant = store._decode_module_row(connection, project_id, "language_variant", row)
            latest = _latest_module_review(connection, project_id, "language_variant",
                                           variant.variant_id, variant.digest_sha256,
                                           actions=("approve", "reject"))
            if latest is None:
                continue
            details, decision = latest
            if (details.get("action") == "approve"
                    and details.get("policy_digest") == policy.digest_sha256
                    and decision.policy_ref is not None
                    and decision.policy_ref.digest_sha256 == policy.digest_sha256):
                approved.add(variant.variant_id)
    return approved


def _current_variant_artifacts(store, connection, project_id: str) -> tuple[LanguageVariant, ...]:
    revisions = {item.revision_id: item for item in
                 store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id)}
    parents = {item.parent_revision_id for item in revisions.values() if item.parent_revision_id}
    rows = connection.execute(
        "SELECT * FROM module_artifacts WHERE project_id=? AND artifact_type='language_variant' ORDER BY sequence",
        (project_id,),
    ).fetchall()
    current = []
    for row in rows:
        variant = store._decode_module_row(connection, project_id, "language_variant", row)
        source = revisions.get(variant.source_revision_id)
        if (source is not None and source.review_status is ReviewStatus.APPROVED
                and variant.source_revision_id not in parents
                and canonical_sha256(source.to_dict()) == variant.source_revision_digest_sha256):
            current.append(variant)
    return tuple(current)


def project_composition_view_language(
    store,
    project_id: str,
    view_id: str,
    policy: LanguageSelectionPolicy,
    *,
    module_ids: Iterable[str] | None = None,
) -> LanguageProjectionResult:
    """Build a projected composition snapshot for compilation/evaluation.

    Missing variants follow the explicit policy: fail closed, original approved
    formulation, or a named reviewed language variant.  The persisted view and
    releases are never changed.
    """
    if not isinstance(policy, LanguageSelectionPolicy):
        raise ValueError("policy must be LanguageSelectionPolicy")
    module_filter = tuple(sorted(module_ids)) if module_ids is not None else None
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        view = store._module_get_connection(connection, project_id, "composition_view", view_id)
        if not isinstance(view, CompositionView):
            _deny("composition view artifact is invalid", "CORRUPT_RECORD")
        revisions = tuple(store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id))
        variants = _current_variant_artifacts(store, connection, project_id)
        # Reuse approved id lookup without opening a nested read transaction.
        governance_policy = store._gov_policy(connection, project_id)
        approved: set[str] = set()
        for variant in variants:
            latest = _latest_module_review(connection, project_id, "language_variant",
                                           variant.variant_id, variant.digest_sha256,
                                           actions=("approve", "reject"))
            if latest is None:
                continue
            details, decision = latest
            if (details.get("action") == "approve"
                    and details.get("policy_digest") == governance_policy.digest_sha256
                    and decision.policy_ref is not None
                    and decision.policy_ref.digest_sha256 == governance_policy.digest_sha256):
                approved.add(variant.variant_id)
    base_snapshot = build_view_snapshot(
        view, revisions=revisions, relations=tuple(view.relations), module_ids=module_filter,
    )
    return project_language_snapshot(
        base_snapshot, policy=policy, variants=variants, approved_variant_ids=approved,
    )


__all__ = [
    "MODULE_TARGET_TYPES", "CompositionDraftResult", "approved_language_variant_ids",
    "compose_project_modules", "create_authorized_composition_draft",
    "freeze_composition_policy", "get_composition_draft_link", "get_composition_policy",
    "get_composition_rule", "get_composition_view", "get_language_variant",
    "get_module_manifest", "list_composition_views", "list_language_variants",
    "list_module_manifests", "project_composition_view_language",
    "queue_module_review", "register_composition_rule", "register_language_variant",
    "register_module_manifest", "require_current_composition_view",
]
