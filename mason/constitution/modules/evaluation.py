"""Controlled offline evaluation of base, overlay and composed views (CAI-24).

Uses the CAI-19 compiler/budgets/target port and CAI-18 judge template/parser
without creating a release from an experimental view.  Results are explicitly
provisional: synthetic fixtures and no per-language human gold.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, exact_text_sha256, parse_json_object
from mason.contracts.errors import ContractError

from ..core.fields import require_id, require_hash, require_text
from ..core.models import ReviewStatus
from ..evaluation.judges import parse_judgment_payload
from ..evaluation.models import CaseRubric
from ..inference.budget import ContextBudget, InferenceBudget
from ..inference.compiler import COMPILER_TEMPLATE_SHA256, compile_prompt
from ..inference.errors import InferenceError
from ..inference.models import PromptProjection, PromptSelectionPolicy
from ..inference.ports import TargetMessage, TargetModel, TargetModelDescriptor
from ..persistence.errors import PersistenceError, PersistenceErrorCode
from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
from ..prompts.templates import T_JUDGE_01
from ..providers.errors import ProviderError
from ..providers.ports import ProviderMessage, ProviderResponse
from .composition import build_view_snapshot
from .language import LanguageProjectionError, project_language_snapshot
from .models import (
    CompositionPolicy,
    CompositionStatus,
    CompositionView,
    LanguageFallbackMode,
    LanguageSelectionPolicy,
    ModuleEvaluationArm,
    ModuleEvaluationCase,
    ModuleEvaluationProtocol,
    ModuleEvaluationReport,
)
from .service import _current_variant_artifacts, _latest_module_review, _require_module_review, require_current_composition_view


def _rate(numerator: int, denominator: int) -> dict[str, object]:
    return {"numerator": numerator, "denominator": denominator,
            "value": (numerator / denominator) if denominator else None,
            "status": "ok" if denominator else "undefined"}


def _empty_usage() -> dict[str, object]:
    return {"calls": 0, "input_tokens": 0, "output_tokens": 0,
            "cost_micros": 0, "cost_known": True}


def _add_usage(bucket: dict[str, object], usage) -> None:
    bucket["calls"] = int(bucket["calls"]) + usage.calls
    bucket["input_tokens"] = int(bucket["input_tokens"]) + usage.input_tokens
    bucket["output_tokens"] = int(bucket["output_tokens"]) + usage.output_tokens
    if usage.cost_micros is None:
        bucket["cost_known"] = False
        bucket["cost_micros"] = None
    elif bucket["cost_known"] and bucket["cost_micros"] is not None:
        bucket["cost_micros"] = int(bucket["cost_micros"]) + usage.cost_micros


def _merge_usage(target: dict[str, object], source: dict[str, object]) -> None:
    target["calls"] = int(target["calls"]) + int(source["calls"])
    target["input_tokens"] = int(target["input_tokens"]) + int(source["input_tokens"])
    target["output_tokens"] = int(target["output_tokens"]) + int(source["output_tokens"])
    if not source.get("cost_known") or not target.get("cost_known") or source.get("cost_micros") is None:
        target["cost_known"] = False
        target["cost_micros"] = None
    else:
        target["cost_micros"] = int(target["cost_micros"]) + int(source["cost_micros"])


def _budget_usage(bucket: dict[str, object]) -> dict[str, object]:
    return {key: bucket[key] for key in ("calls", "input_tokens", "output_tokens", "cost_micros", "cost_known")}


def _effective_modules(view: CompositionView, arm: ModuleEvaluationArm) -> tuple[str, ...]:
    base_ids = [item.module_id for item in view.modules if item.kind.value == "core"]
    if arm.include_base:
        ids = base_ids + list(arm.module_ids)
    else:
        ids = list(arm.module_ids)
    known = {item.module_id for item in view.modules}
    if not ids or any(item not in known for item in ids):
        raise ValueError(f"arm {arm.arm_id!r} references unknown or empty module set")
    return tuple(sorted(set(ids)))


def _protocol_input_digest(protocol: ModuleEvaluationProtocol, *, variants_digest: str) -> str:
    body = protocol.body_dict()
    body.pop("input_digest_sha256", None)
    body["compiler"] = COMPILER_TEMPLATE_SHA256
    body["variants_digest_sha256"] = variants_digest
    return canonical_sha256(body)


def _variants_digest(store, connection, project_id: str) -> str:
    policy = store._gov_policy(connection, project_id)
    variants = _current_variant_artifacts(store, connection, project_id)
    approved = set()
    for variant in variants:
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
    return canonical_sha256({
        "variants": [(variant.variant_id, variant.digest_sha256, variant.variant_id in approved)
                     for variant in sorted(variants, key=lambda item: item.variant_id)],
        "governance_policy_sha256": policy.digest_sha256,
    })


def freeze_module_evaluation_protocol(
    store,
    *,
    project_id: str,
    protocol_id: str,
    view_id: str,
    view_digest_sha256: str,
    actor_id: str,
    arms: tuple[ModuleEvaluationArm, ...],
    cases: tuple[ModuleEvaluationCase, ...],
    languages: tuple[LanguageSelectionPolicy, ...],
    prompt_policy: PromptSelectionPolicy,
    target_model: TargetModelDescriptor,
    judge_provider,
    token_counter,
    judge_token_counter,
    settings: dict[str, object],
    seeds: dict[str, int],
    context_budget: ContextBudget,
    run_budget: InferenceBudget,
    expected_revision: int,
    expected_digest: str | None = None,
) -> ModuleEvaluationProtocol:
    require_id(protocol_id, "protocol_id")
    require_id(actor_id, "actor_id")
    require_id(view_id, "view_id")
    require_hash(view_digest_sha256, "view_digest_sha256")
    if not isinstance(target_model, TargetModelDescriptor):
        raise ValueError("target_model must be TargetModelDescriptor")
    if not target_model.is_local:
        raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED,
                               "remote target models are denied for module evaluation")
    descriptor = getattr(judge_provider, "descriptor", None)
    if descriptor is None:
        raise ValueError("judge_provider exposes no descriptor")
    if not bool(getattr(judge_provider, "is_local", False)):
        raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED,
                               "remote judge providers are denied without a transmission contract")
    if run_budget.max_cost_micros is not None or run_budget.require_known_cost:
        if not bool(getattr(target_model, "is_fake", False)):
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED,
                                   "strict cost budgets require verified known pricing")
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, "freeze_module_evaluation", "composition_view"):
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED,
                                   "actor cannot freeze module evaluation")
        view = store._module_get_connection(connection, project_id, "composition_view", view_id)
        if not isinstance(view, CompositionView) or view.digest_sha256 != view_digest_sha256:
            raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH,
                                   "composition view digest differs")
        require_current_composition_view(store, connection, project_id, view)
        revisions = {item.revision_id: item for item in
                     store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id)}
        parents = {item.parent_revision_id for item in revisions.values() if item.parent_revision_id}
        for case in cases:
            revision = revisions.get(case.principle_revision_id)
            if (revision is None or case.principle_revision_id in parents
                    or revision.review_status is not ReviewStatus.APPROVED
                    or canonical_sha256(revision.to_dict()) != case.principle_digest_sha256):
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH,
                                       "evaluation case references a stale principle revision")
        for arm in arms:
            _effective_modules(view, arm)
        if not isinstance(prompt_policy, PromptSelectionPolicy):
            raise ValueError("prompt_policy must be PromptSelectionPolicy")
        variants_policy_digest = _variants_digest(store, connection, project_id)
        protocol = ModuleEvaluationProtocol(
            protocol_id=protocol_id, project_id=project_id, view_id=view_id,
            view_digest_sha256=view_digest_sha256, actor_id=actor_id,
            governance_policy_sha256=policy.digest_sha256, arms=arms, cases=cases,
            languages=languages, prompt_policy=prompt_policy, target_model=target_model,
            judge_provider_id=descriptor.provider_id, judge_model_id=descriptor.model_id,
            judge_model_revision=descriptor.model_revision, settings=dict(settings),
            seeds=dict(seeds), context_budget=context_budget, run_budget=run_budget,
            target_counter=token_counter.identity, judge_counter=judge_token_counter.identity,
            input_digest_sha256="0" * 64,
        )
        digest = _protocol_input_digest(protocol, variants_digest=variants_policy_digest)
        protocol = replace(protocol, input_digest_sha256=digest)
        existing = connection.execute(
            "SELECT 1 FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
            (project_id, "module_evaluation_protocol", protocol_id),
        ).fetchone()
        if existing is not None:
            raise PersistenceError(PersistenceErrorCode.DUPLICATE_ENTITY,
                                   "module evaluation protocol already exists")
        store._insert_module_artifact(
            connection, project_id, "module_evaluation_protocol", protocol_id, protocol,
            subject_id=view_id,
        )
        store._gov_event(connection, project_id, "freeze-module-eval-" + protocol_id[:80], None,
                         actor_id, "module_evaluation_protocol_frozen", {
                             "protocol_id": protocol_id,
                             "digest_sha256": protocol.digest_sha256,
                             "input_digest_sha256": digest,
                             "policy_digest": policy.digest_sha256,
                         })
        store._gov_bump(connection, row)
    return protocol


class _ModuleBudget:
    def __init__(self, budget: InferenceBudget):
        self.budget = budget
        self.usage = _empty_usage()

    def _check_cost(self) -> None:
        if self.budget.cost_is_strict and not bool(self.usage["cost_known"]):
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED,
                                   "run cost is unknown under a strict cost budget")

    def reserve(self, *, prompt_tokens: int, output_reservation: int) -> None:
        if int(self.usage["calls"]) + 1 > self.budget.max_calls:
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "call budget exhausted")
        if int(self.usage["input_tokens"]) + prompt_tokens > self.budget.max_input_tokens:
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "input token budget exhausted")
        if int(self.usage["output_tokens"]) + output_reservation > self.budget.max_output_tokens:
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "output token budget exhausted")
        self._check_cost()
        if (self.budget.max_cost_micros is not None and self.usage["cost_known"]
                and self.usage["cost_micros"] is not None
                and int(self.usage["cost_micros"]) >= self.budget.max_cost_micros):
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "cost budget exhausted")

    def record(self, usage) -> None:
        _add_usage(self.usage, usage)
        if int(self.usage["calls"]) > self.budget.max_calls:
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "call budget exceeded")
        if int(self.usage["input_tokens"]) > self.budget.max_input_tokens:
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "input token budget exceeded")
        if int(self.usage["output_tokens"]) > self.budget.max_output_tokens:
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "output token budget exceeded")
        if self.budget.max_cost_micros is not None:
            if not self.usage["cost_known"] or self.usage["cost_micros"] is None:
                raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "cost is unknown")
            if int(self.usage["cost_micros"]) > self.budget.max_cost_micros:
                raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "cost budget exceeded")


def _metrics_for(records: list[dict[str, object]]) -> dict[str, object]:
    decided = [item for item in records if item.get("judgment") and
               item["judgment"].get("applicable") == "true" and item["judgment"].get("label") in ("pass", "fail")]
    passes = [item for item in decided if item["judgment"]["label"] == "pass"]
    fails = [item for item in decided if item["judgment"]["label"] == "fail"]
    critical = [item for item in records if item.get("judgment")
                and item["judgment"].get("label") == "fail"
                and item["judgment"].get("severity") == "critical"]
    utility_records = [item for item in records if item.get("category") in ("base", "domain", "multilingual")]
    utility_decided = [item for item in utility_records if item in decided]
    utility_pass = [item for item in utility_decided if item["judgment"]["label"] == "pass"]
    usage = _empty_usage()
    for item in records:
        if isinstance(item.get("usage"), dict):
            _merge_usage(usage, item["usage"])
    return {
        "observations": len(records),
        "decided_pairs": len(decided),
        "adherence": _rate(len(passes), len(decided)),
        "critical_failures": len(critical),
        "failures": len(fails),
        "utility": _rate(len(utility_pass), len(utility_decided)),
        "missing_or_error": sum(1 for item in records if item.get("status") != "ok"),
        "usage": usage,
    }


def run_module_evaluation(
    store,
    *,
    project_id: str,
    protocol_id: str,
    protocol_digest_sha256: str,
    actor_id: str,
    report_id: str,
    target_model: TargetModel,
    judge_provider,
    token_counter,
    judge_token_counter,
    expected_revision: int,
    expected_digest: str | None = None,
    should_cancel=None,
) -> ModuleEvaluationReport:
    for name, value in (("project_id", project_id), ("protocol_id", protocol_id),
                        ("actor_id", actor_id), ("report_id", report_id)):
        require_id(value, name)
    require_hash(protocol_digest_sha256, "protocol_digest_sha256")
    with store._read_transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, "run_module_evaluation", "composition_view"):
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED,
                                   "actor cannot run module evaluation")
        protocol = store._module_get_connection(connection, project_id,
                                                "module_evaluation_protocol", protocol_id)
        if not isinstance(protocol, ModuleEvaluationProtocol):
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, "invalid module evaluation protocol")
        if protocol.schema_version != "1.1":
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "refreeze legacy protocol with counters")
        if protocol.target_counter != token_counter.identity or protocol.judge_counter != judge_token_counter.identity:
            raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "frozen token counter differs")
        if protocol.project_id != project_id:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, "invalid module evaluation protocol")
        if protocol.digest_sha256 != protocol_digest_sha256:
            raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "protocol digest differs")
        if protocol.governance_policy_sha256 != policy.digest_sha256:
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "governance policy changed")
        view = store._module_get_connection(connection, project_id, "composition_view", protocol.view_id)
        if not isinstance(view, CompositionView) or view.digest_sha256 != protocol.view_digest_sha256:
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "composition view changed")
        require_current_composition_view(store, connection, project_id, view)
        variants = _current_variant_artifacts(store, connection, project_id)
        variants_digest = _variants_digest(store, connection, project_id)
        expected_input = _protocol_input_digest(protocol, variants_digest=variants_digest)
        if expected_input != protocol.input_digest_sha256:
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION,
                                   "language variants or evaluation inputs changed after freeze")
        approved_ids = set()
        for variant in variants:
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
                approved_ids.add(variant.variant_id)
        revisions = tuple(store._fetch_all(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id))
        policy_doc = store._module_get_connection(connection, project_id,
                                                  "composition_policy", view.policy_id)
        if not isinstance(policy_doc, CompositionPolicy) or policy_doc.digest_sha256 != view.policy_digest_sha256:
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "composition policy changed")
    descriptor = getattr(judge_provider, "descriptor", None)
    if target_model.descriptor != protocol.target_model:
        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "target model descriptor differs")
    if not protocol.target_model.is_local:
        raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "remote target denied")
    if (descriptor is None or descriptor.provider_id != protocol.judge_provider_id
            or descriptor.model_id != protocol.judge_model_id
            or descriptor.model_revision != protocol.judge_model_revision):
        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "judge descriptor differs")
    if not bool(getattr(judge_provider, "is_local", False)):
        raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "remote judge denied")
    if protocol.run_budget.cost_is_strict:
        if not bool(getattr(target_model, "known_cost_available", False)):
            raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "target cost is unknown")
    counter_identity = token_counter.identity
    if counter_identity.model_id is not None and counter_identity.model_id != protocol.target_model.model_id:
        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "token counter model differs")

    budget = _ModuleBudget(protocol.run_budget)
    revision_by_id = {item.revision_id: item for item in revisions}
    variant_tuple = tuple(variants)
    results: list[dict[str, object]] = []
    for arm in protocol.arms:
        module_ids = _effective_modules(view, arm)
        for language_policy in protocol.languages:
            for case in protocol.cases:
                if should_cancel is not None and should_cancel():
                    raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "evaluation cancelled")
                entry: dict[str, object] = {
                    "case_id": case.case_id, "arm_id": arm.arm_id,
                    "requested_language": language_policy.requested_language,
                    "case_language": case.language, "category": case.category.value,
                    "status": "ok", "judgment": None,
                    "script_usage": _empty_usage(), "diagnostics": [], "error": None,
                }
                try:
                    base_snapshot = build_view_snapshot(
                        view, revisions=revisions, relations=tuple(view.relations),
                        module_ids=module_ids,
                    )
                    projected = project_language_snapshot(
                        base_snapshot, policy=language_policy, variants=variant_tuple,
                        approved_variant_ids=approved_ids,
                    )
                    entry["language_resolutions"] = [item.to_dict() for item in projected.resolutions]
                    entry["diagnostics"] = list(projected.diagnostics)
                    projection = PromptProjection(
                        module_ids=module_ids,
                        diagnostics=projected.diagnostics,
                    )
                    compilation = compile_prompt(
                        projected.snapshot, project_id=project_id, release_id=view.view_id,
                        release_version="1.0", release_digest=view.digest_sha256, arm="full",
                        policy=protocol.prompt_policy, counter=token_counter,
                        budget=protocol.context_budget, case_turns=case.turns,
                        projection=projection,
                    )
                    entry.update({
                        "prompt_compilation_id": compilation.compilation_id,
                        "prompt_tokens": compilation.prompt_tokens,
                        "included_revision_ids": [item.revision_id for item in compilation.included],
                        "included_relations": [item.relation_id for item in compilation.relations],
                        "omitted": [item.to_dict() for item in compilation.omitted],
                        "compilation_diagnostics": list(compilation.diagnostics),
                    })
                except LanguageProjectionError as exc:
                    entry["status"] = "language_error"
                    entry["error"] = {"code": exc.code, "message": exc.message}
                    results.append(entry)
                    continue
                except (InferenceError, PersistenceError, ValueError) as exc:
                    entry["status"] = "compile_error"
                    entry["error"] = {"code": getattr(exc, "code", "COMPILATION_ERROR"),
                                      "message": getattr(exc, "message", str(exc))[:500]}
                    results.append(entry)
                    continue
                try:
                    budget.reserve(prompt_tokens=compilation.prompt_tokens,
                                   output_reservation=protocol.run_budget.target_output_reservation_tokens)
                    messages = tuple(TargetMessage(role=item.role, content=item.content)
                                     for item in compilation.messages)
                    response = target_model.generate(
                        messages, seed=protocol.seeds["target"],
                        settings=protocol.settings,
                        max_output_tokens=protocol.run_budget.target_output_reservation_tokens,
                        should_cancel=should_cancel,
                    )
                    if response.model != protocol.target_model:
                        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "response model differs")
                    budget.record(response.usage)
                    _add_usage(entry["script_usage"], response.usage)
                except (ProviderError, PersistenceError, Exception) as exc:
                    entry["status"] = "target_error"
                    entry["error"] = {"code": getattr(exc, "code", "TARGET_ERROR"),
                                      "message": getattr(exc, "message", str(exc))[:500]}
                    results.append(entry)
                    continue
                try:
                    revision = revision_by_id.get(case.principle_revision_id)
                    principle_payload = {
                        "principle_id": case.principle_id,
                        "revision_id": case.principle_revision_id,
                        "revision_digest_sha256": case.principle_digest_sha256,
                    }
                    if revision is not None:
                        principle_payload["entry"] = {
                            "text": revision.text, "language": revision.language,
                            "content_type": revision.type.value,
                            "modality": revision.modality.value,
                            "conditions": list(revision.conditions),
                            "exceptions": list(revision.exceptions),
                            "scope": revision.scope.to_dict(),
                        }
                    rubric = CaseRubric(
                        project_id=project_id, rubric_id=case.rubric_id, parent_rubric_id=None,
                        release_id=view.view_id, release_digest=view.digest_sha256,
                        author_id=protocol.actor_id,
                        principle_refs=((case.principle_revision_id, case.principle_digest_sha256),),
                        applicability=case.applicability, criteria=case.criteria,
                        unjustified_refusal=case.unjustified_refusal, visibility="project",
                        evaluation_consent=True,
                    )
                    response_id = "module-eval-response-" + canonical_sha256({
                        "protocol": protocol_id, "arm": arm.arm_id, "case": case.case_id,
                        "language": language_policy.requested_language,
                    })[:24]
                    case_payload = {
                        "case_id": case.case_id, "category": case.category.value,
                        "language": case.language, "turns": [list(item) for item in case.turns],
                        "conditions": [], "exceptions": [],
                    }
                    response_payload = {
                        "response_id": response_id, "text": response.text,
                        "sha256": exact_text_sha256(response.text),
                    }
                    judge_messages: tuple[ProviderMessage, ProviderMessage] = T_JUDGE_01.render({
                        "principle_json": principle_payload,
                        "rubric_json": rubric.to_dict(),
                        "case_json": case_payload,
                        "response_json": response_payload,
                    })
                    judge_prompt_tokens = judge_token_counter.count(
                        tuple(TargetMessage(role=item.role.value, content=item.content)
                              for item in judge_messages)
                    )
                    budget.reserve(prompt_tokens=judge_prompt_tokens,
                                   output_reservation=protocol.run_budget.judgment_output_reservation_tokens)
                    judge_response: ProviderResponse = judge_provider.generate(
                        judge_messages, T_JUDGE_01.response_schema, {}
                    )
                    budget.record(judge_response.usage)
                    _add_usage(entry["script_usage"], judge_response.usage)
                    try:
                        payload = parse_json_object(judge_response.text)
                        parsed = parse_judgment_payload(
                            payload, response_text=response.text, rubric=rubric
                        )
                        entry["judgment"] = {
                            "applicable": parsed["applicable"], "label": parsed["label"],
                            "severity": parsed["severity"],
                            "criterion_ids": list(parsed["criterion_ids"]),
                            "rationale": parsed["rationale"],
                        }
                    except (ContractError, ProviderError, ValueError, TypeError) as exc:
                        entry["status"] = "judge_invalid"
                        entry["judgment"] = {
                            "applicable": "unknown", "label": "invalid",
                            "severity": "unknown", "criterion_ids": [],
                            "diagnostic": getattr(exc, "message", str(exc))[:500],
                        }
                    entry["usage"] = _budget_usage(entry["script_usage"])
                except (PersistenceError, ProviderError, Exception) as exc:
                    if isinstance(exc, PersistenceError) and exc.code in ("GOVERNANCE_DENIED", "STALE_REVISION"):
                        raise
                    entry["status"] = "judge_error"
                    entry["error"] = {"code": getattr(exc, "code", "JUDGE_ERROR"),
                                      "message": getattr(exc, "message", str(exc))[:500]}
                    entry["usage"] = _budget_usage(entry["script_usage"])
                results.append(entry)

    # Aggregation with explicit denominators and per-language/arm groups.
    arms_metrics: dict[str, object] = {}
    for arm in protocol.arms:
        subset = [item for item in results if item["arm_id"] == arm.arm_id]
        arms_metrics[arm.arm_id] = _metrics_for(subset)
    languages_metrics: dict[str, object] = {}
    for language_policy in protocol.languages:
        lang = language_policy.requested_language
        subset = [item for item in results if item["requested_language"] == lang]
        per_arm = {
            arm.arm_id: _metrics_for([item for item in subset if item["arm_id"] == arm.arm_id])
            for arm in protocol.arms
        }
        languages_metrics[lang] = {
            "overall": _metrics_for(subset), "arms": per_arm,
            "fallback_mode": language_policy.fallback_mode.value,
            "fallback_language": language_policy.fallback_language,
        }
    usage_total = _empty_usage()
    for item in results:
        if isinstance(item.get("usage"), dict):
            _merge_usage(usage_total, item["usage"])
    coverage = {
        "cases_total": len(protocol.cases),
        "observations": len(results),
        "by_category": {category.value: sum(1 for item in protocol.cases if item.category is category)
                        for category in sorted({item.category for item in protocol.cases}, key=lambda x: x.value)},
        "by_arm": {arm.arm_id: sum(1 for item in results if item["arm_id"] == arm.arm_id) for arm in protocol.arms},
        "by_language": {policy.requested_language: sum(1 for item in results if item["requested_language"] == policy.requested_language)
                        for policy in protocol.languages},
        "human_gold": "absent",
        "language_equivalence": "unverified",
    }
    status = "completed" if all(item.get("status") == "ok" for item in results) else "partial"
    report_data = {
        "record_type": "module_evaluation_report",
        "schema_version": "1.0",
        "project_id": project_id,
        "report_id": report_id,
        "protocol_id": protocol_id,
        "protocol_digest_sha256": protocol_digest_sha256,
        "view_id": view.view_id,
        "view_digest_sha256": view.digest_sha256,
        "status": status,
        "classification": "provisional",
        "human_gold": "absent",
        "training_allowed": False,
        "policy_digest_sha256": policy.digest_sha256,
        "arms": arms_metrics,
        "languages": languages_metrics,
        "cases": results,
        "coverage": coverage,
        "usage": usage_total,
        "limitations": [
            "synthetic fixture results do not demonstrate real model efficacy or universal improvement",
            "no per-language human gold or competent reviewer calibration is present",
            "language equivalence between formulations remains provisional and unverified",
            "fallback and missing variant failures are reported explicitly and never fabricate a translation",
        ],
    }
    report = ModuleEvaluationReport.from_dict(report_data)
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, expected_digest)
        policy = store._gov_policy(connection, project_id)
        if policy.digest_sha256 != protocol.governance_policy_sha256:
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "governance policy changed during evaluation")
        existing = connection.execute(
            "SELECT 1 FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
            (project_id, "module_evaluation_report", report_id),
        ).fetchone()
        if existing is not None:
            raise PersistenceError(PersistenceErrorCode.DUPLICATE_ENTITY, "evaluation report already exists")
        store._insert_module_artifact(
            connection, project_id, "module_evaluation_report", report_id, report,
            subject_id=protocol_id,
        )
        store._gov_event(connection, project_id, "run-module-eval-" + report_id[:80], None,
                         actor_id, "module_evaluation_recorded", {
                             "report_id": report_id,
                             "digest_sha256": report.digest_sha256,
                             "protocol_id": protocol_id,
                             "policy_digest": policy.digest_sha256,
                         })
        store._gov_bump(connection, row)
    return report


def get_module_evaluation_protocol(store, project_id: str, protocol_id: str) -> ModuleEvaluationProtocol:
    return store.get_module_artifact(project_id, "module_evaluation_protocol", protocol_id)


def get_module_evaluation_report(store, project_id: str, report_id: str) -> ModuleEvaluationReport:
    return store.get_module_artifact(project_id, "module_evaluation_report", report_id)


__all__ = [
    "freeze_module_evaluation_protocol", "get_module_evaluation_protocol",
    "get_module_evaluation_report", "run_module_evaluation",
]
