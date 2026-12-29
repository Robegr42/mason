"""Selección conservadora y cierre de relaciones sobre un snapshot ratificado."""
from __future__ import annotations

import copy
import re
from collections import deque
from dataclasses import dataclass
from typing import Mapping

from ..core.models import ContentType
from ..core.fields import require_id
from .errors import InferenceError, InferenceErrorCode
from .models import OmittedRevision, PromptProjection, PromptSelectionPolicy, SelectedRelation

NORMATIVE_CONTENT_TYPES = frozenset(
    item.value for item in ContentType if item.value not in ("example", "context")
)
CLOSURE_RELATION_KINDS = frozenset(
    {
        "depends_on",
        "overrides",
        "exception_to",
        "refines",
        "equivalent_to",
        "defines",
        "conflicts_with",
    }
)
_TOKEN_RE = re.compile(r"\w+", re.UNICODE | re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ReleaseEntry:
    entry_id: str
    revision_id: str
    principle_id: str
    revision_digest_sha256: str
    text: str
    content_type: str
    modality: str
    language: str
    scope: dict[str, object] | None
    conditions: tuple[str, ...]
    exceptions: tuple[str, ...]
    order_index: int
    module_id: str | None = None


@dataclass(frozen=True, slots=True)
class SelectionCandidate:
    entry: ReleaseEntry
    mandatory: bool
    closure_required: bool
    reason: str

    @property
    def revision_id(self) -> str:
        return self.entry.revision_id


@dataclass(frozen=True, slots=True)
class SelectionResult:
    selected: tuple[SelectionCandidate, ...]
    relations: tuple[SelectedRelation, ...]
    omitted: tuple[OmittedRevision, ...]
    diagnostics: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ParsedRelation:
    relation_id: str
    kind: str
    from_revision_id: str
    to_revision_id: str
    condition: str | None
    scope: dict[str, object] | None
    status: str
    order_index: int


def _scope_dict(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    if type(value) is not dict:
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "snapshot scope must be an object or null")
    profiles = value.get("profiles")
    domains = value.get("domains")
    if type(profiles) is not list or type(domains) is not list:
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "snapshot scope profiles/domains must be arrays")
    for item in (*profiles, *domains):
        if type(item) is not str:
            raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "snapshot scope tokens must be strings")
    return copy.deepcopy(value)


def _scope_state(scope: dict[str, object] | None, policy: PromptSelectionPolicy) -> str:
    if scope is None:
        return "included"
    profiles = tuple(scope.get("profiles", ()))  # type: ignore[arg-type]
    domains = tuple(scope.get("domains", ()))  # type: ignore[arg-type]
    profile_ok = not profiles or policy.profile in profiles
    if not profile_ok:
        return "out"
    if not domains:
        return "included"
    if not policy.domains:
        return "uncertain"
    return "included" if set(policy.domains).intersection(domains) else "out"


def _language_state(entry_language: str, policy: PromptSelectionPolicy) -> str:
    if policy.language is None:
        return "included"
    return "included" if entry_language.casefold() == policy.language.casefold() else "out"


def _token_set(text: str) -> frozenset[str]:
    return frozenset(token.casefold() for token in _TOKEN_RE.findall(text))


