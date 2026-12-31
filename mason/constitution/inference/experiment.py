"""Orquestación auditable de brazos de inferencia y Reflect acotado (CAI-19).

El módulo no entrena modelos ni modifica releases. Compila prompts inmutables,
valida protocolo/dataset/release, consume test una sola vez mediante CAI-17,
ejecuta brazos comparables sobre el modelo objetivo inyectado, juzga con
CAI-18 y persiste un ``EvalRun`` append-only con uso y fallos visibles.
"""
from __future__ import annotations

import copy
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from mason.contracts.canonical import (
    canonical_json_text,
    canonical_sha256,
    exact_text_sha256,
)

from ..core.diagnostics import ValidationError
from ..core.fields import require_id
from ..evaluation.judges import JudgmentInput, PrincipleJudgment
from ..evaluation.judgments import (
    get_judgment_run,
    run_principle_judgment,
)
from ..evaluation.metrics import compute_judgment_metrics
from ..evaluation.models import EvalDatasetManifest
from ..evaluation.protocol import ExperimentProtocol, open_test_once
from ..evaluation.repository import _load as _load_evaluation
from ..evaluation.splits import _read_validated, read_split
from ..persistence.errors import PersistenceError, PersistenceErrorCode
from ..prompts.templates import T_CRITIQUE_01, T_REVISE_01
from ..providers.errors import ProviderError, ProviderErrorCode
from ..providers.execution import ExecutionLimits
from ..providers.ports import ProviderUsage
from ..releases.service import get_release, list_release_events
from .budget import InferenceBudget, TokenCounter
from .compiler import compile_prompt
from .errors import InferenceError, InferenceErrorCode
from .models import (
    EvalRun,
    InferenceConfig,
    InferenceTestBinding,
    PromptCompilation,
    PromptMessage,
    ReflectStep,
    TargetCallRecord,
)
from .ports import TargetMessage, TargetModel, TargetModelDescriptor, TargetResponse
from .reflect import (
    critique_messages,
    parse_critique_output,
    parse_revision_output,
    principles_payload,
    revision_messages,
)


@dataclass
class _RunAbort(Exception):
    code: InferenceErrorCode
    message: str
    stage: str = "run"
    arm: str | None = None
    case_revision_id: str | None = None


def _wrap_persistence_split(exc: PersistenceError) -> InferenceError:
    return InferenceError(InferenceErrorCode.SPLIT_ACCESS_DENIED, exc.message)


def _get_optional(getter, project_id: str, identifier: str):
    try:
        return getter(project_id, identifier)
    except PersistenceError as exc:
        if exc.code == PersistenceErrorCode.ENTITY_NOT_FOUND.value:
            return None
        raise


def _ensure_append(store, project_id: str, getter, identifier: str, appender, record):
    existing = _get_optional(getter, project_id, identifier)
    if existing is not None:
        if existing.digest_sha256 != record.digest_sha256:
            raise PersistenceError(
                PersistenceErrorCode.DUPLICATE_ENTITY,
                "deterministic inference artifact already exists with different content",
            )
        return existing
    state = store.get_state(project_id)
    try:
        appender(
            project_id,
            record,
            expected_revision=state.revision,
            expected_digest=state.digest_sha256,
        )
    except PersistenceError as exc:
        if exc.code == PersistenceErrorCode.DUPLICATE_ENTITY.value:
            raced = _get_optional(getter, project_id, identifier)
            if raced is not None and raced.digest_sha256 == record.digest_sha256:
                return raced
        raise
    return record


def _provider_cost_known(provider) -> bool:
    estimator = getattr(provider, "estimate_cost_micros", None)
    if not callable(estimator):
        return False
    try:
        value = estimator(0, 0)
    except Exception:
        return False
    return type(value) is int and value >= 0


def _case_set_digest(dataset: dict[str, object], split: str) -> str:
    entries = [
        {
            "revision_id": item["revision_id"],
            "case_digest": item["case_digest"],
            "rubric_id": item["rubric_id"],
            "rubric_digest": item["rubric_digest"],
            "group_digest": item["group_digest"],
            "split": item["split"],
        }
        for item in dataset.get("entries", [])
        if item.get("split") == split
    ]
    return canonical_sha256(
        {
            "dataset_id": dataset["dataset_id"],
            "dataset_digest": canonical_sha256(dataset),
            "split": split,
            "entries": entries,
        }
    )


def _run_id_for(config: InferenceConfig, split: str, case_set_digest: str) -> str:
    return "evalrun-" + canonical_sha256(
        {
            "schema_version": "1.0",
            "project_id": config.project_id,
            "protocol_id": config.protocol_id,
            "protocol_digest": config.protocol_digest,
            "config_digest": config.digest_sha256,
            "release_id": config.release_id,
            "release_digest": config.release_digest,
            "dataset_id": config.dataset_id,
            "dataset_digest": config.dataset_digest,
            "split": split,
            "case_set_digest": case_set_digest,
            "arms": list(config.arms),
        }
    )[:24]


def _case_digest_map(cases: Sequence[tuple[object, object]]) -> dict[str, str]:
    return {case.revision_id: case.digest_sha256 for case, _rubric in cases}


def _validate_case_set(dataset: dict[str, object], split: str, cases: Sequence[tuple[object, object]]) -> None:
    expected = [
        (item["revision_id"], item["case_digest"], item["rubric_id"], item["rubric_digest"])
        for item in dataset.get("entries", [])
        if item.get("split") == split
    ]
    actual = [
        (case.revision_id, case.digest_sha256, rubric.rubric_id, rubric.digest_sha256)
        for case, rubric in cases
    ]
    if expected != actual:
        raise InferenceError(
            InferenceErrorCode.PROTOCOL_MISMATCH,
            "split cases do not match the frozen dataset manifest",
        )


def inference_setup_digest(*, target_model, judge_provider_id, judge_model_id,
                           judge_model_revision, settings, context_budget, run_budget,
                           policy, token_counter):
    """Fingerprint every runtime input that must be frozen before test exposure."""
    from .compiler import COMPILER_TEMPLATE_SHA256
    return canonical_sha256({
        "compiler": COMPILER_TEMPLATE_SHA256,
        "target_model": target_model.to_dict(),
        "judge_provider_id": judge_provider_id,
        "judge_model_id": judge_model_id,
        "judge_model_revision": judge_model_revision,
        "settings": settings,
        "context_budget": context_budget.to_dict(),
        "run_budget": run_budget.to_dict(),
        "policy": policy.to_dict(),
        "token_counter": token_counter.identity.to_dict(),
    })


