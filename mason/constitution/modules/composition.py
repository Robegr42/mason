"""Pure, deterministic module composition and snapshot projection (CAI-24).

No function here writes to a release or grants normative authority.  The
composition result is a candidate view; an authorised draft is created only
through the governed service after explicit human review.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from mason.contracts.canonical import canonical_sha256

from ..core.models import ReviewStatus
from ..core.models import Scope
from ..graph.service import ScopeMatch, compare_scopes
from ..synthesis.models import SECTION_ORDER, SectionKind, classify_content_type
from .models import (
    ComposedModule,
    ComposedRelation,
    CompositionFinding,
    CompositionFindingCode,
    CompositionPolicy,
    CompositionRevisionMapping,
    CompositionStatus,
    CompositionRule,
    CompositionRuleRef,
    CompositionView,
    ModuleKind,
    ModuleManifest,
    ModuleRef,
    ModuleRevisionRef,
    RuleKind,
)


@dataclass(frozen=True, slots=True)
class ConflictSignal:
    conflict_id: str
    revision_ids: tuple[str, ...]
    status: str = "suspected"
    severity: str = "medium"


def _value(item: object, name: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(name, default)
    return getattr(item, name, default)


def _revision_view(revision: object) -> dict[str, object]:
    if isinstance(revision, Mapping):
        return dict(revision)
    return {
        "principle_id": revision.principle_id,
        "revision_id": revision.revision_id,
        "project_id": revision.project_id,
        "text": revision.text,
        "type": revision.type.value if hasattr(revision.type, "value") else revision.type,
        "modality": revision.modality.value if hasattr(revision.modality, "value") else revision.modality,
        "language": revision.language,
        "scope": revision.scope,
        "conditions": tuple(revision.conditions),
        "exceptions": tuple(revision.exceptions),
        "review_status": revision.review_status.value if hasattr(revision.review_status, "value") else revision.review_status,
        "authority_ref": revision.authority_ref,
        "digest": canonical_sha256(revision.to_dict()) if hasattr(revision, "to_dict") else None,
    }


def _scope_relation(module_scope: Scope, policy_scope: Scope) -> str:
    """Check policy compatibility without inventing an ontology for labels."""
    # Profiles are shared applicability labels; explicit disjointness is blocked.
    if module_scope.profiles and policy_scope.profiles:
        if set(module_scope.profiles).isdisjoint(set(policy_scope.profiles)):
            return "outside"
        if not set(module_scope.profiles) <= set(policy_scope.profiles):
            return "unknown"
    # General core modules declare no domain; overlay domains must be allowed.
    if module_scope.domains:
        if not policy_scope.domains:
            return "unknown"
        if not set(module_scope.domains) <= set(policy_scope.domains):
            return "outside"
    return "ok"


def _scope_contains(outer: Scope, inner: Scope) -> bool:
    """Conservative containment check for an explicit scope claim."""
    if outer.profiles and inner.profiles and not set(inner.profiles) <= set(outer.profiles):
        return False
    if outer.profiles and not inner.profiles:
        return False
    if outer.domains:
        if not inner.domains or not set(inner.domains) <= set(outer.domains):
            return False
    elif inner.domains:
        # An unconstrained outer scope cannot be assumed to cover a domain.
        return False
    return True


def _relation_field(relation: object, name: str, default: Any = None) -> Any:
    value = _value(relation, name, default)
    return value.value if hasattr(value, "value") else value


def _scope_from_value(value: object) -> Scope | None:
    if value is None:
        return None
    if isinstance(value, Scope):
        return value
    if isinstance(value, Mapping):
        return Scope.from_dict(dict(value))
    raise ValueError("invalid scope in relation")


def _revision_scope(value: object) -> Scope | None:
    if isinstance(value, Scope):
        return value
    if isinstance(value, Mapping):
        return Scope(profiles=tuple(value.get("profiles", ())), domains=tuple(value.get("domains", ())))
    return None


def compose_view(
    *,
    project_id: str,
    author_id: str,
    policy: CompositionPolicy,
    manifests: Sequence[ModuleManifest],
    rules: Sequence[CompositionRule] = (),
    current_revisions: Mapping[str, object] = {},
    source_relations: Sequence[object] = (),
    conflict_signals: Sequence[ConflictSignal] = (),
    release_state: Mapping[str, Mapping[str, object]] = {},
) -> CompositionView:
    """Build a deterministic candidate view and explicit typed findings.

    ``release_state`` may supply per-manifest ``{"withdrawn": bool}``.  The
    service validates releases and source permissions before calling this
    function; keeping the pure function free of storage makes composition
    reproducible for a fixed set of exact digests.
    """
    if policy.project_id != project_id:
        raise ValueError("composition policy belongs to another project")
    findings: list[CompositionFinding] = []

    def add(code: CompositionFindingCode, severity: str, message: str, *, module_ids: Sequence[str] = (),
            revision_ids: Sequence[str] = (), rule_ids: Sequence[str] = ()) -> None:
        findings.append(CompositionFinding(
            code=code, severity=severity, message=message,
            module_ids=tuple(module_ids), revision_ids=tuple(revision_ids), rule_ids=tuple(rule_ids),
        ))

    manifest_by_id = {item.manifest_id: item for item in manifests}
    expected: list[tuple[ModuleRef, ModuleKind]] = [(policy.base, ModuleKind.CORE)]
    expected.extend((ref, ModuleKind.OVERLAY) for ref in policy.overlays)
    ordered_manifests: list[ModuleManifest] = []
    for ref, expected_kind in expected:
        manifest = manifest_by_id.get(ref.manifest_id)
        if manifest is None:
            add(CompositionFindingCode.MISSING_DEPENDENCY, "blocker",
                f"policy references missing module manifest {ref.manifest_id!r}",
                module_ids=(ref.module_id,))
            continue
        if (manifest.module_id, manifest.version, manifest.digest_sha256) != (
            ref.module_id, ref.version, ref.digest_sha256
        ):
            add(CompositionFindingCode.DEPENDENCY_MISMATCH, "blocker",
                f"manifest {ref.manifest_id!r} does not match the frozen policy digest",
                module_ids=(manifest.module_id,))
            continue
        if manifest.project_id != project_id:
            add(CompositionFindingCode.DEPENDENCY_MISMATCH, "blocker",
                "module manifest belongs to another project", module_ids=(manifest.module_id,))
            continue
        if manifest.kind is not expected_kind:
            add(CompositionFindingCode.UNAUTHORIZED_OVERLAY, "blocker",
                f"module {manifest.module_id!r} has kind {manifest.kind.value}, expected {expected_kind.value}",
                module_ids=(manifest.module_id,))
            continue
        state = release_state.get(manifest.manifest_id, {})
        if state.get("withdrawn"):
            add(CompositionFindingCode.RELEASE_STALE, "blocker",
                f"source release {manifest.release_id!r} was withdrawn",
                module_ids=(manifest.module_id,))
            continue
        if state.get("sources_authorized") is False:
            add(CompositionFindingCode.SOURCE_NOT_AUTHORIZED, "blocker",
                f"module {manifest.module_id!r} has a source lacking current permission",
                module_ids=(manifest.module_id,))
            continue
        scope_status = _scope_relation(manifest.scope, policy.scope)
        if scope_status == "outside":
            add(CompositionFindingCode.SCOPE_OUTSIDE_POLICY, "blocker",
                f"module {manifest.module_id!r} scope is outside the authorised composition policy",
                module_ids=(manifest.module_id,))
            continue
        if scope_status == "unknown":
            add(CompositionFindingCode.SCOPE_UNKNOWN, "requires_review",
                f"module {manifest.module_id!r} scope relation to the policy is uncertain",
                module_ids=(manifest.module_id,))
        ordered_manifests.append(manifest)

    composed_manifests = {item.manifest_id: item for item in ordered_manifests}
    for manifest in ordered_manifests:
        for dep in manifest.dependencies:
            target = composed_manifests.get(dep.manifest_id)
            if target is None:
                add(CompositionFindingCode.MISSING_DEPENDENCY, "blocker",
                    f"module {manifest.module_id!r} depends on absent manifest {dep.manifest_id!r}",
                    module_ids=(manifest.module_id,))
            elif (target.module_id, target.version, target.digest_sha256) != (
                dep.module_id, dep.version, dep.digest_sha256
            ):
                add(CompositionFindingCode.DEPENDENCY_MISMATCH, "blocker",
                    f"module {manifest.module_id!r} dependency digest differs",
                    module_ids=(manifest.module_id,))

    # Evidence references used by manifests must be present in this composition.
    for manifest in ordered_manifests:
        for permission in manifest.source_permissions:
            if permission.purpose == "constitutional_sources" and permission.status != "allowed":
                add(CompositionFindingCode.SOURCE_NOT_AUTHORIZED, "blocker",
                    f"source permission {permission.source_id}/{permission.source_revision} is not allowed",
                    module_ids=(manifest.module_id,))

    composed_modules: list[ComposedModule] = []
    revision_map: list[CompositionRevisionMapping] = []
    revision_owner: dict[str, str] = {}
    principle_owner: dict[str, str] = {}
    revision_objects: dict[str, dict[str, object]] = {}
    for manifest in ordered_manifests:
        composed_modules.append(ComposedModule(
            manifest_id=manifest.manifest_id, module_id=manifest.module_id, version=manifest.version,
            kind=manifest.kind, scope=manifest.scope, authority_ref=manifest.authority_ref,
            authority_policy=manifest.authority_policy, release_id=manifest.release_id,
            release_digest_sha256=manifest.release_digest_sha256,
            manifest_digest_sha256=manifest.digest_sha256,
        ))
        for ref in manifest.revisions:
            revision = current_revisions.get(ref.revision_id)
            if revision is None:
                add(CompositionFindingCode.REVISION_STALE, "blocker",
                    f"revision {ref.revision_id!r} is not current in the project",
                    module_ids=(manifest.module_id,), revision_ids=(ref.revision_id,))
                continue
            info = _revision_view(revision)
            digest = info.get("digest")
            if (info.get("principle_id") != ref.principle_id
                    or (digest is not None and digest != ref.revision_digest_sha256)
                    or str(info.get("review_status")) != ReviewStatus.APPROVED.value):
                add(CompositionFindingCode.REVISION_STALE, "blocker",
                    f"revision {ref.revision_id!r} changed or is not approved",
                    module_ids=(manifest.module_id,), revision_ids=(ref.revision_id,))
                continue
            if info.get("project_id") not in (None, project_id):
                add(CompositionFindingCode.REVISION_STALE, "blocker",
                    "revision belongs to another project",
                    module_ids=(manifest.module_id,), revision_ids=(ref.revision_id,))
                continue
            if ref.revision_id in revision_owner:
                add(CompositionFindingCode.REVISION_COLLISION, "blocker",
                    f"revision id {ref.revision_id!r} is declared by more than one module",
                    module_ids=(revision_owner[ref.revision_id], manifest.module_id),
                    revision_ids=(ref.revision_id,))
                continue
            if ref.principle_id in principle_owner and principle_owner[ref.principle_id] != manifest.module_id:
                add(CompositionFindingCode.PRINCIPLE_COLLISION, "blocker",
                    f"principle {ref.principle_id!r} is declared by more than one module",
                    module_ids=(principle_owner[ref.principle_id], manifest.module_id),
                    revision_ids=(ref.revision_id,))
                continue
            revision_scope = _revision_scope(info.get("scope")) or manifest.scope
            if _scope_relation(revision_scope, manifest.scope) == "outside":
                add(CompositionFindingCode.SCOPE_OUTSIDE_POLICY, "blocker",
                    f"revision {ref.revision_id!r} scope is disjoint from its module scope",
                    module_ids=(manifest.module_id,), revision_ids=(ref.revision_id,))
                continue
            revision_owner[ref.revision_id] = manifest.module_id
            principle_owner[ref.principle_id] = manifest.module_id
            revision_objects[ref.revision_id] = info
            revision_map.append(CompositionRevisionMapping(
                principle_id=ref.principle_id, revision_id=ref.revision_id,
                revision_digest_sha256=ref.revision_digest_sha256,
                module_id=manifest.module_id, manifest_id=manifest.manifest_id,
                language=str(info.get("language", "und")), scope=revision_scope,
            ))

    # Detect identical normative text with incompatible semantic metadata.
    by_text: dict[str, list[tuple[str, dict[str, object]]]] = {}
    for revision_id, info in revision_objects.items():
        text = str(info.get("text", ""))
        by_text.setdefault(text, []).append((revision_id, info))
    for group in by_text.values():
        for left_index in range(len(group)):
            for right_index in range(left_index + 1, len(group)):
                left_id, left = group[left_index]
                right_id, right = group[right_index]
                left_sem = (str(left.get("type")), str(left.get("modality")),
                            tuple(left.get("conditions") or ()), tuple(left.get("exceptions") or ()))
                right_sem = (str(right.get("type")), str(right.get("modality")),
                             tuple(right.get("conditions") or ()), tuple(right.get("exceptions") or ()))
                if left_sem != right_sem:
                    add(CompositionFindingCode.CONDITION_CONFLICT, "requires_review",
                        "identical text carries incompatible type, modality, conditions or exceptions",
                        revision_ids=(left_id, right_id))

    # Policy rules are only usable when their artifact digest matches the frozen policy.
    rule_objects: dict[str, CompositionRule] = {}
    for rule in rules:
        if rule.project_id != project_id:
            continue
        rule_objects[rule.rule_id] = rule
    rule_refs: dict[str, CompositionRuleRef] = {item.rule_id: item for item in policy.rules}
    usable_rules: dict[str, CompositionRule] = {}
    for rule_id, ref in rule_refs.items():
        rule = rule_objects.get(rule_id)
        if rule is None or rule.digest_sha256 != ref.digest_sha256:
            add(CompositionFindingCode.PRECEDENCE_UNAUTHORIZED, "requires_review",
                f"reviewed rule {rule_id!r} is unavailable or its digest differs",
                rule_ids=(rule_id,))
            continue
        if rule.source_module_id not in {item.module_id for item in composed_modules}:
            add(CompositionFindingCode.RULE_SCOPE_MISMATCH, "blocker",
                f"rule {rule_id!r} references a module outside the policy",
                module_ids=(rule.source_module_id,), rule_ids=(rule_id,))
            continue
        if rule.subject_revision_id not in revision_owner or rule.target_revision_id not in revision_owner:
            add(CompositionFindingCode.RULE_SCOPE_MISMATCH, "blocker",
                f"rule {rule_id!r} references revisions outside the composition",
                rule_ids=(rule_id,))
            continue
        if not _scope_contains(policy.scope, rule.scope):
            add(CompositionFindingCode.RULE_SCOPE_MISMATCH, "blocker",
                f"rule {rule_id!r} scope exceeds the composition policy scope",
                rule_ids=(rule_id,))
            continue
        usable_rules[rule_id] = rule

    relations: list[ComposedRelation] = []
    authorized_rule_ids: set[str] = set()
    for relation in source_relations:
        relation_id = _relation_field(relation, "relation_id")
        from_id = _relation_field(relation, "from_revision_id")
        to_id = _relation_field(relation, "to_revision_id")
        if relation_id is None or from_id not in revision_owner or to_id not in revision_owner:
            continue
        status = str(_relation_field(relation, "status", "active"))
        if status not in ("active", "proposed"):
            continue
        kind = str(_relation_field(relation, "kind"))
        relation_scope = _scope_from_value(_relation_field(relation, "scope"))
        from_module = revision_owner[from_id]
        to_module = revision_owner[to_id]
        cross = from_module != to_module
        authorized_by: str | None = None
        effective_scope = relation_scope
        if cross and kind == "overrides":
            rule = next((item for item in usable_rules.values()
                         if item.rule_kind is RuleKind.PRECEDENCE
                         and item.subject_revision_id == from_id
                         and item.target_revision_id == to_id
                         and item.source_module_id == from_module), None)
            if rule is None:
                add(CompositionFindingCode.PRECEDENCE_UNAUTHORIZED, "requires_review",
                    f"cross-module override {relation_id!r} lacks an authorised precedence rule",
                    module_ids=(from_module, to_module), revision_ids=(from_id, to_id))
                continue
            if not _scope_contains(rule.scope, effective_scope or revision_objects[from_id].get("scope")):
                add(CompositionFindingCode.RULE_SCOPE_MISMATCH, "requires_review",
                    f"precedence rule {rule.rule_id!r} does not cover the relation scope",
                    rule_ids=(rule.rule_id,), revision_ids=(from_id, to_id))
                continue
            authorized_by = rule.rule_id
            effective_scope = rule.scope
            authorized_rule_ids.add(rule.rule_id)
        elif cross and kind == "exception_to":
            rule = next((item for item in usable_rules.values()
                         if item.rule_kind is RuleKind.EXCEPTION_SCOPE
                         and item.subject_revision_id == from_id
                         and item.target_revision_id == to_id
                         and item.source_module_id == from_module), None)
            if rule is None:
                add(CompositionFindingCode.EXCEPTION_UNAUTHORIZED, "requires_review",
                    f"cross-module exception {relation_id!r} lacks an authorised scope rule",
                    module_ids=(from_module, to_module), revision_ids=(from_id, to_id))
                continue
            source_scope = revision_objects[from_id].get("scope") or next(
                item.scope for item in composed_modules if item.module_id == from_module
            )
            source_scope = _revision_scope(source_scope) or next(
                item.scope for item in composed_modules if item.module_id == from_module
            )
            if not _scope_contains(source_scope, rule.scope):
                add(CompositionFindingCode.EXCEPTION_SCOPE_ESCALATION, "blocker",
                    f"exception rule {rule.rule_id!r} expands an exception beyond its source scope",
                    module_ids=(from_module, to_module), revision_ids=(from_id, to_id),
                    rule_ids=(rule.rule_id,))
                continue
            if effective_scope is not None and not _scope_contains(rule.scope, effective_scope):
                add(CompositionFindingCode.RULE_SCOPE_MISMATCH, "requires_review",
                    f"exception rule {rule.rule_id!r} conflicts with the relation scope",
                    rule_ids=(rule.rule_id,), revision_ids=(from_id, to_id))
                continue
            authorized_by = rule.rule_id
            effective_scope = rule.scope
            authorized_rule_ids.add(rule.rule_id)
        digest = _relation_field(relation, "digest_sha256")
        if digest is None:
            if hasattr(relation, "to_dict"):
                digest = canonical_sha256(relation.to_dict())
            elif isinstance(relation, Mapping):
                digest = canonical_sha256(dict(relation))
            else:
                raise ValueError("relation requires a digest or canonical mapping")
        relations.append(ComposedRelation(
            relation_id=relation_id, source_relation_digest_sha256=digest,
            from_revision_id=from_id, to_revision_id=to_id, kind=kind, status=status,
            scope=effective_scope, condition=_relation_field(relation, "condition"),
            cross_module=cross, authorized_by_rule_id=authorized_by,
        ))

    for signal in conflict_signals:
        if signal.status in ("resolved", "dismissed"):
            continue
        relevant = [rid for rid in signal.revision_ids if rid in revision_owner]
        if not relevant:
            continue
        add(CompositionFindingCode.CONFLICT_REQUIRES_REVIEW, "requires_review",
            f"conflict {signal.conflict_id!r} remains {signal.status} for composed revisions",
            revision_ids=tuple(relevant))

    status = CompositionStatus.CANDIDATE
    if any(item.severity == "blocker" for item in findings):
        status = CompositionStatus.BLOCKED
    elif any(item.severity == "requires_review" for item in findings):
        status = CompositionStatus.REQUIRES_REVIEW
    policy_digest = policy.digest_sha256
    source_release_refs = tuple(
        (item.module_id, item.manifest_id, item.release_id, item.release_digest_sha256)
        for item in composed_modules
    )
    return CompositionView.create(
        project_id=project_id, author_id=author_id, policy_id=policy.policy_id,
        policy_digest_sha256=policy_digest,
        governance_policy_sha256=policy.governance_policy_sha256,
        status=status, modules=tuple(composed_modules), revisions=tuple(revision_map),
        relations=tuple(relations), authorized_rule_ids=tuple(authorized_rule_ids),
        findings=tuple(findings), source_release_refs=source_release_refs,
    )


def build_view_snapshot(
    view: CompositionView,
    *,
    revisions: Sequence[object],
    relations: Sequence[object] = (),
    module_ids: Sequence[str] | None = None,
    include_relations_outside: bool = False,
) -> dict[str, object]:
    """Project a candidate view into the read-only snapshot shape used by the compiler.

    Entries carry ``module_id``/``manifest_id`` metadata outside the IR model;
    original revision text and digests are unchanged.  This snapshot is never
    persisted as a release.
    """
    allowed_modules = set(module_ids) if module_ids is not None else None
    by_id = {}
    for revision in revisions:
        rid = _value(revision, "revision_id")
        if rid is not None:
            by_id[rid] = revision
    owner = {item.revision_id: item for item in view.revisions}
    sections: dict[SectionKind, list[dict[str, object]]] = {section: [] for section in SECTION_ORDER}
    for mapping in view.revisions:
        if allowed_modules is not None and mapping.module_id not in allowed_modules:
            continue
        revision = by_id.get(mapping.revision_id)
        if revision is None:
            raise ValueError(f"revision {mapping.revision_id!r} is unavailable for projection")
        info = _revision_view(revision)
        scope_value = info.get("scope")
        scope_dict = scope_value.to_dict() if isinstance(scope_value, Scope) else dict(scope_value or {})
        section = classify_content_type(info.get("type"))  # type: ignore[arg-type]
        entries = sections[section]
        order_index = len(entries)
        entry_id = "entry-" + canonical_sha256({
            "view_id": view.view_id, "revision_id": mapping.revision_id,
            "module_id": mapping.module_id,
        })[:24]
        entries.append({
            "entry_id": entry_id,
            "basis": "approved_revision",
            "principle_id": mapping.principle_id,
            "revision_id": mapping.revision_id,
            "revision_digest_sha256": mapping.revision_digest_sha256,
            "text": info.get("text"),
            "content_type": str(info.get("type")),
            "modality": str(info.get("modality")),
            "language": str(info.get("language", "und")),
            "scope": scope_dict,
            "conditions": list(info.get("conditions") or ()),
            "exceptions": list(info.get("exceptions") or ()),
            "module_id": mapping.module_id,
            "manifest_id": mapping.manifest_id,
            "order_index": order_index,
        })
    projected_sections = [
        {"section": section.value, "entries": sections[section]}
        for section in SECTION_ORDER if sections[section]
    ]
    selected_ids = set(owner)
    if allowed_modules is not None:
        selected_ids = {item.revision_id for item in view.revisions if item.module_id in allowed_modules}
    relation_items = []
    for relation in relations:
        from_id = _relation_field(relation, "from_revision_id")
        to_id = _relation_field(relation, "to_revision_id")
        if from_id not in selected_ids or to_id not in selected_ids:
            if not include_relations_outside:
                continue
        status = str(_relation_field(relation, "status", "active"))
        if status != "active":
            continue
        scope = _relation_field(relation, "scope")
        scope_data = scope.to_dict() if isinstance(scope, Scope) else (dict(scope) if isinstance(scope, Mapping) else None)
        relation_items.append({
            "relation_id": _relation_field(relation, "relation_id"),
            "kind": _relation_field(relation, "kind"),
            "status": status,
            "from_revision_id": from_id,
            "to_revision_id": to_id,
            "scope": scope_data,
            "condition": _relation_field(relation, "condition"),
        })
    return {
        "record_type": "projected_composition_snapshot",
        "schema_version": "1.0",
        "project_id": view.project_id,
        "composition_view_id": view.view_id,
        "composition_view_digest": view.digest_sha256,
        "composition": {"sections": projected_sections},
        "relations": relation_items,
    }


__all__ = ["ConflictSignal", "build_view_snapshot", "compose_view"]