def _extract_entries(snapshot: Mapping[str, object], projection: PromptProjection | None = None) -> tuple[tuple[ReleaseEntry, ...], tuple[tuple[str, str | None, str | None, str, dict[str, object] | None], ...]]:
    composition = snapshot.get("composition")
    if type(composition) is not dict:
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "release snapshot lacks composition")
    sections = composition.get("sections")
    if type(sections) is not list:
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "release composition lacks sections")
    approved: list[ReleaseEntry] = []
    others: list[tuple[str, str | None, str | None, str, dict[str, object] | None]] = []
    order = 0
    seen_revisions: set[str] = set()
    overrides = {item[0]: item for item in (projection.text_overrides if projection is not None else ())}
    for section in sections:
        if type(section) is not dict or type(section.get("entries")) is not list:
            raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "invalid composition section")
        for entry in section["entries"]:
            if type(entry) is not dict:
                raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "invalid composition entry")
            try:
                entry_id = require_id(entry.get("entry_id"), "entry_id")
                basis = entry.get("basis")
                if type(basis) is not str:
                    raise ValueError
                revision_id = entry.get("revision_id")
                principle_id = entry.get("principle_id")
                digest = entry.get("revision_digest_sha256")
                content_type = entry.get("content_type")
                modality = entry.get("modality")
                language = entry.get("language")
                text = entry.get("text")
                scope = _scope_dict(entry.get("scope"))
                conditions = entry.get("conditions") or []
                exceptions = entry.get("exceptions") or []
                if type(conditions) is not list or type(exceptions) is not list:
                    raise ValueError
            except (Exception,) as exc:
                if isinstance(exc, InferenceError):
                    raise
                raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "invalid composition entry fields") from exc
            module_id = entry.get("module_id")
            if projection is not None and projection.module_ids is not None:
                if module_id not in projection.module_ids:
                    order += 1
                    continue
            if module_id is not None and type(module_id) is not str:
                raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "composition entry module_id must be text")
            if basis != "approved_revision":
                others.append((entry_id, revision_id if isinstance(revision_id, str) else None, principle_id if isinstance(principle_id, str) else None, f"non_normative_basis_{basis}"[:128], scope))
                order += 1
                continue
            if not all(isinstance(item, str) for item in (revision_id, principle_id, digest, content_type, modality, language, text)):
                raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "approved entry lacks exact normative fields")
            try:
                require_id(revision_id, "revision_id")
                require_id(principle_id, "principle_id")
                if content_type not in {item.value for item in ContentType}:
                    raise ValueError
            except Exception as exc:
                raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "approved entry metadata is invalid") from exc
            if revision_id in seen_revisions:
                raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "duplicate approved revision in composition")
            seen_revisions.add(revision_id)
            if revision_id in overrides:
                _ov_revision, _ov_language, _ov_text, _ov_variant = overrides[revision_id]
                text = _ov_text
                language = _ov_language
            approved.append(
                ReleaseEntry(
                    entry_id=entry_id,
                    revision_id=revision_id,
                    principle_id=principle_id,
                    revision_digest_sha256=digest,
                    text=text,
                    content_type=content_type,
                    modality=modality,
                    language=language,
                    scope=scope,
                    conditions=tuple(str(item) for item in conditions),
                    exceptions=tuple(str(item) for item in exceptions),
                    order_index=order,
                    module_id=module_id if type(module_id) is str else None,
                )
            )
            order += 1
    return tuple(approved), tuple(others)


def _extract_relations(snapshot: Mapping[str, object]) -> tuple[_ParsedRelation, ...]:
    raw = snapshot.get("relations", [])
    if type(raw) is not list:
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "snapshot relations must be an array")
    parsed: list[_ParsedRelation] = []
    for index, item in enumerate(raw):
        if type(item) is not dict:
            raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "relation must be an object")
        relation_id = item.get("relation_id")
        kind = item.get("kind")
        status = item.get("status")
        from_id = item.get("from_revision_id")
        to_id = item.get("to_revision_id")
        if not all(type(value) is str for value in (relation_id, kind, status, from_id, to_id)):
            raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "relation is missing required fields")
        try:
            require_id(relation_id, "relation_id")
            require_id(from_id, "from_revision_id")
            require_id(to_id, "to_revision_id")
        except Exception as exc:
            raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "relation id is invalid") from exc
        condition = item.get("condition")
        if condition is not None and type(condition) is not str:
            raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "relation condition must be text or null")
        parsed.append(
            _ParsedRelation(
                relation_id=relation_id,
                kind=kind,
                from_revision_id=from_id,
                to_revision_id=to_id,
                condition=condition,
                scope=_scope_dict(item.get("scope")),
                status=status,
                order_index=index,
            )
        )
    return tuple(parsed)