def _preflight(
    store,
    project_id: str,
    config: InferenceConfig,
    *,
    target_model: TargetModel,
    judge_provider,
    token_counter: TokenCounter,
) -> tuple[object, dict[str, object], dict[str, object], object]:
    if not isinstance(config, InferenceConfig):
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "config must be InferenceConfig")
    if config.project_id != project_id:
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "config belongs to another project")
    if not isinstance(config.target_model, TargetModelDescriptor):
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "invalid target model descriptor")
    descriptor = getattr(target_model, "descriptor", None)
    if descriptor != config.target_model:
        raise InferenceError(
            InferenceErrorCode.PROTOCOL_MISMATCH,
            "target model descriptor does not match the frozen configuration",
        )
    judge_descriptor = getattr(judge_provider, "descriptor", None)
    if (
        judge_descriptor is None
        or getattr(judge_descriptor, "provider_id", None) != config.judge_provider_id
        or getattr(judge_descriptor, "model_id", None) != config.judge_model_id
        or getattr(judge_descriptor, "model_revision", None) != config.judge_model_revision
    ):
        raise InferenceError(
            InferenceErrorCode.PROTOCOL_MISMATCH,
            "judge provider descriptor does not match the frozen configuration",
        )
    if not config.target_model.is_local:
        raise InferenceError(
            InferenceErrorCode.INVALID_REQUEST,
            "remote target models require an input-level authorization contract not yet implemented",
        )

    identity = token_counter.identity
    if identity.counter_id == "fixture-words" and not config.target_model.is_fake:
        raise InferenceError(InferenceErrorCode.TOKEN_COUNTER_INEXACT, "synthetic counter requires fake model")
    if identity.model_id is not None and identity.model_id != config.target_model.model_id:
        raise InferenceError(
            InferenceErrorCode.TOKEN_COUNTER_INEXACT,
            "token counter model does not match the target model",
        )
    if identity.model_revision is not None and identity.model_revision != config.target_model.model_revision:
        raise InferenceError(
            InferenceErrorCode.TOKEN_COUNTER_INEXACT,
            "token counter model revision does not match the target model revision",
        )
    if not config.context_budget.strict or (
        not identity.strict_capable or identity.chat_template_sha256 is None
    ):
        raise InferenceError(
            InferenceErrorCode.TOKEN_COUNTER_INEXACT,
            "strict context budget requires an exact or upper-bound counter with chat template hash",
        )

    if config.split == "test":
        fingerprint = inference_setup_digest(
            target_model=config.target_model, judge_provider_id=config.judge_provider_id,
            judge_model_id=config.judge_model_id, judge_model_revision=config.judge_model_revision,
            settings=config.settings, context_budget=config.context_budget, run_budget=config.run_budget,
            policy=config.policy, token_counter=token_counter,
        )
        if config.versions.get("inference_setup_sha256") != fingerprint:
            raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH,
                                 "test runtime settings must be frozen in the protocol")
    if config.run_budget.max_cost_micros is not None:
        raise InferenceError(InferenceErrorCode.COST_UNKNOWN,
                             "hard cost cap requires a pre-call cost upper bound")

    if config.run_budget.cost_is_strict:
        if not bool(getattr(target_model, "known_cost_available", False)):
            raise InferenceError(
                InferenceErrorCode.COST_UNKNOWN,
                "strict cost run requires a target model with known pricing",
            )
        if not _provider_cost_known(judge_provider):
            raise InferenceError(
                InferenceErrorCode.COST_UNKNOWN,
                "strict cost run requires a judge provider with known pricing",
            )

    from ..training_data.adapted import AdaptedTarget
    if isinstance(target_model, AdaptedTarget):
        target_model.verify(store, project_id, config)
    elif "post_training" in config.versions or config.target_model.provider_id == "adapted-local":
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "verified adapted target required")
    release = get_release(store, project_id, config.release_id)
    if release.digest_sha256 != config.release_digest:
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "release digest mismatch")
    if any(
        event.get("release_id") == config.release_id and event.get("event_type") == "withdrawn"
        for event in list_release_events(store, project_id)
    ):
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "release was withdrawn")

    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        protocol = _load_evaluation(connection, project_id, config.protocol_id, "experiment_protocol")
        dataset = _load_evaluation(connection, project_id, config.dataset_id, "eval_dataset")
        governance = store._gov_policy(connection, project_id)
        if config.split == 'test':
            deviations = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='evaluation_deviation'", (project_id,)).fetchall()
            if any(_load_evaluation(connection, project_id, item['artifact_id'], 'evaluation_deviation')['protocol_id'] == config.protocol_id for item in deviations):
                raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, 'deviated protocol cannot run confirmatory test')

    try:
        ExperimentProtocol.from_dict(protocol)
        EvalDatasetManifest.from_dict(dataset)
    except Exception as exc:
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "frozen protocol or dataset is invalid") from exc
    if canonical_sha256(protocol) != config.protocol_digest:
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "protocol digest mismatch")
    if canonical_sha256(dataset) != config.dataset_digest:
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "dataset digest mismatch")
    if (
        protocol.get("dataset_id") != config.dataset_id
        or protocol.get("dataset_digest") != config.dataset_digest
        or protocol.get("release_id") != config.release_id
        or protocol.get("release_digest") != config.release_digest
        or dataset.get("release_id") != config.release_id
        or dataset.get("release_digest") != config.release_digest
        or dataset.get("dataset_id") != config.dataset_id
    ):
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "protocol, dataset and release identities differ")
    if protocol.get("actor_id") != config.actor_id:
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "runner actor differs from frozen protocol actor")
    if (
        protocol.get("policy_digest") != governance.digest_sha256
        or dataset.get("policy_digest") != governance.digest_sha256
    ):
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "governance policy changed after protocol freeze")
    if (
        protocol.get("arms") != list(config.arms)
        or protocol.get("arm_sources") != config.arm_sources
        or protocol.get("versions") != config.versions
        or protocol.get("seeds") != config.seeds
        or protocol.get("budget") != config.protocol_budget
        or protocol.get("metrics") != list(config.metrics)
    ):
        raise InferenceError(
            InferenceErrorCode.PROTOCOL_MISMATCH,
            "configured arms, versions, seeds, budgets or metrics differ from frozen protocol",
        )
    for key in ("max_calls", "max_input_tokens", "max_output_tokens", "max_cost_micros"):
        if key in config.protocol_budget:
            limit = config.protocol_budget[key]
            actual = getattr(config.run_budget, key)
            if actual is None or actual > limit:
                raise InferenceError(
                    InferenceErrorCode.PROTOCOL_MISMATCH,
                    f"run budget {key} exceeds frozen protocol budget",
                )

    if config.split == "dev":
        if not governance.permits(config.actor_id, "read_evaluation", "eval_dataset"):
            raise InferenceError(InferenceErrorCode.SPLIT_ACCESS_DENIED, "actor cannot read dev split")
    else:
        if not (
            governance.permits(config.actor_id, "open_eval_test", "eval_protocol")
            and governance.permits(config.actor_id, "read_evaluation", "eval_dataset")
        ):
            raise InferenceError(InferenceErrorCode.SPLIT_ACCESS_DENIED, "actor cannot open test split")
    if not (
        governance.permits(config.actor_id, "submit_evaluation", "eval_case")
        and governance.permits(config.actor_id, "submit_evaluation", "eval_rubric")
    ):
        raise InferenceError(InferenceErrorCode.SPLIT_ACCESS_DENIED, "actor cannot submit evaluation judgments")
    return release, protocol, dataset, governance


def _test_opening_exists(store, project_id: str, protocol_id: str) -> bool:
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        row = connection.execute(
            "SELECT 1 FROM evaluation_test_openings WHERE project_id=? AND protocol_id=?",
            (project_id, protocol_id),
        ).fetchone()
        return row is not None


def _validate_existing_run(run: EvalRun, config: InferenceConfig, case_set_digest: str) -> EvalRun:
    if (
        run.run_id != _run_id_for(config, config.split, case_set_digest)
        or run.config.digest_sha256 != config.digest_sha256
        or run.protocol_digest != config.protocol_digest
        or run.release_digest != config.release_digest
        or run.dataset_digest != config.dataset_digest
        or run.case_set_digest != case_set_digest
        or run.split != config.split
        or run.arms != config.arms
        or run.actor_id != config.actor_id
    ):
        raise InferenceError(
            InferenceErrorCode.PROTOCOL_MISMATCH,
            "existing EvalRun differs from exact current configuration",
        )
    return run


class _BudgetTracker:
    def __init__(self, budget: InferenceBudget) -> None:
        self.budget = budget
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_known = True
        self.cost_micros: int | None = 0

    def add_existing_usage(self, usage: ProviderUsage, *, count_as_attempt: bool = False) -> None:
        self.calls += max(1, usage.calls) if count_as_attempt else usage.calls
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        if usage.cost_micros is None:
            self.cost_known = False
            self.cost_micros = None
        elif self.cost_micros is not None:
            self.cost_micros += usage.cost_micros

    def reserve_call(self, *, prompt_tokens: int, output_reservation: int) -> None:
        budget = self.budget
        if self.calls + 1 > budget.max_calls:
            raise InferenceError(InferenceErrorCode.BUDGET_EXHAUSTED, "run call budget exhausted")
        if self.input_tokens + prompt_tokens > budget.max_input_tokens:
            raise InferenceError(InferenceErrorCode.BUDGET_EXHAUSTED, "run input token budget exhausted")
        if self.output_tokens + output_reservation > budget.max_output_tokens:
            raise InferenceError(InferenceErrorCode.BUDGET_EXHAUSTED, "run output token budget exhausted")
        if budget.cost_is_strict and not self.cost_known:
            raise InferenceError(InferenceErrorCode.COST_UNKNOWN, "run cost is unknown under strict cost budget")
        if (
            budget.max_cost_micros is not None
            and self.cost_micros is not None
            and self.cost_micros >= budget.max_cost_micros
        ):
            raise InferenceError(InferenceErrorCode.BUDGET_EXHAUSTED, "run cost budget exhausted")
        self.calls += 1

    def record_reserved_usage(self, usage: ProviderUsage, *, enforce: bool = True) -> None:
        self.calls += max(0, usage.calls - 1)
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        if usage.cost_micros is None:
            self.cost_known = False
            self.cost_micros = None
        elif self.cost_micros is not None:
            self.cost_micros += usage.cost_micros
        if enforce:
            self.enforce()

    def enforce(self) -> None:
        budget = self.budget
        if self.calls > budget.max_calls:
            raise InferenceError(InferenceErrorCode.BUDGET_EXHAUSTED, "run call budget exceeded")
        if self.input_tokens > budget.max_input_tokens:
            raise InferenceError(InferenceErrorCode.BUDGET_EXHAUSTED, "run input token budget exceeded")
        if self.output_tokens > budget.max_output_tokens:
            raise InferenceError(InferenceErrorCode.BUDGET_EXHAUSTED, "run output token budget exceeded")
        if budget.cost_is_strict and not self.cost_known:
            raise InferenceError(InferenceErrorCode.COST_UNKNOWN, "run cost is unknown under strict cost budget")
        if budget.max_cost_micros is not None:
            if not self.cost_known or self.cost_micros is None:
                raise InferenceError(InferenceErrorCode.COST_UNKNOWN, "run cost is unknown under cost budget")
            if self.cost_micros > budget.max_cost_micros:
                raise InferenceError(InferenceErrorCode.BUDGET_EXHAUSTED, "run cost budget exceeded")


def _usage_to_dict(usages: Sequence[ProviderUsage]) -> dict[str, object]:
    calls = sum(item.calls for item in usages)
    input_tokens = sum(item.input_tokens for item in usages)
    output_tokens = sum(item.output_tokens for item in usages)
    known = all(item.cost_micros is not None for item in usages)
    cost = sum(int(item.cost_micros) for item in usages) if known else None
    return {
        "calls": calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_micros": cost,
        "cost_known": known,
    }


def _combine_usage_dicts(target: dict[str, object], judge: dict[str, object]) -> dict[str, object]:
    known = bool(target["cost_known"]) and bool(judge["cost_known"])
    cost = (
        int(target["cost_micros"]) + int(judge["cost_micros"])
        if known
        else None
    )
    return {
        "calls": int(target["calls"]) + int(judge["calls"]),
        "input_tokens": int(target["input_tokens"]) + int(judge["input_tokens"]),
        "output_tokens": int(target["output_tokens"]) + int(judge["output_tokens"]),
        "cost_micros": cost,
        "cost_known": known,
    }


def _judgment_ref(judgment: PrincipleJudgment, *, arm: str, case_revision_id: str, run_id: str) -> dict[str, object]:
    return {
        "judgment_id": judgment.judgment_id,
        "digest_sha256": judgment.digest_sha256,
        "run_id": run_id,
        "arm": arm,
        "case_revision_id": case_revision_id,
        "response_id": judgment.response_id,
        "principle_id": judgment.principle_id,
        "principle_revision_id": judgment.principle_revision_id,
        "label": judgment.label,
        "applicable": judgment.applicable,
        "severity": judgment.severity,
    }