def select_prompt_revisions(
    snapshot: Mapping[str, object],
    policy: PromptSelectionPolicy,
    *,
    arm: str,
    query_text: str = "",
    projection: PromptProjection | None = None,
) -> SelectionResult:
    if arm not in ("full", "retrieved"):
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "only full and retrieved arms compile a release")
    if projection is not None and not isinstance(projection, PromptProjection):
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "projection must be PromptProjection")
    entries, others = _extract_entries(snapshot, projection)
    by_revision = {entry.revision_id: entry for entry in entries}
    entry_order = {entry.entry_id: entry.order_index for entry in entries}
    diagnostics: list[str] = []
    diagnosed: set[str] = set()

    def diagnose(message: str) -> None:
        if message not in diagnosed:
            diagnosed.add(message)
            diagnostics.append(message)

    # A policy that asks to omit hard constraints is accepted as an input
    # policy, but the compiler refuses to remove them and records the warning.
    omit_types = set(policy.omit_content_types)
    if "hard_constraint" in omit_types:
        diagnose("policy_omit_hard_constraint_ignored")

    # Validate explicit mandatory references before looking at relations.
    for revision_id in policy.mandatory_revision_ids:
        if revision_id not in by_revision:
            raise InferenceError(
                InferenceErrorCode.HISTORICAL_REFERENCE,
                f"mandatory revision {revision_id!r} is not an approved normative revision of this release",
            )

    # Parse and validate active relevant relations, including endpoint checks.
    trajectory_map: dict[str, list[tuple[_ParsedRelation, str]]] = {}
    applicable_relations: list[tuple[_ParsedRelation, str]] = []
    for relation in _extract_relations(snapshot):
        if relation.kind not in CLOSURE_RELATION_KINDS:
            continue
        if relation.status != "active":
            diagnose(f"relation_ignored_non_active:{relation.relation_id}")
            continue
        missing = [
            item
            for item in (relation.from_revision_id, relation.to_revision_id)
            if item not in by_revision
        ]
        if missing:
            if projection is not None and projection.module_ids is not None:
                diagnose(f"relation_outside_module_projection:{relation.relation_id}")
                continue
            if relation.kind == "exception_to":
                raise InferenceError(
                    InferenceErrorCode.OMITTED_EXCEPTION,
                    f"active exception relation {relation.relation_id} lacks an approved exception endpoint",
                )
            raise InferenceError(
                InferenceErrorCode.HISTORICAL_REFERENCE,
                f"active relation {relation.relation_id} references an endpoint absent from approved release entries",
            )
        if relation.kind == "exception_to":
            exception_endpoint = by_revision[relation.to_revision_id]
            if exception_endpoint.content_type not in NORMATIVE_CONTENT_TYPES:
                raise InferenceError(
                    InferenceErrorCode.OMITTED_EXCEPTION,
                    f"active exception relation {relation.relation_id} targets non-normative content",
                )
        scope_state = _scope_state(relation.scope, policy)
        if scope_state == "out":
            diagnose(f"relation_out_of_scope:{relation.relation_id}")
            continue
        if scope_state == "uncertain":
            diagnose(f"relation_scope_uncertain:{relation.relation_id}")
        applicable_relations.append((relation, scope_state))
        # Dependency, override, definition, refinement, equivalence, conflict and
        # exception edges are traversed in both directions; this conservatively
        # preserves every exception attached to an applicable selected rule.
        trajectory_map.setdefault(relation.from_revision_id, []).append((relation, scope_state))
        trajectory_map.setdefault(relation.to_revision_id, []).append((relation, scope_state))

    # Classify applicability of approved normative entries.
    applicable: dict[str, str] = {}
    hard_mandatory: set[str] = set()
    omitted_reason: dict[str, str] = {}
    for entry in entries:
        revision_id = entry.revision_id
        if entry.content_type not in NORMATIVE_CONTENT_TYPES:
            omitted_reason[revision_id] = "non_normative_content_type"
            continue
        if _language_state(entry.language, policy) == "out":
            omitted_reason[revision_id] = "language_mismatch"
            continue
        scope_state = _scope_state(entry.scope, policy)
        if scope_state == "out":
            omitted_reason[revision_id] = "out_of_scope"
            continue
        if scope_state == "uncertain":
            diagnose(f"scope_uncertain:{revision_id}")
        applicable[revision_id] = scope_state
        if entry.content_type == "hard_constraint":
            hard_mandatory.add(revision_id)

    # Explicit mandatory references override scope/language classification but
    # cannot make non-normative example/context material enter instructions.
    explicit_mandatory: set[str] = set()
    for revision_id in policy.mandatory_revision_ids:
        entry = by_revision[revision_id]
        if entry.content_type not in NORMATIVE_CONTENT_TYPES:
            diagnose(f"mandatory_non_normative_ignored:{revision_id}")
            continue
        explicit_mandatory.add(revision_id)
        if revision_id in omitted_reason and omitted_reason[revision_id] in (
            "language_mismatch",
            "out_of_scope",
        ):
            diagnose(f"mandatory_scope_override:{revision_id}")
        applicable[revision_id] = applicable.get(revision_id, "included")
        omitted_reason.pop(revision_id, None)

    required = set(explicit_mandatory) | set(hard_mandatory)
    optional_pool: list[str] = []
    for entry in entries:
        revision_id = entry.revision_id
        if revision_id in required:
            continue
        if revision_id in omitted_reason:
            continue
        if entry.content_type in omit_types and entry.content_type != "hard_constraint":
            omitted_reason[revision_id] = "policy_omit_" + entry.content_type
            continue
        optional_pool.append(revision_id)

    def closure_from(seeds: set[str]) -> tuple[set[str], set[str], dict[str, str]]:
        reached: set[str] = set()
        closure_nodes: set[str] = set()
        reasons: dict[str, str] = {}
        queue = deque(sorted(seeds, key=lambda item: by_revision[item].order_index))
        visited = set(seeds)
        while queue:
            current = queue.popleft()
            for relation, _scope_state_value in sorted(
                trajectory_map.get(current, ()), key=lambda pair: pair[0].order_index
            ):
                other = relation.to_revision_id if relation.from_revision_id == current else relation.from_revision_id
                other_entry = by_revision[other]
                if other_entry.content_type not in NORMATIVE_CONTENT_TYPES:
                    if relation.kind == "exception_to":
                        raise InferenceError(
                            InferenceErrorCode.OMITTED_EXCEPTION,
                            f"exception relation {relation.relation_id} cannot be satisfied by non-normative content",
                        )
                    diagnose(f"relation_to_non_normative_ignored:{relation.relation_id}")
                    continue
                reached.add(relation.relation_id)
                if other not in visited:
                    visited.add(other)
                    closure_nodes.add(other)
                    reasons.setdefault(
                        other,
                        "relation_exception_closure" if relation.kind == "exception_to" else "relation_closure",
                    )
                    queue.append(other)
                elif other not in seeds:
                    reasons.setdefault(
                        other,
                        "relation_exception_closure" if relation.kind == "exception_to" else "relation_closure",
                    )
        return closure_nodes, reached, reasons

    # First close the mandatory/hard core so retrieved ranking treats protected
    # states correctly. Optional entries selected later are closed again.
    core_closure, _core_relations, core_reasons = closure_from(required)

    if arm == "retrieved" and policy.max_optional_revisions is not None:
        query_tokens = _token_set(query_text)
        ranked: list[tuple[int, int, str]] = []
        for revision_id in optional_pool:
            entry = by_revision[revision_id]
            entry_tokens = _token_set(
                " ".join(
                    (
                        entry.text,
                        entry.principle_id,
                        entry.content_type,
                        " ".join(entry.conditions),
                        " ".join(entry.exceptions),
                    )
                )
            )
            score = len(query_tokens.intersection(entry_tokens)) if query_tokens else 0
            ranked.append((-score, entry.order_index, revision_id))
        ranked.sort()
        keep = {revision_id for _score, _order, revision_id in ranked[: policy.max_optional_revisions]}
        for revision_id in optional_pool:
            if revision_id not in keep:
                omitted_reason[revision_id] = "retrieval_limit"
        optional_selected = keep
    else:
        optional_selected = set(optional_pool)

    selected_seeds = required | optional_selected
    closure_nodes, traversed_relations, closure_reasons = closure_from(selected_seeds)
    # Closure may pull in an entry deliberately omitted by content-type policy
    # (for example an exception or definition); never drop it silently.
    for revision_id in sorted(closure_nodes - selected_seeds, key=lambda item: by_revision[item].order_index):
        if revision_id in omitted_reason:
            diagnose(f"closure_overrides_omission:{revision_id}")
            omitted_reason.pop(revision_id, None)
    final_ids = selected_seeds | closure_nodes
    core_closure = closure_nodes | core_closure

    # Build selected candidates in exact release composition order.
    selected: list[SelectionCandidate] = []
    for entry in entries:
        revision_id = entry.revision_id
        if revision_id not in final_ids:
            continue
        if revision_id in explicit_mandatory:
            reason = "policy_mandatory"
            mandatory = True
        elif revision_id in hard_mandatory:
            reason = "hard_constraint"
            mandatory = True
        elif revision_id in closure_nodes:
            reason = closure_reasons.get(revision_id, "relation_closure")
            mandatory = False
        else:
            reason = "applicable_optional"
            mandatory = False
        selected.append(
            SelectionCandidate(
                entry=entry,
                mandatory=mandatory,
                closure_required=revision_id in closure_nodes,
                reason=reason,
            )
        )

    selected_ids = {item.revision_id for item in selected}
    relation_records: list[SelectedRelation] = []
    for relation, _scope_state_value in sorted(applicable_relations, key=lambda pair: pair[0].order_index):
        if (
            relation.from_revision_id in selected_ids
            and relation.to_revision_id in selected_ids
            and (relation.relation_id in traversed_relations or relation.kind in ("exception_to", "depends_on", "overrides", "refines", "equivalent_to", "defines", "conflicts_with"))
        ):
            relation_records.append(
                SelectedRelation(
                    relation_id=relation.relation_id,
                    kind=relation.kind,
                    from_revision_id=relation.from_revision_id,
                    to_revision_id=relation.to_revision_id,
                    condition=relation.condition,
                    scope=copy.deepcopy(relation.scope) if relation.scope is not None else None,
                )
            )
    # Deduplicate relation ids while preserving snapshot order.
    seen_rel: set[str] = set()
    unique_relations: list[SelectedRelation] = []
    for relation in relation_records:
        if relation.relation_id not in seen_rel:
            seen_rel.add(relation.relation_id)
            unique_relations.append(relation)

    omitted: list[OmittedRevision] = []
    for entry_id, revision_id, principle_id, reason, _scope in others:
        omitted.append(
            OmittedRevision(
                entry_id=entry_id,
                revision_id=revision_id,
                principle_id=principle_id,
                reason=reason[:128],
            )
        )
    for entry in entries:
        if entry.revision_id in selected_ids:
            continue
        reason = omitted_reason.get(entry.revision_id, "not_selected")
        omitted.append(
            OmittedRevision(
                entry_id=entry.entry_id,
                revision_id=entry.revision_id,
                principle_id=entry.principle_id,
                reason=reason[:128],
            )
        )
    if projection is not None:
        for item in projection.diagnostics:
            diagnose(item)
    return SelectionResult(
        selected=tuple(selected),
        relations=tuple(unique_relations),
        omitted=tuple(omitted),
        diagnostics=tuple(diagnostics),
    )