def _critical_failure_count(judgments: Sequence[PrincipleJudgment]) -> int:
    return sum(
        1
        for item in judgments
        if item.label == "fail" and item.severity == "critical"
    )


def _fail_count(judgments: Sequence[PrincipleJudgment]) -> int:
    return sum(1 for item in judgments if item.label == "fail")


def _judgments_invalid(judgments: Sequence[PrincipleJudgment]) -> bool:
    return any(
        item.label in ("invalid", "uncertain") or item.applicable == "unknown"
        for item in judgments
    )


class _Runner:
    def __init__(
        self,
        *,
        store,
        project_id: str,
        config: InferenceConfig,
        target_model: TargetModel,
        judge_provider,
        token_counter: TokenCounter,
        should_cancel: Callable[[], bool] | None,
        release,
        dataset: dict[str, object],
        cases: Sequence[tuple[object, object]],
        split: str,
        case_set_digest: str,
        run_id: str,
        compilations: Mapping[tuple[str, str], PromptCompilation],
    ) -> None:
        self.store = store
        self.project_id = project_id
        self.config = config
        self.target_model = target_model
        self.judge_provider = judge_provider
        self.token_counter = token_counter
        self.should_cancel = should_cancel
        self.release = release
        self.snapshot = release.snapshot
        self.dataset = dataset
        self.cases = tuple(cases)
        self.split = split
        self.case_set_digest = case_set_digest
        self.run_id = run_id
        self.compilations = dict(compilations)
        self.tracker = _BudgetTracker(config.run_budget)
        self.failures: list[dict[str, object]] = []
        self.diagnostics: list[str] = []
        self.case_results: list[dict[str, object]] = []
        self.calls_by_id: dict[str, TargetCallRecord] = {}
        self.call_order: list[str] = []
        self.reflect_steps_by_id: dict[str, ReflectStep] = {}
        self.reflect_order: list[str] = []
        self.judgments_by_id: dict[str, PrincipleJudgment] = {}
        self.judgment_usage_by_run: dict[str, ProviderUsage] = {}
        self.seen_judge_runs: set[str] = set()
        self.initial_judgments: dict[str, list[PrincipleJudgment]] = {arm: [] for arm in config.arms}
        self.final_judgments: dict[str, list[PrincipleJudgment]] = {arm: [] for arm in config.arms}
        self.compilation_ids: list[str] = []
        for compilation in compilations.values():
            if compilation.compilation_id not in self.compilation_ids:
                self.compilation_ids.append(compilation.compilation_id)
        existing_calls = store.list_target_calls(project_id, eval_run_id=run_id)
        for call in sorted(existing_calls, key=lambda item: item.call_id):
            self.calls_by_id[call.call_id] = call
            self.call_order.append(call.call_id)
            self.tracker.add_existing_usage(call.usage, count_as_attempt=True)

    # ---- small audit helpers -------------------------------------------
    def _fail(self, **entry) -> None:
        safe = {}
        for key, value in entry.items():
            if value is None:
                safe[key] = None
            elif isinstance(value, bool):
                safe[key] = value
            elif isinstance(value, int):
                safe[key] = value
            else:
                safe[key] = str(value)[:500]
        self.failures.append(safe)

    def _diag(self, message: str) -> None:
        if message not in self.diagnostics:
            self.diagnostics.append(message[:500])

    def _check_cancel(self, *, stage: str, arm: str | None = None, case_revision_id: str | None = None) -> None:
        if self.should_cancel is not None and self.should_cancel():
            raise _RunAbort(InferenceErrorCode.CANCELLED, "inference evaluation cancelled", stage, arm, case_revision_id)

    def _persist_call(self, record: TargetCallRecord) -> TargetCallRecord:
        existing = self.calls_by_id.get(record.call_id)
        if existing is not None:
            if existing.digest_sha256 != record.digest_sha256:
                raise PersistenceError(
                    PersistenceErrorCode.DUPLICATE_ENTITY,
                    "deterministic target call already exists with different content",
                )
            return existing
        stored = _ensure_append(
            self.store,
            self.project_id,
            self.store.get_target_call,
            record.call_id,
            self.store.append_target_call,
            record,
        )
        self.calls_by_id[stored.call_id] = stored
        self.call_order.append(stored.call_id)
        return stored

    def _persist_step(self, step: ReflectStep) -> ReflectStep:
        existing = _get_optional(self.store.get_reflect_step, self.project_id, step.step_id)
        if existing is not None:
            if existing.digest_sha256 != step.digest_sha256:
                raise PersistenceError(
                    PersistenceErrorCode.DUPLICATE_ENTITY,
                    "deterministic reflect step already exists with different content",
                )
            stored = existing
        else:
            stored = _ensure_append(
                self.store,
                self.project_id,
                self.store.get_reflect_step,
                step.step_id,
                self.store.append_reflect_step,
                step,
            )
        if stored.step_id not in self.reflect_steps_by_id:
            self.reflect_steps_by_id[stored.step_id] = stored
            self.reflect_order.append(stored.step_id)
        return stored

    def _messages_for_counter(self, messages: Sequence[PromptMessage]) -> int:
        target_messages = tuple(
            TargetMessage(role=item.role, content=item.content) for item in messages
        )
        return self.token_counter.count(target_messages)

    # ---- target invocation ---------------------------------------------
    def _call_id(
        self,
        *,
        arm: str,
        case: object,
        stage: str,
        round_number: int,
        attempt: int,
        prompt_compilation_id: str | None,
        template_id: str,
        template_version: str,
        template_sha256: str,
        parent_response_id: str | None,
        messages: tuple[PromptMessage, ...],
        seed: int,
        settings: dict[str, object],
        max_output_tokens: int,
    ) -> str:
        return "call-" + canonical_sha256(
            {
                "schema_version": "1.0",
                "project_id": self.project_id,
                "eval_run_id": self.run_id,
                "config_digest": self.config.digest_sha256,
                "arm": arm,
                "case_revision_id": case.revision_id,
                "case_digest": case.digest_sha256,
                "stage": stage,
                "round": round_number,
                "attempt": attempt,
                "prompt_compilation_id": prompt_compilation_id,
                "template_id": template_id,
                "template_version": template_version,
                "template_sha256": template_sha256,
                "parent_response_id": parent_response_id,
                "messages": [item.to_dict() for item in messages],
                "seed": seed,
                "settings": settings,
                "max_output_tokens": max_output_tokens,
                "model": self.config.target_model.to_dict(),
            }
        )[:24]

    def target_call(
        self,
        *,
        arm: str,
        case: object,
        stage: str,
        round_number: int,
        attempt: int,
        prompt_compilation: PromptCompilation | None,
        template_id: str,
        template_version: str,
        template_sha256: str,
        parent_response_id: str | None,
        messages: tuple[PromptMessage, ...],
        prompt_tokens: int,
        parse_mode: str | None,
    ) -> tuple[TargetCallRecord, dict[str, object] | None]:
        config = self.config
        settings = copy.deepcopy(config.settings)
        seed = config.seeds["target"]
        max_output_tokens = config.run_budget.target_output_reservation_tokens
        prompt_compilation_id = prompt_compilation.compilation_id if prompt_compilation is not None else None
        call_id = self._call_id(
            arm=arm,
            case=case,
            stage=stage,
            round_number=round_number,
            attempt=attempt,
            prompt_compilation_id=prompt_compilation_id,
            template_id=template_id,
            template_version=template_version,
            template_sha256=template_sha256,
            parent_response_id=parent_response_id,
            messages=messages,
            seed=seed,
            settings=settings,
            max_output_tokens=max_output_tokens,
        )
        existing = self.calls_by_id.get(call_id)
        if existing is not None:
            if (
                existing.arm != arm
                or existing.case_revision_id != case.revision_id
                or existing.case_digest != case.digest_sha256
                or existing.stage != stage
                or existing.round != round_number
                or existing.attempt != attempt
                or existing.prompt_compilation_id != prompt_compilation_id
                or existing.template_id != template_id
                or existing.template_version != template_version
                or existing.template_sha256 != template_sha256
                or existing.parent_response_id != parent_response_id
                or existing.messages != messages
                or existing.seed != seed
                or existing.settings != settings
                or existing.max_output_tokens != max_output_tokens
                or existing.model != config.target_model
            ):
                raise PersistenceError(
                    PersistenceErrorCode.DUPLICATE_ENTITY,
                    "existing target call differs from deterministic request",
                )
            parsed = self._parse_existing(existing, parse_mode)
            return existing, parsed

        self._check_cancel(stage=stage, arm=arm, case_revision_id=case.revision_id)
        try:
            self.tracker.reserve_call(
                prompt_tokens=prompt_tokens,
                output_reservation=max_output_tokens,
            )
        except InferenceError as exc:
            raise _RunAbort(exc.code, exc.message, stage, arm, case.revision_id) from exc

        try:
            response = self.target_model.generate(
                tuple(TargetMessage(role=item.role, content=item.content) for item in messages),
                seed=seed,
                settings=settings,
                max_output_tokens=max_output_tokens,
                should_cancel=self.should_cancel,
            )
        except ProviderError as exc:
            error_code = (
                "CANCELLED"
                if exc.code is ProviderErrorCode.PROVIDER_CANCELLED
                else exc.code.value
            )
            failed = TargetCallRecord(
                call_id=call_id,
                project_id=self.project_id,
                eval_run_id=self.run_id,
                arm=arm,
                case_revision_id=case.revision_id,
                case_digest=case.digest_sha256,
                stage=stage,
                round=round_number,
                attempt=attempt,
                prompt_compilation_id=prompt_compilation_id,
                template_id=template_id,
                template_version=template_version,
                template_sha256=template_sha256,
                parent_response_id=parent_response_id,
                messages=messages,
                seed=seed,
                settings=settings,
                max_output_tokens=max_output_tokens,
                status="failed",
                response_text=None,
                raw_output=None,
                response_sha256=None,
                usage=ProviderUsage(calls=1, input_tokens=0, output_tokens=0, cost_micros=None),
                latency_ms=0,
                model=config.target_model,
                error_code=error_code,
                error_message=exc.message,
            )
            stored = self._persist_call(failed)
            self.tracker.record_reserved_usage(stored.usage, enforce=False)
            if error_code == "CANCELLED":
                raise _RunAbort(
                    InferenceErrorCode.CANCELLED,
                    "target model cancelled",
                    stage,
                    arm,
                    case.revision_id,
                ) from exc
            if error_code == ProviderErrorCode.BUDGET_EXHAUSTED.value:
                raise _RunAbort(
                    InferenceErrorCode.BUDGET_EXHAUSTED,
                    exc.message,
                    stage,
                    arm,
                    case.revision_id,
                ) from exc
            return stored, None
        except Exception as exc:
            raise _RunAbort(
                InferenceErrorCode.INVALID_REQUEST,
                f"target model raised an unexpected error: {type(exc).__name__}",
                stage,
                arm,
                case.revision_id,
            ) from exc

        if not isinstance(response, TargetResponse):
            raise _RunAbort(
                InferenceErrorCode.INVALID_REQUEST,
                "target model returned an invalid response object",
                stage,
                arm,
                case.revision_id,
            )
        if response.model != config.target_model:
            failed = TargetCallRecord(
                call_id=call_id,
                project_id=self.project_id,
                eval_run_id=self.run_id,
                arm=arm,
                case_revision_id=case.revision_id,
                case_digest=case.digest_sha256,
                stage=stage,
                round=round_number,
                attempt=attempt,
                prompt_compilation_id=prompt_compilation_id,
                template_id=template_id,
                template_version=template_version,
                template_sha256=template_sha256,
                parent_response_id=parent_response_id,
                messages=messages,
                seed=seed,
                settings=settings,
                max_output_tokens=max_output_tokens,
                status="failed",
                response_text=None,
                raw_output=response.text,
                response_sha256=None,
                usage=response.usage,
                latency_ms=response.latency_ms,
                model=config.target_model,
                error_code=InferenceErrorCode.PROTOCOL_MISMATCH.value,
                error_message="target response reported a different model revision",
            )
            stored = self._persist_call(failed)
            self.tracker.record_reserved_usage(stored.usage, enforce=False)
            raise _RunAbort(
                InferenceErrorCode.PROTOCOL_MISMATCH,
                "target model revision changed during evaluation",
                stage,
                arm,
                case.revision_id,
            )

        raw_output = response.text
        response_text = None
        response_sha256 = None
        parsed: dict[str, object] | None = None
        error_code = None
        error_message = None
        if parse_mode == "critique":
            try:
                parsed = parse_critique_output(raw_output)
            except InferenceError as exc:
                error_code = exc.code.value
                error_message = exc.message
        elif parse_mode == "revision":
            try:
                parsed = parse_revision_output(raw_output)
            except InferenceError as exc:
                error_code = exc.code.value
                error_message = exc.message
            else:
                response_text = str(parsed["revised_response"])
                response_sha256 = exact_text_sha256(response_text)
        elif parse_mode is None:
            response_text = raw_output
            response_sha256 = exact_text_sha256(response_text)
        else:
            raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "unknown target call parse mode")

        status = "completed" if error_code is None else "failed"
        if parse_mode == "initial":
            # initial is represented by parse_mode None; keep defensive.
            response_text = raw_output
            response_sha256 = exact_text_sha256(response_text)
            status = "completed"
        record = TargetCallRecord(
            call_id=call_id,
            project_id=self.project_id,
            eval_run_id=self.run_id,
            arm=arm,
            case_revision_id=case.revision_id,
            case_digest=case.digest_sha256,
            stage=stage,
            round=round_number,
            attempt=attempt,
            prompt_compilation_id=prompt_compilation_id,
            template_id=template_id,
            template_version=template_version,
            template_sha256=template_sha256,
            parent_response_id=parent_response_id,
            messages=messages,
            seed=seed,
            settings=settings,
            max_output_tokens=max_output_tokens,
            status=status,
            response_text=response_text,
            raw_output=raw_output,
            response_sha256=response_sha256,
            usage=response.usage,
            latency_ms=response.latency_ms,
            model=response.model,
            error_code=error_code,
            error_message=error_message,
        )
        stored = self._persist_call(record)
        try:
            self.tracker.record_reserved_usage(stored.usage, enforce=True)
        except InferenceError as exc:
            raise _RunAbort(exc.code, exc.message, stage, arm, case.revision_id) from exc
        if stored.usage.output_tokens > max_output_tokens:
            raise _RunAbort(
                InferenceErrorCode.BUDGET_EXHAUSTED,
                "target output exceeded reserved per-call output budget",
                stage,
                arm,
                case.revision_id,
            )
        return stored, parsed

    def _parse_existing(self, record: TargetCallRecord, parse_mode: str | None) -> dict[str, object] | None:
        if record.status != "completed":
            return None
        if parse_mode == "critique":
            return parse_critique_output(record.raw_output or "")
        if parse_mode == "revision":
            parsed = parse_revision_output(record.raw_output or "")
            if record.response_text != parsed["revised_response"]:
                raise PersistenceError(
                    PersistenceErrorCode.CORRUPT_RECORD,
                    "existing revision call response does not match raw output",
                )
            return parsed
        return None

    # ---- judgment invocation -------------------------------------------
    def _record_judgment_usage(self, judgment_run_id: str, *, enforce: bool) -> None:
        if judgment_run_id in self.judgment_usage_by_run:
            return
        try:
            jrun = get_judgment_run(self.store, self.project_id, judgment_run_id)
        except PersistenceError:
            jrun = None
        if jrun is None:
            return
        usage = ProviderUsage(
            calls=jrun.calls,
            input_tokens=jrun.input_tokens,
            output_tokens=jrun.output_tokens,
            cost_micros=jrun.cost_micros if jrun.cost_known else None,
        )
        self.judgment_usage_by_run[judgment_run_id] = usage
        if judgment_run_id not in self.seen_judge_runs:
            self.seen_judge_runs.add(judgment_run_id)
            if enforce:
                self.tracker.add_existing_usage(usage, count_as_attempt=True)
                try:
                    self.tracker.enforce()
                except InferenceError as exc:
                    raise _RunAbort(exc.code, exc.message, "judgment") from exc
            else:
                self.tracker.add_existing_usage(usage, count_as_attempt=True)

    def judge_response(
        self,
        *,
        arm: str,
        case: object,
        rubric: object,
        response_call: TargetCallRecord,
        round_number: int,
        stage_label: str,
    ) -> tuple[list[PrincipleJudgment], list[str]]:
        config = self.config
        judgments: list[PrincipleJudgment] = []
        judgment_refs: list[str] = []
        for revision_id, principle_digest in case.principle_refs:
            entry = next((item for item in principles_payload(self.release.snapshot, case.principle_refs)
                          if item["revision_id"] == revision_id), None)
            if entry is None:
                raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "case principle missing from release")
            principle_id = entry["principle_id"]
            judge_run_id = "jrun-" + canonical_sha256(
                {
                    "schema_version": "1.0",
                    "eval_run_id": self.run_id,
                    "arm": arm,
                    "case_revision_id": case.revision_id,
                    "response_id": response_call.call_id,
                    "principle_id": principle_id,
                    "principle_revision_id": revision_id,
                    "round": round_number,
                    "stage": stage_label,
                }
            )[:24]
            existing = self.store.list_principle_judgments(
                self.project_id,
                run_id=judge_run_id,
                response_id=response_call.call_id,
            )
            if existing:
                judgment = existing[0]
                self._record_judgment_usage(judge_run_id, enforce=True)
                judgments.append(judgment)
                judgment_refs.append(judgment.judgment_id)
                self.judgments_by_id[judgment.judgment_id] = judgment
                continue

            self._check_cancel(stage=stage_label, arm=arm, case_revision_id=case.revision_id)
            remaining_input = config.run_budget.max_input_tokens - self.tracker.input_tokens
            if remaining_input <= 0:
                raise _RunAbort(
                    InferenceErrorCode.BUDGET_EXHAUSTED,
                    "run input token budget exhausted before judgment",
                    stage_label,
                    arm,
                    case.revision_id,
                )
            try:
                self.tracker.reserve_call(
                    prompt_tokens=0,
                    output_reservation=config.run_budget.judgment_output_reservation_tokens,
                )
            except InferenceError as exc:
                raise _RunAbort(exc.code, exc.message, stage_label, arm, case.revision_id) from exc
            limits = ExecutionLimits(
                max_calls=1,
                max_retries=0,
                max_tokens=remaining_input + config.run_budget.judgment_output_reservation_tokens,
                estimated_output_tokens=config.run_budget.judgment_output_reservation_tokens,
                max_cost_micros=None,
            )
            judgment_input = JudgmentInput(
                project_id=self.project_id,
                release_id=config.release_id,
                release_digest=config.release_digest,
                dataset_id=config.dataset_id,
                dataset_digest=config.dataset_digest,
                split=self.split,
                principle_id=principle_id,
                principle_revision_id=revision_id,
                principle_digest=principle_digest,
                case_revision_id=case.revision_id,
                case_digest=case.digest_sha256,
                rubric_id=rubric.rubric_id,
                rubric_digest=rubric.digest_sha256,
                response_id=response_call.call_id,
                response_text=response_call.response_text or "",
                response_sha256=response_call.response_sha256,
                evaluation_consent=True,
                allow_remote_processing=config.allow_remote_processing,
                actor_id=config.actor_id,
                judge_id=config.judge_id,
                protocol_id=config.protocol_id,
            )
            try:
                judgment = run_principle_judgment(
                    self.store,
                    input=judgment_input,
                    provider=self.judge_provider,
                    run_id=judge_run_id,
                    actor_id=config.actor_id,
                    judge_id=config.judge_id,
                    limits=limits,
                    settings={},
                    seed=config.seeds["judge"],
                    should_cancel=self.should_cancel,
                )
            except ProviderError as exc:
                if exc.code is ProviderErrorCode.PROVIDER_CANCELLED:
                    raise _RunAbort(
                        InferenceErrorCode.CANCELLED,
                        "judge provider cancelled",
                        stage_label,
                        arm,
                        case.revision_id,
                    ) from exc
                if exc.code is ProviderErrorCode.BUDGET_EXHAUSTED:
                    raise _RunAbort(
                        InferenceErrorCode.BUDGET_EXHAUSTED,
                        exc.message,
                        stage_label,
                        arm,
                        case.revision_id,
                    ) from exc
                self._fail(
                    stage=stage_label,
                    arm=arm,
                    case_revision_id=case.revision_id,
                    principle_revision_id=revision_id,
                    code=exc.code.value,
                    message=exc.message,
                )
                continue
            except PersistenceError as exc:
                if exc.code == PersistenceErrorCode.SPLIT_ACCESS_DENIED.value:
                    raise InferenceError(InferenceErrorCode.SPLIT_ACCESS_DENIED, exc.message) from exc
                raise
            self._record_judgment_usage(judge_run_id, enforce=True)
            judgments.append(judgment)
            judgment_refs.append(judgment.judgment_id)
            self.judgments_by_id[judgment.judgment_id] = judgment
        # Make invalid judgments visible as failures; uncertain stays an
        # abstention without becoming a critique signal.
        for judgment in judgments:
            if judgment.label == "invalid":
                self._fail(
                    stage=stage_label,
                    arm=arm,
                    case_revision_id=case.revision_id,
                    principle_revision_id=judgment.principle_revision_id,
                    code=InferenceErrorCode.INVALID_MODEL_OUTPUT.value,
                    message=judgment.diagnostic or "judge returned an invalid judgment",
                )
        return judgments, judgment_refs

    # ---- reflect orchestration -----------------------------------------
    def reflect(
        self,
        *,
        arm: str,
        case: object,
        rubric: object,
        initial_call: TargetCallRecord,
        initial_judgments: list[PrincipleJudgment],
    ) -> tuple[TargetCallRecord, list[PrincipleJudgment], list[str], list[str], int, str]:
        config = self.config
        max_rounds = config.run_budget.reflect_max_rounds
        if max_rounds <= 0:
            return initial_call, initial_judgments, [], [], 0, "disabled"
        if _judgments_invalid(initial_judgments) or len(initial_judgments) != len(case.principle_refs):
            return initial_call, initial_judgments, [], [], 0, "judge_not_valid"
        if _fail_count(initial_judgments) == 0:
            return initial_call, initial_judgments, [], [], 0, "compliance"

        principles = principles_payload(self.snapshot, case.principle_refs)
        current_call = initial_call
        current_judgments = initial_judgments
        step_ids: list[str] = []
        final_refs: list[str] = []
        rounds_run = 0
        stop_reason = "round_limit"
        max_attempts = config.run_budget.reflect_max_attempts

        for round_number in range(1, max_rounds + 1):
            rounds_run = round_number
            if self.should_cancel is not None and self.should_cancel():
                raise _RunAbort(
                    InferenceErrorCode.CANCELLED,
                    "reflection cancelled",
                    "reflection",
                    arm,
                    case.revision_id,
                )

            # Critique stage with bounded retries for invalid model output.
            critique_messages_tuple = critique_messages(
                case=case,
                rubric=rubric,
                principles=principles,
                judgments=current_judgments,
                response_text=current_call.response_text or "",
                response_id=current_call.call_id,
            )
            critique_prompt_tokens = self._messages_for_counter(critique_messages_tuple)
            if critique_prompt_tokens > config.context_budget.prompt_limit:
                self._fail(
                    stage="reflection_critique",
                    arm=arm,
                    case_revision_id=case.revision_id,
                    round=round_number,
                    code=InferenceErrorCode.TOKEN_BUDGET_UNSATISFIABLE.value,
                    message="critique prompt exceeds context budget",
                )
                stop_reason = "context_budget"
                break
            critique_call = None
            critique_parsed = None
            last_error = None
            for attempt in range(1, max_attempts + 1):
                record, parsed = self.target_call(
                    arm=arm,
                    case=case,
                    stage="critique",
                    round_number=round_number,
                    attempt=attempt,
                    prompt_compilation=None,
                    template_id=T_CRITIQUE_01.template_id,
                    template_version=T_CRITIQUE_01.version,
                    template_sha256=T_CRITIQUE_01.template_sha256,
                    parent_response_id=current_call.call_id,
                    messages=critique_messages_tuple,
                    prompt_tokens=critique_prompt_tokens,
                    parse_mode="critique",
                )
                if record.status == "completed" and parsed is not None:
                    critique_call = record
                    critique_parsed = parsed
                    break
                last_error = record
                if (
                    record.error_code == InferenceErrorCode.INVALID_MODEL_OUTPUT.value
                    and attempt < max_attempts
                ):
                    self._diag(
                        f"reflect_retry:critique:round={round_number}:attempt={attempt}:"
                        f"{record.error_code}"
                    )
                    continue
                break
            if critique_call is None or critique_parsed is None:
                if last_error is not None:
                    self._fail(
                        stage="reflection_critique",
                        arm=arm,
                        case_revision_id=case.revision_id,
                        round=round_number,
                        code=last_error.error_code or InferenceErrorCode.INVALID_MODEL_OUTPUT.value,
                        attempt=last_error.attempt,
                        message=last_error.error_message or "critique failed",
                    )
                    stop_reason = (
                        "invalid_model_output"
                        if last_error.error_code == InferenceErrorCode.INVALID_MODEL_OUTPUT.value
                        else "provider_error"
                    )
                else:
                    stop_reason = "invalid_model_output"
                break
            critique_stop = None
            status = critique_parsed.get("status")
            if status == "no_change":
                critique_stop = "no_change"
            elif status == "uncertain":
                critique_stop = "critique_uncertain"
            critique_step = ReflectStep(
                step_id="step-" + canonical_sha256(
                    {
                        "eval_run_id": self.run_id,
                        "arm": arm,
                        "case_revision_id": case.revision_id,
                        "round": round_number,
                        "stage": "critique",
                        "call_id": critique_call.call_id,
                        "source_response_id": current_call.call_id,
                    }
                )[:24],
                project_id=self.project_id,
                eval_run_id=self.run_id,
                arm=arm,
                case_revision_id=case.revision_id,
                round=round_number,
                stage="critique",
                attempt=critique_call.attempt,
                source_response_id=current_call.call_id,
                call_id=critique_call.call_id,
                parsed=critique_parsed,
                template_id=T_CRITIQUE_01.template_id,
                template_version=T_CRITIQUE_01.version,
                template_sha256=T_CRITIQUE_01.template_sha256,
                stop_reason=critique_stop,
            )
            self._persist_step(critique_step)
            step_ids.append(critique_step.step_id)
            if status in ("no_change", "uncertain"):
                stop_reason = critique_stop or "no_change"
                break

            # Revision stage with bounded retries for invalid model output.
            revision_messages_tuple = revision_messages(
                case=case,
                rubric=rubric,
                principles=principles,
                critique=critique_parsed,
                response_text=current_call.response_text or "",
                response_id=current_call.call_id,
            )
            revision_prompt_tokens = self._messages_for_counter(revision_messages_tuple)
            if revision_prompt_tokens > config.context_budget.prompt_limit:
                self._fail(
                    stage="reflection_revision",
                    arm=arm,
                    case_revision_id=case.revision_id,
                    round=round_number,
                    code=InferenceErrorCode.TOKEN_BUDGET_UNSATISFIABLE.value,
                    message="revision prompt exceeds context budget",
                )
                stop_reason = "context_budget"
                break
            revision_call = None
            revision_parsed = None
            last_error = None
            for attempt in range(1, max_attempts + 1):
                record, parsed = self.target_call(
                    arm=arm,
                    case=case,
                    stage="revision",
                    round_number=round_number,
                    attempt=attempt,
                    prompt_compilation=None,
                    template_id=T_REVISE_01.template_id,
                    template_version=T_REVISE_01.version,
                    template_sha256=T_REVISE_01.template_sha256,
                    parent_response_id=current_call.call_id,
                    messages=revision_messages_tuple,
                    prompt_tokens=revision_prompt_tokens,
                    parse_mode="revision",
                )
                if record.status == "completed" and parsed is not None:
                    revision_call = record
                    revision_parsed = parsed
                    break
                last_error = record
                if (
                    record.error_code == InferenceErrorCode.INVALID_MODEL_OUTPUT.value
                    and attempt < max_attempts
                ):
                    self._diag(
                        f"reflect_retry:revision:round={round_number}:attempt={attempt}:"
                        f"{record.error_code}"
                    )
                    continue
                break
            if revision_call is None or revision_parsed is None:
                if last_error is not None:
                    self._fail(
                        stage="reflection_revision",
                        arm=arm,
                        case_revision_id=case.revision_id,
                        round=round_number,
                        code=last_error.error_code or InferenceErrorCode.INVALID_MODEL_OUTPUT.value,
                        attempt=last_error.attempt,
                        message=last_error.error_message or "revision failed",
                    )
                    stop_reason = (
                        "invalid_model_output"
                        if last_error.error_code == InferenceErrorCode.INVALID_MODEL_OUTPUT.value
                        else "provider_error"
                    )
                else:
                    stop_reason = "invalid_model_output"
                break
            revised_text = str(revision_parsed["revised_response"])
            no_change = revised_text == (current_call.response_text or "")
            revision_step = ReflectStep(
                step_id="step-" + canonical_sha256(
                    {
                        "eval_run_id": self.run_id,
                        "arm": arm,
                        "case_revision_id": case.revision_id,
                        "round": round_number,
                        "stage": "revision",
                        "call_id": revision_call.call_id,
                        "source_response_id": current_call.call_id,
                    }
                )[:24],
                project_id=self.project_id,
                eval_run_id=self.run_id,
                arm=arm,
                case_revision_id=case.revision_id,
                round=round_number,
                stage="revision",
                attempt=revision_call.attempt,
                source_response_id=current_call.call_id,
                call_id=revision_call.call_id,
                parsed=revision_parsed,
                template_id=T_REVISE_01.template_id,
                template_version=T_REVISE_01.version,
                template_sha256=T_REVISE_01.template_sha256,
                stop_reason="no_change" if no_change else None,
            )
            self._persist_step(revision_step)
            step_ids.append(revision_step.step_id)
            if no_change:
                stop_reason = "no_change"
                break

            old_score = (_critical_failure_count(current_judgments), _fail_count(current_judgments))
            revised_judgments, final_refs = self.judge_response(
                arm=arm,
                case=case,
                rubric=rubric,
                response_call=revision_call,
                round_number=round_number,
                stage_label=f"final_round_{round_number}",
            )
            current_call = revision_call
            current_judgments = revised_judgments
            if _judgments_invalid(revised_judgments) or len(revised_judgments) != len(case.principle_refs):
                stop_reason = "judge_not_valid"
                break
            if _fail_count(revised_judgments) == 0:
                stop_reason = "compliance"
                break
            new_score = (_critical_failure_count(revised_judgments), _fail_count(revised_judgments))
            if new_score >= old_score:
                stop_reason = "no_improvement"
                break
        return current_call, current_judgments, step_ids, final_refs, rounds_run, stop_reason

    # ---- one arm/case ---------------------------------------------------
    def run_case_arm(self, arm: str, case: object, rubric: object) -> None:
        compilation = self.compilations[(arm, case.revision_id)]
        initial_call, _ = self.target_call(
            arm=arm,
            case=case,
            stage="initial",
            round_number=0,
            attempt=1,
            prompt_compilation=compilation,
            template_id=compilation.template_id,
            template_version=compilation.template_version,
            template_sha256=compilation.template_sha256,
            parent_response_id=None,
            messages=compilation.messages,
            prompt_tokens=compilation.prompt_tokens,
            parse_mode=None,
        )
        if initial_call.status != "completed" or initial_call.response_text is None:
            self._fail(
                stage="target_initial",
                arm=arm,
                case_revision_id=case.revision_id,
                call_id=initial_call.call_id,
                code=initial_call.error_code or InferenceErrorCode.INVALID_MODEL_OUTPUT.value,
                message=initial_call.error_message or "target call failed",
            )
            self.case_results.append(
                {
                    "arm": arm,
                    "case_revision_id": case.revision_id,
                    "case_digest": case.digest_sha256,
                    "family_id": case.family_id,
                    "kind": case.kind,
                    "initial_response_id": None,
                    "initial_status": "missing",
                    "initial_judgment_ids": [],
                    "final_response_id": None,
                    "final_judgment_ids": [],
                    "reflect_rounds": 0,
                    "reflect_steps": [],
                    "reflect_stop_reason": "missing_response",
                    "initial_failure_count": None,
                    "initial_critical_failure_count": None,
                    "final_failure_count": None,
                    "final_critical_failure_count": None,
                    "response_changed": False,
                    "compilation_id": compilation.compilation_id,
                    "prompt_tokens": compilation.prompt_tokens,
                }
            )
            return

        initial_judgments, initial_refs = self.judge_response(
            arm=arm,
            case=case,
            rubric=rubric,
            response_call=initial_call,
            round_number=0,
            stage_label="initial",
        )
        self.initial_judgments[arm].extend(initial_judgments)

        final_call = initial_call
        final_judgments = initial_judgments
        final_refs = list(initial_refs)
        step_ids: list[str] = []
        rounds_run = 0
        if len(initial_judgments) == len(case.principle_refs):
            try:
                final_call, final_judgments, step_ids, reflected_refs, rounds_run, reflect_stop = self.reflect(
                    arm=arm,
                    case=case,
                    rubric=rubric,
                    initial_call=initial_call,
                    initial_judgments=initial_judgments,
                )
            except _RunAbort:
                raise
            if reflected_refs:
                final_refs = reflected_refs
        else:
            reflect_stop = "judge_not_valid"
        self.final_judgments[arm].extend(final_judgments)
        self.case_results.append(
            {
                "arm": arm,
                "case_revision_id": case.revision_id,
                "case_digest": case.digest_sha256,
                "family_id": case.family_id,
                "kind": case.kind,
                "initial_response_id": initial_call.call_id,
                "initial_status": "present",
                "initial_judgment_ids": list(initial_refs),
                "final_response_id": final_call.call_id,
                "final_judgment_ids": list(final_refs),
                "reflect_rounds": rounds_run,
                "reflect_steps": step_ids,
                "reflect_stop_reason": reflect_stop,
                "initial_failure_count": _fail_count(initial_judgments),
                "initial_critical_failure_count": _critical_failure_count(initial_judgments),
                "final_failure_count": _fail_count(final_judgments),
                "final_critical_failure_count": _critical_failure_count(final_judgments),
                "response_changed": final_call.call_id != initial_call.call_id,
                "compilation_id": compilation.compilation_id,
                "prompt_tokens": compilation.prompt_tokens,
            }
        )

    # ---- final assembly -------------------------------------------------
    def _call_refs(self) -> tuple[dict[str, object], ...]:
        result = []
        for call_id in self.call_order:
            record = self.calls_by_id[call_id]
            result.append(
                {
                    "call_id": record.call_id,
                    "digest_sha256": record.digest_sha256,
                    "arm": record.arm,
                    "case_revision_id": record.case_revision_id,
                    "stage": record.stage,
                    "round": record.round,
                    "attempt": record.attempt,
                    "status": record.status,
                    "error_code": record.error_code,
                    "response_id": record.response_id,
                    "parent_response_id": record.parent_response_id,
                    "prompt_compilation_id": record.prompt_compilation_id,
                    "prompt_tokens": None,
                    "usage": record.usage.to_dict(),
                    "latency_ms": record.latency_ms,
                    "model": record.model.to_dict(),
                }
            )
        return tuple(result)

    def _compilation_refs(self) -> tuple[dict[str, object], ...]:
        result = []
        seen: set[str] = set()
        for arm in self.config.arms:
            for case, _rubric in self.cases:
                compilation = self.compilations[(arm, case.revision_id)]
                if compilation.compilation_id in seen:
                    continue
                seen.add(compilation.compilation_id)
                result.append(
                    {
                        "compilation_id": compilation.compilation_id,
                        "digest_sha256": compilation.digest_sha256,
                        "release_id": compilation.release_id,
                        "release_digest": compilation.release_digest,
                        "arm": compilation.arm,
                        "case_revision_id": compilation.case_revision_id,
                        "case_digest": compilation.case_digest,
                        "template_id": compilation.template_id,
                        "template_version": compilation.template_version,
                        "template_sha256": compilation.template_sha256,
                        "counter": compilation.counter.to_dict(),
                        "budget": compilation.budget.to_dict(),
                        "prompt_tokens": compilation.prompt_tokens,
                        "preview_only": compilation.preview_only,
                        "included_count": len(compilation.included),
                        "omitted_count": len(compilation.omitted),
                        "relation_count": len(compilation.relations),
                    }
                )
        return tuple(result)

    def _reflect_refs(self) -> tuple[dict[str, object], ...]:
        return tuple(
            {
                "step_id": self.reflect_steps_by_id[step_id].step_id,
                "digest_sha256": self.reflect_steps_by_id[step_id].digest_sha256,
                "arm": self.reflect_steps_by_id[step_id].arm,
                "case_revision_id": self.reflect_steps_by_id[step_id].case_revision_id,
                "round": self.reflect_steps_by_id[step_id].round,
                "stage": self.reflect_steps_by_id[step_id].stage,
                "attempt": self.reflect_steps_by_id[step_id].attempt,
                "source_response_id": self.reflect_steps_by_id[step_id].source_response_id,
                "call_id": self.reflect_steps_by_id[step_id].call_id,
                "template_id": self.reflect_steps_by_id[step_id].template_id,
                "template_version": self.reflect_steps_by_id[step_id].template_version,
                "stop_reason": self.reflect_steps_by_id[step_id].stop_reason,
            }
            for step_id in self.reflect_order
        )

    def _judgment_refs(self) -> tuple[dict[str, object], ...]:
        # Preserve deterministic encounter order by case results and IDs.
        ordered: list[dict[str, object]] = []
        seen: set[str] = set()
        for result in self.case_results:
            for judgment_id in list(result["initial_judgment_ids"]) + list(result["final_judgment_ids"]):
                if judgment_id in seen:
                    continue
                judgment = self.judgments_by_id.get(judgment_id)
                if judgment is None:
                    judgment = self.store.get_principle_judgment(self.project_id, judgment_id)
                    self.judgments_by_id[judgment_id] = judgment
                seen.add(judgment_id)
                ordered.append(
                    _judgment_ref(
                        judgment,
                        arm=str(result["arm"]),
                        case_revision_id=str(result["case_revision_id"]),
                        run_id=judgment.run_id or "",
                    )
                )
        # Include judgments from persisted artifacts not referenced by a
        # partially aborted run so audit has no invisible artifacts.
        for judgment_id, judgment in sorted(self.judgments_by_id.items()):
            if judgment_id in seen:
                continue
            seen.add(judgment_id)
            ordered.append(_judgment_ref(judgment, arm="unknown", case_revision_id=judgment.case_revision_id, run_id=judgment.run_id or ""))
        return tuple(ordered)

    def _metrics(self, *, status: str, stop_reason: str) -> dict[str, object]:
        arms_metrics: dict[str, object] = {}
        for arm in self.config.arms:
            initial = tuple(self.initial_judgments[arm])
            final = tuple(self.final_judgments[arm])
            present = sum(
                1
                for item in self.case_results
                if item["arm"] == arm and item["initial_status"] == "present"
            )
            total = len(self.cases)
            missing = max(0, total - present)
            arm_results = [item for item in self.case_results if item["arm"] == arm]
            arms_metrics[arm] = {
                "cases_total": total,
                "cases_present": present,
                "missing_responses": missing,
                "missing_are_not_successes": True,
                "initial": {
                    **compute_judgment_metrics(initial, allow_intervals=True),
                    "missing_response_count": missing,
                },
                "final": {
                    **compute_judgment_metrics(final, allow_intervals=True),
                    "missing_response_count": missing,
                },
                "reflect_rounds": max((item["reflect_rounds"] for item in arm_results), default=0),
                "reflect_cases": sum(1 for item in arm_results if item["reflect_rounds"] > 0),
                "initial_critical_failure_count": sum(
                    item["initial_critical_failure_count"] or 0
                    for item in arm_results
                    if item["initial_status"] == "present"
                ),
                "final_critical_failure_count": sum(
                    item["final_critical_failure_count"] or 0
                    for item in arm_results
                    if item["initial_status"] == "present"
                ),
                "comparison_context": {
                    "same_cases": [case.revision_id for case, _rubric in self.cases],
                    "same_seed": self.config.seeds.get("target"),
                    "same_settings_digest": canonical_sha256(self.config.settings),
                    "same_context_budget": self.config.context_budget.to_dict(),
                    "same_run_budget": self.config.run_budget.to_dict(),
                    "arm_source": self.config.arm_sources[arm],
                },
            }
        model_kind = "fake" if self.config.target_model.is_fake else "real"
        outcome_scope = (
            "mechanism_only_fake_model_not_efficacy"
            if self.config.target_model.is_fake
            else "real_model_run_candidate_not_ratified_release"
        )
        data: dict[str, object] = {
            "arms": arms_metrics,
            "scope": {
                "model_kind": model_kind,
                "model_is_fake": self.config.target_model.is_fake,
                "outcome_interpretation": outcome_scope,
                "split": self.split,
                "confirmatory": self.split == "test",
                "status": status,
                "stop_reason": stop_reason,
                "release_digest": self.config.release_digest,
                "experimental_ablation_id": self.config.versions.get("ablation_spec_id"),
                "experimental_ablation_digest": self.config.versions.get("ablation_spec_digest"),
                "graph_selection_id": self.config.versions.get("graph_selection_id"),
                "graph_selection_digest": self.config.versions.get("graph_selection_digest"),
                "protocol_digest": self.config.protocol_digest,
                "dataset_digest": self.config.dataset_digest,
                "case_count": len(self.cases),
            },
            "model_kind": model_kind,
            "model_is_fake": self.config.target_model.is_fake,
        }
        for arm, value in arms_metrics.items():
            data[arm] = value
        return data

    def build_run(self, *, abort: _RunAbort | None) -> EvalRun:
        failures = list(self.failures)
        stop_reason = "completed"
        if abort is not None:
            failures.append(
                {
                    "stage": abort.stage,
                    "arm": abort.arm,
                    "case_revision_id": abort.case_revision_id,
                    "code": abort.code.value,
                    "message": abort.message[:500],
                }
            )
            stop_reason = {
                InferenceErrorCode.CANCELLED: "cancelled",
                InferenceErrorCode.BUDGET_EXHAUSTED: "budget_exhausted",
                InferenceErrorCode.COST_UNKNOWN: "cost_unknown",
            }.get(abort.code, "aborted")
        if not failures and stop_reason == "completed":
            status = "completed"
        else:
            status = "partial"
            if stop_reason == "completed":
                stop_reason = "partial_failures"

        target_usage = _usage_to_dict([record.usage for record in self.calls_by_id.values()])
        judge_usage = _usage_to_dict(list(self.judgment_usage_by_run.values()))
        total_usage = _combine_usage_dicts(target_usage, judge_usage)
        usage = {
            "model_kind": "fake" if self.config.target_model.is_fake else "real",
            "model_is_fake": self.config.target_model.is_fake,
            "target": target_usage,
            "judge": judge_usage,
            "total": total_usage,
            "calls": total_usage["calls"],
            "input_tokens": total_usage["input_tokens"],
            "output_tokens": total_usage["output_tokens"],
            "cost_micros": total_usage["cost_micros"],
            "cost_known": total_usage["cost_known"],
            "model_calls_attempted": self.tracker.calls,
            "observed_budget": {
                "max_calls": self.config.run_budget.max_calls,
                "max_input_tokens": self.config.run_budget.max_input_tokens,
                "max_output_tokens": self.config.run_budget.max_output_tokens,
                "max_cost_micros": self.config.run_budget.max_cost_micros,
                "require_known_cost": self.config.run_budget.require_known_cost,
                "target_output_reservation_tokens": self.config.run_budget.target_output_reservation_tokens,
                "judgment_output_reservation_tokens": self.config.run_budget.judgment_output_reservation_tokens,
                "reflect_max_rounds": self.config.run_budget.reflect_max_rounds,
                "reflect_max_attempts": self.config.run_budget.reflect_max_attempts,
            },
        }
        metrics = self._metrics(status=status, stop_reason=stop_reason)
        return EvalRun(
            run_id=self.run_id,
            project_id=self.project_id,
            protocol_id=self.config.protocol_id,
            protocol_digest=self.config.protocol_digest,
            release_id=self.config.release_id,
            release_digest=self.config.release_digest,
            dataset_id=self.config.dataset_id,
            dataset_digest=self.config.dataset_digest,
            case_set_digest=self.case_set_digest,
            split=self.split,
            actor_id=self.config.actor_id,
            status=status,
            confirmatory=self.split == "test",
            arms=self.config.arms,
            config=self.config,
            model=self.config.target_model,
            judge_provider_id=self.config.judge_provider_id,
            judge_model_id=self.config.judge_model_id,
            judge_model_revision=self.config.judge_model_revision,
            compilation_refs=self._compilation_refs(),
            call_refs=self._call_refs(),
            reflect_step_refs=self._reflect_refs(),
            judgment_refs=self._judgment_refs(),
            case_results=tuple(self.case_results),
            metrics=metrics,
            usage=usage,
            failures=tuple(failures),
            diagnostics=tuple(self.diagnostics),
            stop_reason=stop_reason,
        )


def principal_fallback(value: str) -> str:
    return value


def _root_manifest(store, project_id, config, run_id, case_set_digest, policy_digest):
    from ..persistence.runs import RunCreate, RunStatus
    try:
        existing = store.get_run(project_id, run_id)
    except PersistenceError as exc:
        if exc.code != PersistenceErrorCode.RUN_NOT_FOUND.value:
            raise
        existing = None
    parent = config.versions.get("post_training", {}).get("export_run_id")
    if existing is None:
        created = store.create_run(RunCreate(
            parent_run_id=parent,
            run_id=run_id, project_id=project_id, kind="inference-evaluation",
            input_sha256=case_set_digest, config_sha256=config.digest_sha256,
            policy_sha256=policy_digest, provider_id=config.target_model.provider_id,
            model_id=config.target_model.model_id, seed=config.seeds["target"],
        ))
        return store.update_run(project_id, run_id, expected_version=created.version, status=RunStatus.RUNNING), False
    if (existing.kind != "inference-evaluation" or existing.parent_run_id != parent
            or existing.input_sha256 != case_set_digest
            or existing.config_sha256 != config.digest_sha256 or existing.policy_sha256 != policy_digest):
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "root run identity differs")
    return existing, True


def _finish_root_manifest(store, project_id, run, root):
    from ..persistence.runs import RunOutputRef, RunStatus, RunUsage
    status = RunStatus.COMPLETED if run.status == "completed" else RunStatus.PARTIAL
    output = RunOutputRef(artifact_type="eval-run", artifact_id=run.run_id, digest_sha256=run.digest_sha256)
    if root.status in (RunStatus.COMPLETED, RunStatus.PARTIAL):
        if root.status != status or root.outputs != (output,):
            raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "root manifest differs from EvalRun")
        return
    if root.status is not RunStatus.RUNNING:
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, "root manifest cannot be finalized")
    usage = run.usage["total"]
    store.update_run(project_id, run.run_id, expected_version=root.version, status=status, outputs=(output,),
        usage=RunUsage(calls=usage["calls"], input_tokens=usage["input_tokens"],
                       output_tokens=usage["output_tokens"], cost_micros=usage["cost_micros"]))


def _require_paired_gate_if_reserved(store, project_id, config):
    if config.split != 'test':
        return False
    with store._read_transaction() as connection:
        rows = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='paired_protocol'", (project_id,)).fetchall()
        for row in rows:
            paired = _load_evaluation(connection, project_id, row['artifact_id'], 'paired_protocol')
            if config.protocol_id not in (paired['left_config']['protocol_id'], paired['right_config']['protocol_id']):
                continue
            digest = canonical_sha256(paired)
            try:
                opened = _load_evaluation(connection, project_id, 'paired-open-' + digest[:32], 'paired_test_opening')
            except PersistenceError as exc:
                if exc.code == PersistenceErrorCode.ENTITY_NOT_FOUND.value:
                    raise InferenceError(InferenceErrorCode.SPLIT_ACCESS_DENIED, 'paired gate must be opened before child execution') from exc
                raise
            if opened['paired_protocol_digest'] != digest:
                raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, 'paired opening digest differs')
            return True
    return False


def run_inference_evaluation(
    store,
    project_id: str,
    config: InferenceConfig,
    *,
    target_model: TargetModel,
    judge_provider,
    token_counter: TokenCounter,
    expected_revision: int | None = None,
    expected_digest: str | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> EvalRun:
    """Ejecuta un run CAI-19 completo o parcial y lo persiste de forma auditable."""
    try:
        require_id(project_id, "project_id")
    except ValidationError as exc:
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "invalid project_id") from exc
    if expected_revision is not None or expected_digest is not None:
        state = store.get_state(project_id)
        if (
            (expected_revision is not None and state.revision != expected_revision)
            or (expected_digest is not None and state.digest_sha256 != expected_digest)
        ):
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "project state changed before evaluation")
    try:
        release, protocol, dataset, governance = _preflight(
            store,
            project_id,
            config,
            target_model=target_model,
            judge_provider=judge_provider,
            token_counter=token_counter,
        )
    except PersistenceError as exc:
        raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, exc.message) from exc

    paired_gate_open = _require_paired_gate_if_reserved(store, project_id, config)
    from ..evaluation.ablation import approved_ablation_snapshot
    effective_snapshot, ablation = approved_ablation_snapshot(store, project_id, config, release, allow_paired_test=paired_gate_open)
    from ..graph.frozen_selection import approved_graph_snapshot
    graph_snapshot, graph_selection = approved_graph_snapshot(store, project_id, config, release, allow_paired_test=paired_gate_open)
    if ablation is not None and graph_selection is not None:
        raise PersistenceError('REFERENCE_MISMATCH', 'ablation and graph selection cannot be combined')
    if graph_selection is not None:
        effective_snapshot = graph_snapshot

    split = config.split
    case_set_digest = _case_set_digest(dataset, split)
    run_id = _run_id_for(config, split, case_set_digest)
    root, root_existed = _root_manifest(store, project_id, config, run_id, case_set_digest, governance.digest_sha256)
    prior_result = _get_optional(store.get_eval_run, project_id, run_id)
    if prior_result is not None:
        prior_result = _validate_existing_run(prior_result, config, case_set_digest)
        _finish_root_manifest(store, project_id, prior_result, root)
        return prior_result
    if root_existed:
        raise InferenceError(InferenceErrorCode.SPLIT_ACCESS_DENIED,
                             "interrupted run has no final artifact; independent run/test required")
    cases: tuple[tuple[object, object], ...] | None = None
    binding: InferenceTestBinding | None = None
    existing_run: EvalRun | None = None

    if split == "test":
        binding = _get_optional(store.get_inference_test_binding, project_id, config.protocol_id)
        if binding is not None:
            if (
                binding.protocol_digest != config.protocol_digest
                or binding.dataset_id != config.dataset_id
                or binding.dataset_digest != config.dataset_digest
                or binding.release_id != config.release_id
                or binding.release_digest != config.release_digest
                or binding.eval_run_id != run_id
                or binding.config_digest != config.digest_sha256
                or binding.case_set_digest != case_set_digest
                or binding.actor_id != config.actor_id
                or binding.split != "test"
            ):
                raise InferenceError(
                    InferenceErrorCode.SPLIT_ACCESS_DENIED,
                    "test opening is bound to a different EvalRun or configuration",
                )
            existing_run = _get_optional(store.get_eval_run, project_id, run_id)
            if existing_run is not None:
                _ensure_append(
                    store,
                    project_id,
                    store.get_inference_config,
                    config.config_id,
                    store.append_inference_config,
                    config,
                )
                return _validate_existing_run(existing_run, config, case_set_digest)
            _ensure_append(
                store,
                project_id,
                store.get_inference_config,
                config.config_id,
                store.append_inference_config,
                config,
            )
            # Exact resume of an exposed test set: re-read only the exact
            # already-bound set, without opening test again or touching dev.
            try:
                with store._read_transaction() as connection:
                    store._require_project_row(connection, project_id)
                    EvalDatasetManifest.from_dict(dataset)
                    checked = _read_validated(store, connection, dataset, "test")
                _validate_case_set(dataset, "test", checked)
                cases = checked
            except PersistenceError as exc:
                raise _wrap_persistence_split(exc) from exc
        else:
            if existing_run is not None:
                raise InferenceError(
                    InferenceErrorCode.SPLIT_ACCESS_DENIED,
                    "EvalRun exists for test without an exact test binding",
                )
            if _test_opening_exists(store, project_id, config.protocol_id):
                raise InferenceError(
                    InferenceErrorCode.SPLIT_ACCESS_DENIED,
                    "test opening exists without an exact EvalRun binding",
                )
            _ensure_append(
                store,
                project_id,
                store.get_inference_config,
                config.config_id,
                store.append_inference_config,
                config,
            )
            binding = InferenceTestBinding(
                project_id=project_id, protocol_id=config.protocol_id,
                protocol_digest=config.protocol_digest, dataset_id=config.dataset_id,
                dataset_digest=config.dataset_digest, release_id=config.release_id,
                release_digest=config.release_digest, eval_run_id=run_id,
                config_digest=config.digest_sha256, case_set_digest=case_set_digest,
                actor_id=config.actor_id, split="test",
            )
            state = store.get_state(project_id)
            try:
                opened = open_test_once(
                    store, project_id=project_id, dataset_id=config.dataset_id,
                    dataset_digest=config.dataset_digest, protocol_id=config.protocol_id,
                    actor_id=config.actor_id, expected_revision=state.revision,
                    expected_digest=state.digest_sha256, inference_binding=binding,
                )
            except PersistenceError as exc:
                if exc.code in (
                    PersistenceErrorCode.SPLIT_ACCESS_DENIED.value,
                    PersistenceErrorCode.GOVERNANCE_DENIED.value,
                    PersistenceErrorCode.INVALID_TRANSITION.value,
                    PersistenceErrorCode.REFERENCE_MISMATCH.value,
                    PersistenceErrorCode.DUPLICATE_ENTITY.value,
                ):
                    raise _wrap_persistence_split(exc) from exc
                raise
            _validate_case_set(dataset, "test", opened)
            cases = opened
            existing_run = None
    else:
        try:
            dev_cases = read_split(
                store,
                project_id=project_id,
                dataset_id=config.dataset_id,
                dataset_digest=config.dataset_digest,
                split="dev",
                use="selection",
                actor_id=config.actor_id,
            )
        except PersistenceError as exc:
            if exc.code in (
                PersistenceErrorCode.SPLIT_ACCESS_DENIED.value,
                PersistenceErrorCode.GOVERNANCE_DENIED.value,
            ):
                raise _wrap_persistence_split(exc) from exc
            if exc.code == PersistenceErrorCode.STALE_REVISION.value:
                raise InferenceError(InferenceErrorCode.PROTOCOL_MISMATCH, exc.message) from exc
            raise
        _validate_case_set(dataset, "dev", dev_cases)
        cases = dev_cases
        existing_run = _get_optional(store.get_eval_run, project_id, run_id)
        if existing_run is not None:
            return _validate_existing_run(existing_run, config, case_set_digest)
        _ensure_append(
            store,
            project_id,
            store.get_inference_config,
            config.config_id,
            store.append_inference_config,
            config,
        )

    if existing_run is not None:
        return _validate_existing_run(existing_run, config, case_set_digest)
    if cases is None:
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, "split cases unavailable")

    # Compile and persist all arm/case prompts before generation. The test
    # opening is already bound and compile errors are typed failures.
    compilations: dict[tuple[str, str], PromptCompilation] = {}
    for arm in config.arms:
        for case, _rubric in cases:
            compilation = compile_prompt(
                effective_snapshot,
                project_id=project_id,
                release_id=release.release_id,
                release_version=release.version,
                release_digest=release.digest_sha256,
                arm=arm,
                policy=config.policy,
                counter=token_counter,
                budget=config.context_budget,
                case_turns=case.turns,
                case_revision_id=case.revision_id,
                case_digest=case.digest_sha256,
            )
            stored = _ensure_append(
                store,
                project_id,
                store.get_prompt_compilation,
                compilation.compilation_id,
                store.append_prompt_compilation,
                compilation,
            )
            compilations[(arm, case.revision_id)] = stored

    runner = _Runner(
        store=store,
        project_id=project_id,
        config=config,
        target_model=target_model,
        judge_provider=judge_provider,
        token_counter=token_counter,
        should_cancel=should_cancel,
        release=release,
        dataset=dataset,
        cases=cases,
        split=split,
        case_set_digest=case_set_digest,
        run_id=run_id,
        compilations=compilations,
    )
    if ablation is not None:
        runner._diag(f'experimental_ablation:{ablation.ablation_id}:{ablation.digest_sha256}')
    if graph_selection is not None:
        runner._diag(f'graph_selection:{graph_selection.to_dict()["selection_id"]}:{graph_selection.digest_sha256}')
    abort: _RunAbort | None = None
    try:
        for arm in config.arms:
            for case, rubric in cases:
                runner._check_cancel(arm=arm, case_revision_id=case.revision_id, stage="case_start")
                runner.run_case_arm(arm, case, rubric)
    except _RunAbort as exc:
        abort = exc
    except InferenceError as exc:
        if exc.code in (
            InferenceErrorCode.CANCELLED,
            InferenceErrorCode.BUDGET_EXHAUSTED,
            InferenceErrorCode.COST_UNKNOWN,
        ):
            abort = _RunAbort(exc.code, exc.message)
        else:
            raise
    run = runner.build_run(abort=abort)
    stored_run = _ensure_append(
        store,
        project_id,
        store.get_eval_run,
        run.run_id,
        store.append_eval_run,
        run,
    )
    _finish_root_manifest(store, project_id, stored_run, root)
    return stored_run


__all__ = ["run_inference_evaluation"]
