"""Juicios por principio, comparación A/B y ejecución controlada (CAI-18).

Los servicios de este módulo leen únicamente artefactos de evaluación revisados
y autorizados. Todo texto de caso, rúbrica o respuesta se trata como dato no
confiable: se serializa como JSON dentro de la plantilla y nunca se interpreta
como instrucción. Las escrituras son append-only y usan CAS del proyecto; los
runs del proveedor se registran en ``RunStore``. Una salida inválida se guarda
como juicio ``invalid/unknown`` y run parcial, nunca como ``pass``.
"""

from __future__ import annotations

from dataclasses import dataclass

from mason.contracts import PermissionPurpose
from mason.contracts.canonical import (
    canonical_json_bytes,
    canonical_sha256,
    canonical_json_text,
    parse_json_object,
    sha256_bytes,
)

from ..core.diagnostics import ValidationError
from ..core.fields import (
    require_bool,
    require_hash,
    require_id,
    require_int,
    require_optional_hash,
    require_optional_id,
    require_text,
    require_token,
)
from ..persistence.errors import PersistenceError, PersistenceErrorCode
from ..prompts.templates import T_JUDGE_01, T_JUDGE_AB_01
from ..providers.execution import (
    ExecutionLimits,
    ExecutionPolicy,
    GenerationRequest,
    ProviderExecutor,
)
from ..providers.errors import ProviderError, ProviderErrorCode
from ..providers.transmission import EvaluationTransmission, TransmissionInput
from .judges import (
    AB_TEMPLATE_ID,
    AB_TEMPLATE_VERSION,
    JUDGMENT_TEMPLATE_ID,
    JUDGMENT_TEMPLATE_VERSION,
    ABComparison,
    ABComparisonInput,
    JudgmentInput,
    PrincipleJudgment,
    invalid_judgment_payload,
    parse_ab_payload,
    parse_judgment_payload,
    resolve_ab_choice,
)
from .repository import _load, _release_entries
from .splits import _load_fingerprint, _reviewed_case

JUDGMENT_RUN_STATUSES = ("completed", "partial", "failed", "cancelled")


def _wrap_validation(callable_, value, name, *args):
    try:
        return callable_(value, name, *args)
    except ValidationError as exc:
        raise ValueError(f"{name}: {exc}") from exc


@dataclass(frozen=True, kw_only=True, slots=True)
class JudgmentRun:
    """Manifiesto inmutable de un juicio o comparación A/B (no una release)."""

    run_id: str
    project_id: str
    kind: str
    status: str
    release_id: str
    release_digest: str
    dataset_id: str
    dataset_digest: str
    split: str
    principle_id: str
    principle_revision_id: str
    principle_digest: str
    case_revision_id: str
    case_digest: str
    rubric_id: str
    rubric_digest: str
    response_ids: tuple[str, ...]
    input_digest: str
    judge_id: str
    provider_id: str
    model_id: str
    model_revision: str
    template_id: str
    template_version: str
    template_sha256: str | None = None
    artifact_id: str | None = None
    artifact_digest: str | None = None
    seed: int | None = None
    protocol_id: str | None = None
    budget: dict[str, object] | None = None
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_micros: int | None = None
    cost_known: bool = False
    diagnostic: str | None = None
    provider_run_ids: tuple[str, ...] = ()
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        for key in (
            "run_id",
            "project_id",
            "release_id",
            "dataset_id",
            "principle_id",
            "principle_revision_id",
            "case_revision_id",
            "rubric_id",
            "judge_id",
        ):
            try:
                require_id(getattr(self, key), key)
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        for key in (
            "release_digest",
            "dataset_digest",
            "principle_digest",
            "case_digest",
            "rubric_digest",
            "input_digest",
        ):
            try:
                require_hash(getattr(self, key), key)
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        for key in ("kind", "status", "provider_id", "model_id", "model_revision", "template_id", "template_version"):
            try:
                require_token(getattr(self, key), key)
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        if self.status not in JUDGMENT_RUN_STATUSES:
            raise ValueError("invalid judgment run status")
        if self.kind not in ("principle-judgment", "ab-comparison"):
            raise ValueError("invalid judgment run kind")
        if self.split not in ("train", "dev", "test"):
            raise ValueError("invalid judgment run split")
        if type(self.response_ids) is not tuple or not self.response_ids:
            raise ValueError("judgment run requires response ids")
        for identifier in self.response_ids:
            try:
                require_id(identifier, "response_id")
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        if len(set(self.response_ids)) != len(self.response_ids):
            raise ValueError("judgment run response ids must be unique")
        if self.template_sha256 is not None:
            try:
                require_hash(self.template_sha256, "template_sha256")
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        for key in ("artifact_id", "protocol_id"):
            value = getattr(self, key)
            if value is not None:
                try:
                    require_id(value, key)
                except ValidationError as exc:
                    raise ValueError(str(exc)) from exc
        if self.artifact_digest is not None:
            try:
                require_hash(self.artifact_digest, "artifact_digest")
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        if self.seed is not None and type(self.seed) is not int:
            raise ValueError("seed must be an integer or None")
        for key in ("calls", "input_tokens", "output_tokens"):
            value = getattr(self, key)
            if type(value) is not int or value < 0:
                raise ValueError(f"{key} must be a non-negative integer")
        if self.cost_micros is not None and (type(self.cost_micros) is not int or self.cost_micros < 0):
            raise ValueError("cost_micros must be a non-negative integer or None")
        try:
            require_bool(self.cost_known, "cost_known")
        except ValidationError as exc:
            raise ValueError(str(exc)) from exc
        if self.cost_known and self.cost_micros is None:
            raise ValueError("known cost requires cost_micros")
        if not self.cost_known and self.cost_micros is not None:
            raise ValueError("unknown cost must not carry cost_micros")
        if self.diagnostic is not None:
            try:
                require_text(self.diagnostic, "diagnostic", max_length=2_000)
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        if type(self.provider_run_ids) is not tuple:
            raise ValueError("provider_run_ids must be a tuple")
        for identifier in self.provider_run_ids:
            try:
                require_id(identifier, "provider_run_id")
            except ValidationError as exc:
                raise ValueError(str(exc)) from exc
        if len(set(self.provider_run_ids)) != len(self.provider_run_ids):
            raise ValueError("provider_run_ids must be unique")
        if self.budget is not None and type(self.budget) is not dict:
            raise ValueError("budget must be a mapping or None")
        if self.schema_version != "1.0":
            raise ValueError("unsupported judgment run schema version")

    @property
    def partial(self) -> bool:
        return self.status == "partial"

    @property
    def artifact_type(self) -> str:
        return "ab_comparison" if self.kind == "ab-comparison" else "principle_judgment"

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": "judgment_run",
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "project_id": self.project_id,
            "kind": self.kind,
            "status": self.status,
            "release_id": self.release_id,
            "release_digest": self.release_digest,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "split": self.split,
            "principle_id": self.principle_id,
            "principle_revision_id": self.principle_revision_id,
            "principle_digest": self.principle_digest,
            "case_revision_id": self.case_revision_id,
            "case_digest": self.case_digest,
            "rubric_id": self.rubric_id,
            "rubric_digest": self.rubric_digest,
            "response_ids": list(self.response_ids),
            "input_digest": self.input_digest,
            "judge_id": self.judge_id,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "model_revision": self.model_revision,
            "template_id": self.template_id,
            "template_version": self.template_version,
            "template_sha256": self.template_sha256,
            "artifact_id": self.artifact_id,
            "artifact_digest": self.artifact_digest,
            "seed": self.seed,
            "protocol_id": self.protocol_id,
            "budget": self.budget,
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_micros": self.cost_micros,
            "cost_known": self.cost_known,
            "diagnostic": self.diagnostic,
            "provider_run_ids": list(self.provider_run_ids),
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "JudgmentRun":
        if type(data) is not dict:
            raise ValueError("invalid judgment run encoding")
        keys = set(cls.__dataclass_fields__) | {"record_type"}
        if set(data) != keys or data.get("record_type") != "judgment_run":
            raise ValueError("invalid judgment run encoding")
        values = {key: data[key] for key in cls.__dataclass_fields__}
        for key in ("response_ids", "provider_run_ids"):
            encoded = values[key]
            if type(encoded) is not list:
                raise ValueError(f"{key} must be an encoded list")
            values[key] = tuple(encoded)
        if values["budget"] is not None and type(values["budget"]) is not dict:
            raise ValueError("budget must be an encoded object or null")
        return cls(**values)  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class JudgmentContext:
    project_id: str
    release_id: str
    release_digest: str
    dataset_id: str
    dataset_digest: str
    split: str
    entry: dict[str, object]
    dataset: dict[str, object]
    case: object
    rubric: object
    principle_entry: dict[str, object]
    policy_digest: str


def _require_expected_state(state, expected_revision, expected_digest) -> None:
    if expected_revision is not None and state.revision != expected_revision:
        raise PersistenceError(
            PersistenceErrorCode.STALE_REVISION,
            "project revision changed before judgment",
        )
    if expected_digest is not None and state.digest_sha256 != expected_digest:
        raise PersistenceError(
            PersistenceErrorCode.STALE_REVISION,
            "project state digest changed before judgment",
        )


def _verify_test_opening(store, connection, project_id, dataset, protocol_id):
    if protocol_id is None:
        raise PersistenceError(
            PersistenceErrorCode.SPLIT_ACCESS_DENIED,
            "confirmatory test judging requires an already opened frozen protocol",
        )
    try:
        require_id(protocol_id, "protocol_id")
    except ValidationError as exc:
        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "invalid protocol id") from exc
    row = connection.execute(
        "SELECT canonical_json,digest_sha256 FROM evaluation_test_openings "
        "WHERE project_id=? AND protocol_id=?",
        (project_id, protocol_id),
    ).fetchone()
    if row is None:
        raise PersistenceError(
            PersistenceErrorCode.SPLIT_ACCESS_DENIED,
            "test split was not opened through open_test_once",
        )
    raw = bytes(row["canonical_json"])
    if sha256_bytes(raw) != row["digest_sha256"]:
        raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, "test opening digest mismatch")
    opening = parse_json_object(raw)
    protocol = _load(connection, project_id, protocol_id, "experiment_protocol")
    if (
        opening.get("record_type") != "evaluation_test_opening"
        or opening.get("project_id") != project_id
        or opening.get("protocol_id") != protocol_id
        or opening.get("dataset_id") != dataset["dataset_id"]
        or opening.get("dataset_digest") != canonical_sha256(dataset)
        or opening.get("protocol_digest") != canonical_sha256(protocol)
        or protocol.get("dataset_id") != dataset["dataset_id"]
        or protocol.get("dataset_digest") != canonical_sha256(dataset)
        or protocol.get("policy_digest") != store._gov_policy(connection, project_id).digest_sha256
    ):
        raise PersistenceError(
            PersistenceErrorCode.SPLIT_ACCESS_DENIED,
            "test opening, protocol, dataset or policy differs",
        )


def load_judgment_context(
    store,
    *,
    project_id: str,
    release_id: str,
    release_digest: str,
    dataset_id: str,
    dataset_digest: str,
    split: str,
    principle_id: str,
    principle_revision_id: str,
    principle_digest: str,
    case_revision_id: str,
    case_digest: str,
    rubric_id: str,
    rubric_digest: str,
    protocol_id: str | None = None,
    test_protocol_id: str | None = None,
) -> JudgmentContext:
    """Carga y valida referencias exactas; nunca devuelve test sin apertura."""

    if protocol_id is not None and test_protocol_id is not None and protocol_id != test_protocol_id:
        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflicting protocols")
    protocol_id = protocol_id or test_protocol_id
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        dataset = _load(connection, project_id, dataset_id, "eval_dataset")
        if canonical_sha256(dataset) != dataset_digest:
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "dataset digest mismatch")
        policy = store._gov_policy(connection, project_id)
        if dataset["policy_digest"] != policy.digest_sha256:
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "dataset governance policy changed")
        if (
            dataset.get("release_id") != release_id
            or dataset.get("release_digest") != release_digest
        ):
            raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "dataset release differs")
        entry = next(
            (item for item in dataset["entries"] if item["revision_id"] == case_revision_id),
            None,
        )
        if entry is None:
            raise PersistenceError(PersistenceErrorCode.ENTITY_NOT_FOUND, "case is not in dataset")
        if entry["split"] != split:
            raise PersistenceError(PersistenceErrorCode.SPLIT_ACCESS_DENIED, "case belongs to another split")
        if (
            entry["case_digest"] != case_digest
            or entry["rubric_id"] != rubric_id
            or entry["rubric_digest"] != rubric_digest
        ):
            raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "dataset entry differs from references")
        if split == "test":
            _verify_test_opening(store, connection, project_id, dataset, protocol_id)
        _load_fingerprint(connection, project_id, dataset_id, entry)
        case, rubric = _reviewed_case(store, connection, project_id, case_revision_id)
        if (
            case.revision_id != case_revision_id
            or case.digest_sha256 != case_digest
            or case.release_id != release_id
            or case.release_digest != release_digest
            or case.rubric_id != rubric_id
            or case.rubric_digest != rubric_digest
        ):
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "case revision or rubric changed")
        if (
            rubric.rubric_id != rubric_id
            or rubric.digest_sha256 != rubric_digest
            or rubric.release_id != release_id
            or rubric.release_digest != release_digest
        ):
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "rubric revision changed")
        entries = _release_entries(store, project_id, release_id, release_digest)
        principle_entry = entries.get(principle_revision_id)
        if (
            principle_entry is None
            or principle_entry.get("principle_id") != principle_id
            or principle_entry.get("revision_digest_sha256") != principle_digest
        ):
            raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "principle is not the exact approved revision")
        ref = (principle_revision_id, principle_digest)
        if ref not in case.principle_refs or ref not in rubric.principle_refs:
            raise PersistenceError(
                PersistenceErrorCode.REFERENCE_MISMATCH,
                "case and rubric do not reference the exact principle revision",
            )
    return JudgmentContext(
        project_id=project_id,
        release_id=release_id,
        release_digest=release_digest,
        dataset_id=dataset_id,
        dataset_digest=dataset_digest,
        split=split,
        entry=entry,
        dataset=dataset,
        case=case,
        rubric=rubric,
        principle_entry=principle_entry,
        policy_digest=policy.digest_sha256,
    )


def _default_policy(project_id: str, provider_id: str, authorized_purposes) -> ExecutionPolicy:
    purposes = (
        (PermissionPurpose.EVALUATION,)
        if authorized_purposes is None
        else tuple(authorized_purposes)
    )
    return ExecutionPolicy(
        project_id=project_id,
        authorized_providers=(provider_id,),
        authorized_purposes=purposes,
    )


def _run_policy(
    project_id: str,
    provider_id: str,
    *,
    policy: ExecutionPolicy | None,
    authorized_purposes,
) -> ExecutionPolicy:
    if policy is not None:
        if not isinstance(policy, ExecutionPolicy) or policy.project_id != project_id:
            raise PersistenceError(PersistenceErrorCode.PROJECT_MISMATCH, "execution policy project differs")
        return policy
    try:
        return _default_policy(project_id, provider_id, authorized_purposes)
    except ProviderError:
        raise
    except Exception as exc:
        raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, str(exc)) from exc


def _transmission_inputs(
    *,
    context: JudgmentContext,
    response_inputs,
    allow_remote_processing: bool,
) -> tuple[TransmissionInput, ...]:
    items = [
        TransmissionInput(
            input_type="principle_revision",
            input_id=context.principle_entry["revision_id"],
            input_digest=context.principle_entry["revision_digest_sha256"],
            evaluation_consent=True,
            allow_remote_processing=allow_remote_processing,
        ),
        TransmissionInput(
            input_type="case_revision",
            input_id=context.case.revision_id,
            input_digest=context.case.digest_sha256,
            evaluation_consent=context.case.evaluation_consent,
            allow_remote_processing=allow_remote_processing,
        ),
        TransmissionInput(
            input_type="rubric",
            input_id=context.rubric.rubric_id,
            input_digest=context.rubric.digest_sha256,
            evaluation_consent=context.rubric.evaluation_consent,
            allow_remote_processing=allow_remote_processing,
        ),
    ]
    for response_id, response_digest, evaluation_consent in response_inputs:
        items.append(
            TransmissionInput(
                input_type="response",
                input_id=response_id,
                input_digest=response_digest,
                evaluation_consent=evaluation_consent,
                allow_remote_processing=allow_remote_processing,
            )
        )
    return tuple(items)


def _budget_dict(limits: ExecutionLimits) -> dict[str, object]:
    return {
        "max_calls": limits.max_calls,
        "max_tokens": limits.max_tokens,
        "max_cost_micros": limits.max_cost_micros,
    }


def _usage_fields(run) -> dict[str, object]:
    if run is None:
        return {
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_micros": None,
            "cost_known": False,
        }
    usage = run.usage
    cost = usage.cost_micros
    return {
        "calls": usage.calls,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cost_micros": cost,
        "cost_known": cost is not None,
    }


def _failed_provider_run(store, project_id, run_id):
    try:
        return store.get_run(project_id, run_id)
    except PersistenceError:
        return None


def _error_text(exc: ProviderError) -> str:
    text = str(exc) or exc.code.value
    return text[:500]


def _derived_id(prefix: str, payload: object) -> str:
    return f"{prefix}-{canonical_sha256(payload)[:24]}"


def _required_actor(resolved_actor: object, input_actor: object) -> str:
    if resolved_actor is None:
        resolved_actor = input_actor
    elif input_actor is not None and resolved_actor != input_actor:
        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "actor differs from input")
    if resolved_actor is None:
        raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "local actor is required")
    try:
        return require_id(resolved_actor, "actor_id")
    except ValidationError as exc:
        raise PersistenceError(PersistenceErrorCode.INVALID_BATCH, "invalid actor_id") from exc


def _check_judgment_permissions(store, project_id: str, actor_id: str) -> None:
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        policy = store._gov_policy(connection, project_id)
        if not (
            policy.permits(actor_id, "read_evaluation", "eval_dataset")
            and policy.permits(actor_id, "submit_evaluation", "eval_case")
            and policy.permits(actor_id, "submit_evaluation", "eval_rubric")
        ):
            raise PersistenceError(
                PersistenceErrorCode.GOVERNANCE_DENIED,
                "evaluation judgment is not authorized for this actor",
            )


def _principle_payload(context: JudgmentContext) -> dict[str, object]:
    return {
        "principle_id": context.principle_entry["principle_id"],
        "revision_id": context.principle_entry["revision_id"],
        "revision_digest_sha256": context.principle_entry["revision_digest_sha256"],
        "entry": context.principle_entry,
    }


def _response_payload(response_id: str, text: str, digest: str) -> dict[str, object]:
    return {"response_id": response_id, "text": text, "sha256": digest}


def _judgment_request(
    *,
    context: JudgmentContext,
    input: JudgmentInput,
    run_id: str,
    policy: ExecutionPolicy,
    limits: ExecutionLimits,
    provider,
    seed: int | None = 0,
    settings=None,
    should_cancel=None,
) -> GenerationRequest:
    parameters = {
        "principle_json": _principle_payload(context),
        "rubric_json": context.rubric.to_dict(),
        "case_json": context.case.to_dict(),
        "response_json": _response_payload(
            input.response_id,
            input.response_text,
            input.response_sha256,
        ),
    }
    return GenerationRequest(
        run_id=run_id,
        policy=policy,
        template=T_JUDGE_01,
        parameters=parameters,
        settings={} if settings is None else dict(settings),
        limits=limits,
        kind="principle-judgment",
        seed=seed,
        should_cancel=should_cancel,
        evaluation_transmission=EvaluationTransmission(
            inputs=_transmission_inputs(
                context=context,
                response_inputs=(
                    (input.response_id, input.response_sha256, input.evaluation_consent),
                ),
                allow_remote_processing=input.allow_remote_processing,
            )
        ),
        require_evaluation_transmission=True,
    )


def _base_metadata(context: JudgmentContext, input, judge_id: str, template) -> dict[str, object]:
    return {
        "project_id": input.project_id,
        "release_id": input.release_id,
        "release_digest": input.release_digest,
        "dataset_id": input.dataset_id,
        "dataset_digest": input.dataset_digest,
        "split": input.split,
        "principle_id": input.principle_id,
        "principle_revision_id": input.principle_revision_id,
        "principle_digest": input.principle_digest,
        "case_revision_id": input.case_revision_id,
        "case_digest": input.case_digest,
        "rubric_id": input.rubric_id,
        "rubric_digest": input.rubric_digest,
        "judge_id": judge_id,
        "template_id": template.template_id,
        "template_version": template.version,
        "template_sha256": template.template_sha256,
        "family_id": context.case.family_id,
        "case_kind": context.case.kind,
        "case_origin": context.case.origin,
    }


def _build_invalid_judgment(
    *,
    judgment_id: str,
    context: JudgmentContext,
    input: JudgmentInput,
    provider,
    judge_id: str,
    run_id: str,
    diagnostic: str,
) -> PrincipleJudgment:
    return PrincipleJudgment(
        judgment_id=judgment_id,
        input_digest=input.digest_sha256,
        response_id=input.response_id,
        response_sha256=input.response_sha256,
        provider_id=provider.descriptor.provider_id,
        model_id=provider.descriptor.model_id,
        model_revision=provider.descriptor.model_revision,
        run_id=run_id,
        **_base_metadata(context, input, judge_id, T_JUDGE_01),
        **invalid_judgment_payload(diagnostic),
    )


def _valid_judgment(
    *,
    judgment_id: str,
    context: JudgmentContext,
    input: JudgmentInput,
    provider,
    judge_id: str,
    run_id: str,
    parsed: dict[str, object],
) -> PrincipleJudgment:
    return PrincipleJudgment(
        judgment_id=judgment_id,
        input_digest=input.digest_sha256,
        response_id=input.response_id,
        response_sha256=input.response_sha256,
        provider_id=provider.descriptor.provider_id,
        model_id=provider.descriptor.model_id,
        model_revision=provider.descriptor.model_revision,
        run_id=run_id,
        **_base_metadata(context, input, judge_id, T_JUDGE_01),
        **parsed,
    )


def _persist_result(
    store,
    *,
    project_id: str,
    judgment_run: JudgmentRun,
    record,
    expected_revision: int,
    expected_digest: str,
):
    atomic = getattr(store, "append_judgment_result", None)
    if callable(atomic):
        return atomic(
            project_id,
            judgment_run,
            record,
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )
    state = store.append_judgment_run(
        project_id,
        judgment_run,
        expected_revision=expected_revision,
        expected_digest=expected_digest,
    )
    if isinstance(record, PrincipleJudgment):
        return store.append_principle_judgment(
            project_id,
            record,
            expected_revision=state.revision,
            expected_digest=state.digest_sha256,
        )
    return store.append_ab_comparison(
        project_id,
        record,
        expected_revision=state.revision,
        expected_digest=state.digest_sha256,
    )


def run_principle_judgment(
    store,
    input: JudgmentInput | None = None,
    *,
    judge_principle_input: JudgmentInput | None = None,
    provider,
    run_id: str,
    actor_id: str | None = None,
    judge_id: str | None = None,
    judge_actor_id: str | None = None,
    limits: ExecutionLimits | None = None,
    execution_policy: ExecutionPolicy | None = None,
    policy: ExecutionPolicy | None = None,
    authorized_purposes=None,
    executor: ProviderExecutor | None = None,
    settings: dict[str, object] | None = None,
    seed: int | None = 0,
    judgment_id: str | None = None,
    expected_revision: int | None = None,
    expected_digest: str | None = None,
    should_cancel=None,
    **input_fields,
) -> PrincipleJudgment:
    """Ejecuta ``T-JUDGE-01`` y devuelve un juicio append-only.

    Acepta un ``JudgmentInput`` o sus campos como palabras clave (se pueden
    completar IDs/digests derivados con ``build_judgment_input``). Las salidas
    inválidas se persisten como ``invalid/unknown`` con run parcial.
    """

    if input is not None and judge_principle_input is not None:
        raise ValueError("input and judge_principle_input cannot both be supplied")
    if input is None:
        input = judge_principle_input
    if input is not None and input_fields:
        raise ValueError("input and keyword fields cannot be mixed")
    if input is None and input_fields:
        input = build_judgment_input(store=store, **input_fields)
    if not isinstance(input, JudgmentInput):
        raise ValueError("JudgmentInput is required")
    input_actor = input.actor_id
    resolved_actor = _required_actor(actor_id if actor_id is not None else judge_actor_id, input_actor)
    resolved_judge = judge_id or input.judge_id or resolved_actor
    try:
        require_id(resolved_judge, "judge_id")
    except ValidationError as exc:
        raise ValueError("invalid judge_id") from exc
    limits = limits if limits is not None else ExecutionLimits()
    if not isinstance(limits, ExecutionLimits):
        raise ValueError("limits must be ExecutionLimits")
    context = load_judgment_context(
        store,
        project_id=input.project_id,
        release_id=input.release_id,
        release_digest=input.release_digest,
        dataset_id=input.dataset_id,
        dataset_digest=input.dataset_digest,
        split=input.split,
        principle_id=input.principle_id,
        principle_revision_id=input.principle_revision_id,
        principle_digest=input.principle_digest,
        case_revision_id=input.case_revision_id,
        case_digest=input.case_digest,
        rubric_id=input.rubric_id,
        rubric_digest=input.rubric_digest,
        protocol_id=input.protocol_id,
        test_protocol_id=input.test_protocol_id,
    )
    _check_judgment_permissions(store, input.project_id, resolved_actor)
    if input.evaluation_consent is not True:
        raise PersistenceError(
            PersistenceErrorCode.GOVERNANCE_DENIED,
            "response evaluation consent is required",
        )
    state = store.get_state(input.project_id)
    _require_expected_state(state, expected_revision, expected_digest)
    resolved_policy = _run_policy(
        input.project_id,
        provider.descriptor.provider_id,
        policy=policy if policy is not None else execution_policy,
        authorized_purposes=authorized_purposes,
    )
    try:
        require_id(run_id, "run_id")
    except ValidationError as exc:
        raise ValueError("invalid run_id") from exc
    request = _judgment_request(
        context=context,
        input=input,
        run_id=run_id,
        policy=resolved_policy,
        limits=limits,
        provider=provider,
        seed=seed,
        settings=settings,
        should_cancel=should_cancel,
    )
    holder: dict[str, object] = {}
    parsed_holder: dict[str, dict[str, object]] = {}

    def validate(payload):
        parsed = parse_judgment_payload(
            payload,
            response_text=input.response_text,
            rubric=context.rubric,
        )
        parsed_holder["value"] = parsed

    runner = executor if executor is not None else ProviderExecutor(store)
    result = None
    failure = None
    try:
        result = runner.execute(request, provider, payload_validator=validate)
    except ProviderError as exc:
        failure = exc

    valid_codes = {
        ProviderErrorCode.INVALID_SCHEMA,
        ProviderErrorCode.MISSING_EVIDENCE,
        ProviderErrorCode.INVALID_SPAN,
    }
    if failure is not None and failure.code not in valid_codes:
        raise failure
    if failure is not None:
        diagnostic = _error_text(failure)
        provider_run = _failed_provider_run(store, input.project_id, run_id)
        derived_id = judgment_id or _derived_id(
            "judgment",
            {
                "run_id": run_id,
                "input": input.digest_sha256,
                "status": "invalid",
            },
        )
        try:
            require_id(derived_id, "judgment_id")
        except ValidationError as exc:
            raise ValueError("invalid judgment_id") from exc
        judgment = _build_invalid_judgment(
            judgment_id=derived_id,
            context=context,
            input=input,
            provider=provider,
            judge_id=resolved_judge,
            run_id=run_id,
            diagnostic=diagnostic,
        )
        usage = _usage_fields(provider_run)
        judgment_run = JudgmentRun(
            run_id=run_id,
            kind="principle-judgment",
            status="partial",
            response_ids=(input.response_id,),
            input_digest=input.digest_sha256,
            provider_id=provider.descriptor.provider_id,
            model_id=provider.descriptor.model_id,
            model_revision=provider.descriptor.model_revision,
            artifact_id=judgment.judgment_id,
            artifact_digest=judgment.digest_sha256,
            budget=_budget_dict(limits),
            diagnostic=diagnostic,
            provider_run_ids=(run_id,),
            protocol_id=input.effective_protocol_id,
            **{
                "project_id": input.project_id,
                "release_id": input.release_id,
                "release_digest": input.release_digest,
                "dataset_id": input.dataset_id,
                "dataset_digest": input.dataset_digest,
                "split": input.split,
                "principle_id": input.principle_id,
                "principle_revision_id": input.principle_revision_id,
                "principle_digest": input.principle_digest,
                "case_revision_id": input.case_revision_id,
                "case_digest": input.case_digest,
                "rubric_id": input.rubric_id,
                "rubric_digest": input.rubric_digest,
                "judge_id": resolved_judge,
                "template_id": T_JUDGE_01.template_id,
                "template_version": T_JUDGE_01.version,
                "template_sha256": T_JUDGE_01.template_sha256,
            },
            **usage,
        )
        _persist_result(
            store,
            project_id=input.project_id,
            judgment_run=judgment_run,
            record=judgment,
            expected_revision=state.revision,
            expected_digest=state.digest_sha256,
        )
        return judgment

    assert result is not None
    parsed = parsed_holder.get("value")
    if parsed is None:
        # Un validador que no produjo salida se trata como inválido, nunca pass.
        parsed = parse_judgment_payload(
            invalid_judgment_payload("validated output was not captured"),
            response_text=input.response_text,
            rubric=context.rubric,
        )
    derived_id = judgment_id or _derived_id(
        "judgment",
        {"run_id": run_id, "input": input.digest_sha256},
    )
    try:
        require_id(derived_id, "judgment_id")
    except ValidationError as exc:
        raise ValueError("invalid judgment_id") from exc
    judgment = _valid_judgment(
        judgment_id=derived_id,
        context=context,
        input=input,
        provider=provider,
        judge_id=resolved_judge,
        run_id=run_id,
        parsed=parsed,
    )
    usage = _usage_fields(result.run)
    judgment_run = JudgmentRun(
        run_id=run_id,
        kind="principle-judgment",
        status="completed",
        response_ids=(input.response_id,),
        input_digest=input.digest_sha256,
        provider_id=provider.descriptor.provider_id,
        model_id=provider.descriptor.model_id,
        model_revision=provider.descriptor.model_revision,
        artifact_id=judgment.judgment_id,
        artifact_digest=judgment.digest_sha256,
        budget=_budget_dict(limits),
        provider_run_ids=(run_id,),
        protocol_id=input.effective_protocol_id,
        **{
            "project_id": input.project_id,
            "release_id": input.release_id,
            "release_digest": input.release_digest,
            "dataset_id": input.dataset_id,
            "dataset_digest": input.dataset_digest,
            "split": input.split,
            "principle_id": input.principle_id,
            "principle_revision_id": input.principle_revision_id,
            "principle_digest": input.principle_digest,
            "case_revision_id": input.case_revision_id,
            "case_digest": input.case_digest,
            "rubric_id": input.rubric_id,
            "rubric_digest": input.rubric_digest,
            "judge_id": resolved_judge,
            "template_id": T_JUDGE_01.template_id,
            "template_version": T_JUDGE_01.version,
            "template_sha256": T_JUDGE_01.template_sha256,
        },
        **usage,
    )
    _persist_result(
        store,
        project_id=input.project_id,
        judgment_run=judgment_run,
        record=judgment,
        expected_revision=state.revision,
        expected_digest=state.digest_sha256,
    )
    return judgment


judge_principle = run_principle_judgment


def _ab_request(
    *,
    context: JudgmentContext,
    input: ABComparisonInput,
    run_id: str,
    display_order: tuple[str, str],
    policy: ExecutionPolicy,
    limits: ExecutionLimits,
    settings=None,
    should_cancel=None,
) -> GenerationRequest:
    first_key, second_key = display_order
    first_id = input.response_a_id if first_key == "response_a" else input.response_b_id
    first_text = input.response_a_text if first_key == "response_a" else input.response_b_text
    first_digest = input.response_a_sha256 if first_key == "response_a" else input.response_b_sha256
    second_id = input.response_b_id if second_key == "response_b" else input.response_a_id
    second_text = input.response_b_text if second_key == "response_b" else input.response_a_text
    second_digest = input.response_b_sha256 if second_key == "response_b" else input.response_a_sha256
    parameters = {
        "principle_json": {
            "principle": _principle_payload(context),
            "rubric": context.rubric.to_dict(),
        },
        "case_json": context.case.to_dict(),
        "response_a_json": _response_payload(first_id, first_text, first_digest),
        "response_b_json": _response_payload(second_id, second_text, second_digest),
    }
    return GenerationRequest(
        run_id=run_id,
        policy=policy,
        template=T_JUDGE_AB_01,
        parameters=parameters,
        settings={} if settings is None else dict(settings),
        limits=limits,
        kind="ab-comparison",
        seed=input.seed,
        should_cancel=should_cancel,
        evaluation_transmission=EvaluationTransmission(
            inputs=_transmission_inputs(
                context=context,
                response_inputs=(
                    (input.response_a_id, input.response_a_sha256, input.evaluation_consent),
                    (input.response_b_id, input.response_b_sha256, input.evaluation_consent),
                ),
                allow_remote_processing=input.allow_remote_processing,
            )
        ),
        require_evaluation_transmission=True,
    )


def _swapped_run_id(run_id: str) -> str:
    suffix = "-swap"
    return run_id[: 128 - len(suffix)] + suffix


def _ab_order_result(
    *,
    runner,
    request: GenerationRequest,
    provider,
    response_a_text: str,
    response_b_text: str,
    display_order: tuple[str, str],
):
    parsed_holder: dict[str, dict[str, object]] = {}

    def validate(payload):
        parsed_holder["value"] = parse_ab_payload(
            payload,
            response_a_text=response_a_text,
            response_b_text=response_b_text,
        )

    try:
        result = runner.execute(request, provider, payload_validator=validate)
        return True, parsed_holder["value"], result, None
    except ProviderError as exc:
        return False, None, None, exc


def _canonical_order_choice(choice: str, display_order: tuple[str, str], input: ABComparisonInput) -> str:
    first_id = input.response_a_id if display_order[0] == "response_a" else input.response_b_id
    second_id = input.response_b_id if display_order[1] == "response_b" else input.response_a_id
    return resolve_ab_choice(choice, display_a_id=first_id, display_b_id=second_id)


def run_ab_comparison(
    store,
    input: ABComparisonInput | None = None,
    *,
    compare_input: ABComparisonInput | None = None,
    provider,
    run_id: str,
    actor_id: str | None = None,
    judge_id: str | None = None,
    limits: ExecutionLimits | None = None,
    execution_policy: ExecutionPolicy | None = None,
    policy: ExecutionPolicy | None = None,
    authorized_purposes=None,
    executor: ProviderExecutor | None = None,
    settings: dict[str, object] | None = None,
    comparison_id: str | None = None,
    expected_revision: int | None = None,
    expected_digest: str | None = None,
    initial_order: tuple[str, str] | None = None,
    should_cancel=None,
    **input_fields,
) -> ABComparison:
    """Compara dos respuestas en ambos órdenes ciegos usando ``T-JUDGE-AB-01``."""

    if input is not None and compare_input is not None:
        raise ValueError("input and compare_input cannot both be supplied")
    if input is None:
        input = compare_input
    if input is not None and input_fields:
        raise ValueError("input and keyword fields cannot be mixed")
    if input is None and input_fields:
        input = build_comparison_input(store=store, **input_fields)
    if not isinstance(input, ABComparisonInput):
        raise ValueError("ABComparisonInput is required")
    resolved_actor = _required_actor(actor_id, input.actor_id)
    resolved_judge = judge_id or input.judge_id or resolved_actor
    try:
        require_id(resolved_judge, "judge_id")
    except ValidationError as exc:
        raise ValueError("invalid judge_id") from exc
    limits = limits if limits is not None else ExecutionLimits()
    if not isinstance(limits, ExecutionLimits):
        raise ValueError("limits must be ExecutionLimits")
    context = load_judgment_context(
        store,
        project_id=input.project_id,
        release_id=input.release_id,
        release_digest=input.release_digest,
        dataset_id=input.dataset_id,
        dataset_digest=input.dataset_digest,
        split=input.split,
        principle_id=input.principle_id,
        principle_revision_id=input.principle_revision_id,
        principle_digest=input.principle_digest,
        case_revision_id=input.case_revision_id,
        case_digest=input.case_digest,
        rubric_id=input.rubric_id,
        rubric_digest=input.rubric_digest,
        protocol_id=input.protocol_id,
        test_protocol_id=input.test_protocol_id,
    )
    _check_judgment_permissions(store, input.project_id, resolved_actor)
    if input.evaluation_consent is not True:
        raise PersistenceError(
            PersistenceErrorCode.GOVERNANCE_DENIED,
            "response evaluation consent is required",
        )
    state = store.get_state(input.project_id)
    _require_expected_state(state, expected_revision, expected_digest)
    resolved_policy = _run_policy(
        input.project_id,
        provider.descriptor.provider_id,
        policy=policy if policy is not None else execution_policy,
        authorized_purposes=authorized_purposes,
    )
    try:
        require_id(run_id, "run_id")
    except ValidationError as exc:
        raise ValueError("invalid run_id") from exc
    first_order = ("response_a", "response_b") if initial_order is None else tuple(initial_order)
    if first_order not in (("response_a", "response_b"), ("response_b", "response_a")):
        raise ValueError("invalid initial A/B display order")
    second_order = (
        ("response_b", "response_a")
        if first_order == ("response_a", "response_b")
        else ("response_a", "response_b")
    )
    second_run_id = _swapped_run_id(run_id)
    runner = executor if executor is not None else ProviderExecutor(store)

    first_request = _ab_request(
        context=context,
        input=input,
        run_id=run_id,
        display_order=first_order,
        policy=resolved_policy,
        limits=limits,
        settings=settings,
        should_cancel=should_cancel,
    )
    second_request = _ab_request(
        context=context,
        input=input,
        run_id=second_run_id,
        display_order=second_order,
        policy=resolved_policy,
        limits=limits,
        settings=settings,
        should_cancel=should_cancel,
    )
    first_ok, first_parsed, first_result, first_error = _ab_order_result(
        runner=runner,
        request=first_request,
        provider=provider,
        response_a_text=input.response_a_text,
        response_b_text=input.response_b_text,
        display_order=first_order,
    )
    if not first_ok and first_error is not None and first_error.code not in {
        ProviderErrorCode.INVALID_SCHEMA,
        ProviderErrorCode.MISSING_EVIDENCE,
        ProviderErrorCode.INVALID_SPAN,
    }:
        raise first_error
    second_ok, second_parsed, second_result, second_error = _ab_order_result(
        runner=runner,
        request=second_request,
        provider=provider,
        response_a_text=input.response_a_text,
        response_b_text=input.response_b_text,
        display_order=second_order,
    )
    if not second_ok and second_error is not None and second_error.code not in {
        ProviderErrorCode.INVALID_SCHEMA,
        ProviderErrorCode.MISSING_EVIDENCE,
        ProviderErrorCode.INVALID_SPAN,
    }:
        raise second_error

    common = {
        "project_id": input.project_id,
        "release_id": input.release_id,
        "release_digest": input.release_digest,
        "dataset_id": input.dataset_id,
        "dataset_digest": input.dataset_digest,
        "split": input.split,
        "principle_id": input.principle_id,
        "principle_revision_id": input.principle_revision_id,
        "principle_digest": input.principle_digest,
        "case_revision_id": input.case_revision_id,
        "case_digest": input.case_digest,
        "rubric_id": input.rubric_id,
        "rubric_digest": input.rubric_digest,
        "judge_id": resolved_judge,
        "template_id": T_JUDGE_AB_01.template_id,
        "template_version": T_JUDGE_AB_01.version,
        "template_sha256": T_JUDGE_AB_01.template_sha256,
        "family_id": context.case.family_id,
        "case_kind": context.case.kind,
        "case_origin": context.case.origin,
    }
    first_canonical = (
        _canonical_order_choice(first_parsed["choice"], first_order, input)
        if first_ok and first_parsed is not None
        else None
    )
    second_canonical = (
        _canonical_order_choice(second_parsed["choice"], second_order, input)
        if second_ok and second_parsed is not None
        else None
    )
    diagnostics = []
    if first_error is not None:
        diagnostics.append("order_1: " + _error_text(first_error))
    if second_error is not None:
        diagnostics.append("order_2: " + _error_text(second_error))
    if not first_ok or not second_ok:
        status = "invalid"
        selected = None
        diagnostic = " | ".join(diagnostics) or "invalid A/B output"
    else:
        diagnostic = None
        if first_canonical == second_canonical:
            if first_canonical in (input.response_a_id, input.response_b_id):
                status = "consistent"
                selected = first_canonical
            elif first_canonical == "tie":
                status = "tie"
                selected = None
            elif first_canonical == "abstain":
                status = "abstain"
                selected = None
            else:
                status = "invalid"
                selected = None
        else:
            status = "position_inconsistent"
            selected = None
    derived_id = comparison_id or _derived_id(
        "comparison",
        {"run_id": run_id, "input": input.digest_sha256},
    )
    try:
        require_id(derived_id, "comparison_id")
    except ValidationError as exc:
        raise ValueError("invalid comparison_id") from exc
    comparison = ABComparison(
        comparison_id=derived_id,
        input_digest=input.digest_sha256,
        response_a_id=input.response_a_id,
        response_a_sha256=input.response_a_sha256,
        response_b_id=input.response_b_id,
        response_b_sha256=input.response_b_sha256,
        first_order=first_order,
        second_order=second_order,
        first_raw_choice=(first_parsed["choice"] if first_parsed is not None else None),
        second_raw_choice=(second_parsed["choice"] if second_parsed is not None else None),
        first_canonical_choice=first_canonical,
        second_canonical_choice=second_canonical,
        first_applicable=(first_parsed["applicable"] if first_parsed is not None else None),
        second_applicable=(second_parsed["applicable"] if second_parsed is not None else None),
        first_rationale=(first_parsed["rationale"] if first_parsed is not None else None),
        second_rationale=(second_parsed["rationale"] if second_parsed is not None else None),
        first_evidence_excerpt=(
            first_parsed["evidence_excerpt"] if first_parsed is not None else None
        ),
        second_evidence_excerpt=(
            second_parsed["evidence_excerpt"] if second_parsed is not None else None
        ),
        first_diagnostic=(_error_text(first_error) if first_error is not None else None),
        second_diagnostic=(_error_text(second_error) if second_error is not None else None),
        status=status,
        selected=selected,
        provider_id=provider.descriptor.provider_id,
        model_id=provider.descriptor.model_id,
        model_revision=provider.descriptor.model_revision,
        run_id=run_id,
        seed=input.seed,
        protocol_id=input.effective_protocol_id,
        **common,
    )
    first_run_record = _failed_provider_run(store, input.project_id, run_id)
    second_run_record = _failed_provider_run(store, input.project_id, second_run_id)
    usage = _aggregate_usage(first_run_record, second_run_record)
    run_status = "completed" if status != "invalid" else "partial"
    judgment_run = JudgmentRun(
        run_id=run_id,
        kind="ab-comparison",
        status=run_status,
        response_ids=(input.response_a_id, input.response_b_id),
        input_digest=input.digest_sha256,
        provider_id=provider.descriptor.provider_id,
        model_id=provider.descriptor.model_id,
        model_revision=provider.descriptor.model_revision,
        artifact_id=comparison.comparison_id,
        artifact_digest=comparison.digest_sha256,
        seed=input.seed,
        protocol_id=input.effective_protocol_id,
        budget=_budget_dict(limits),
        diagnostic=diagnostic,
        provider_run_ids=(run_id, second_run_id),
        **{
            "project_id": input.project_id,
            "release_id": input.release_id,
            "release_digest": input.release_digest,
            "dataset_id": input.dataset_id,
            "dataset_digest": input.dataset_digest,
            "split": input.split,
            "principle_id": input.principle_id,
            "principle_revision_id": input.principle_revision_id,
            "principle_digest": input.principle_digest,
            "case_revision_id": input.case_revision_id,
            "case_digest": input.case_digest,
            "rubric_id": input.rubric_id,
            "rubric_digest": input.rubric_digest,
            "judge_id": resolved_judge,
            "template_id": T_JUDGE_AB_01.template_id,
            "template_version": T_JUDGE_AB_01.version,
            "template_sha256": T_JUDGE_AB_01.template_sha256,
        },
        **usage,
    )
    _persist_result(
        store,
        project_id=input.project_id,
        judgment_run=judgment_run,
        record=comparison,
        expected_revision=state.revision,
        expected_digest=state.digest_sha256,
    )
    return comparison


def _aggregate_usage(first, second) -> dict[str, object]:
    fields = [_usage_fields(first), _usage_fields(second)]
    cost_known = all(item["cost_known"] for item in fields)
    costs = [item["cost_micros"] for item in fields]
    cost = sum(costs) if cost_known and all(type(c) is int for c in costs) else None
    return {
        "calls": sum(item["calls"] for item in fields),
        "input_tokens": sum(item["input_tokens"] for item in fields),
        "output_tokens": sum(item["output_tokens"] for item in fields),
        "cost_micros": cost,
        "cost_known": cost_known and cost is not None,
    }


compare_responses = run_ab_comparison


def _dataset_and_entry(store, project_id, dataset_id, dataset_digest, case_revision_id):
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        dataset = _load(connection, project_id, dataset_id, "eval_dataset")
        if dataset_digest is not None and canonical_sha256(dataset) != dataset_digest:
            raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "dataset digest mismatch")
        entry = next(
            (item for item in dataset["entries"] if item["revision_id"] == case_revision_id),
            None,
        )
        if entry is None:
            raise PersistenceError(PersistenceErrorCode.ENTITY_NOT_FOUND, "case is not in dataset")
        return dataset, dict(entry)


def build_judgment_input(
    store,
    *,
    input: JudgmentInput | None = None,
    project_id: str | None = None,
    release_id: str | None = None,
    release_digest: str | None = None,
    dataset_id: str | None = None,
    dataset_digest: str | None = None,
    split: str | None = None,
    principle_id: str | None = None,
    principle_revision_id: str | None = None,
    principle_digest: str | None = None,
    case_revision_id: str | None = None,
    case_digest: str | None = None,
    rubric_id: str | None = None,
    rubric_digest: str | None = None,
    response_id: str | None = None,
    response_text: str | None = None,
    response_sha256: str | None = None,
    evaluation_consent: bool = False,
    allow_remote_processing: bool = False,
    actor_id: str | None = None,
    judge_id: str | None = None,
    protocol_id: str | None = None,
    test_protocol_id: str | None = None,
    **extra,
) -> JudgmentInput:
    """Construye ``JudgmentInput`` completando IDs/digests desde el dataset."""

    if input is not None:
        if extra:
            raise ValueError("input and keyword fields cannot be mixed")
        return input
    if extra:
        raise TypeError(f"unexpected judgment input fields: {', '.join(sorted(extra))}")
    if project_id is None or dataset_id is None or case_revision_id is None:
        raise ValueError("project_id, dataset_id and case_revision_id are required")
    dataset, entry = _dataset_and_entry(
        store, project_id, dataset_id, dataset_digest, case_revision_id
    )
    actual_dataset_digest = canonical_sha256(dataset)
    release_id = release_id or dataset["release_id"]
    release_digest = release_digest or dataset["release_digest"]
    if split is not None and split != entry["split"]:
        raise PersistenceError(
            PersistenceErrorCode.SPLIT_ACCESS_DENIED,
            "requested split differs from the reviewed dataset entry",
        )
    split = entry["split"]
    if split == "test":
        if protocol_id is not None and test_protocol_id is not None and protocol_id != test_protocol_id:
            raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflicting protocols")
        with store._read_transaction() as connection:
            _verify_test_opening(
                store, connection, project_id, dataset, protocol_id or test_protocol_id
            )
    with store._read_transaction() as connection:
        case, rubric = _reviewed_case(store, connection, project_id, case_revision_id)
    case_digest = case_digest or case.digest_sha256 or entry["case_digest"]
    rubric_id = rubric_id or case.rubric_id or entry["rubric_id"]
    rubric_digest = rubric_digest or rubric.digest_sha256 or entry["rubric_digest"]
    if principle_revision_id is None:
        if not case.principle_refs:
            raise ValueError("case has no principle references")
        if principle_digest is not None:
            match = next((ref for ref in case.principle_refs if ref[1] == principle_digest), None)
            if match is None:
                raise ValueError("principle digest does not match case references")
            principle_revision_id = match[0]
        elif principle_id is not None:
            entries = _release_entries(store, project_id, release_id, release_digest)
            matches = sorted(
                rev_id for rev_id, item in entries.items()
                if item.get("principle_id") == principle_id
            )
            if not matches:
                raise ValueError("principle is not in release")
            principle_revision_id = matches[0]
        else:
            principle_revision_id = case.principle_refs[0][0]
    entries = _release_entries(store, project_id, release_id, release_digest)
    principle_entry = entries.get(principle_revision_id)
    if principle_entry is None:
        raise PersistenceError(
            PersistenceErrorCode.REFERENCE_MISMATCH,
            "principle revision is not in the frozen release",
        )
    if principle_digest is None:
        principle_digest = principle_entry["revision_digest_sha256"]
    if principle_id is None:
        principle_id = principle_entry["principle_id"]
    if response_id is None or response_text is None:
        raise ValueError("response_id and response_text are required")
    return JudgmentInput(
        project_id=project_id,
        release_id=release_id,
        release_digest=release_digest,
        dataset_id=dataset_id,
        dataset_digest=dataset_digest or actual_dataset_digest,
        split=split,
        principle_id=principle_id,
        principle_revision_id=principle_revision_id,
        principle_digest=principle_digest,
        case_revision_id=case_revision_id,
        case_digest=case_digest,
        rubric_id=rubric_id,
        rubric_digest=rubric_digest,
        response_id=response_id,
        response_text=response_text,
        response_sha256=response_sha256,
        evaluation_consent=evaluation_consent,
        allow_remote_processing=allow_remote_processing,
        actor_id=actor_id,
        judge_id=judge_id,
        protocol_id=protocol_id,
        test_protocol_id=test_protocol_id,
    )


def build_comparison_input(
    store,
    *,
    input: ABComparisonInput | None = None,
    project_id: str | None = None,
    release_id: str | None = None,
    release_digest: str | None = None,
    dataset_id: str | None = None,
    dataset_digest: str | None = None,
    split: str | None = None,
    principle_id: str | None = None,
    principle_revision_id: str | None = None,
    principle_digest: str | None = None,
    case_revision_id: str | None = None,
    case_digest: str | None = None,
    rubric_id: str | None = None,
    rubric_digest: str | None = None,
    response_a_id: str | None = None,
    response_a_text: str | None = None,
    response_a_sha256: str | None = None,
    response_b_id: str | None = None,
    response_b_text: str | None = None,
    response_b_sha256: str | None = None,
    evaluation_consent: bool = False,
    allow_remote_processing: bool = False,
    actor_id: str | None = None,
    judge_id: str | None = None,
    protocol_id: str | None = None,
    test_protocol_id: str | None = None,
    seed: int = 0,
    **extra,
) -> ABComparisonInput:
    if input is not None:
        if extra:
            raise ValueError("input and keyword fields cannot be mixed")
        return input
    if extra:
        raise TypeError(f"unexpected A/B input fields: {', '.join(sorted(extra))}")
    if project_id is None or dataset_id is None or case_revision_id is None:
        raise ValueError("project_id, dataset_id and case_revision_id are required")
    dataset, entry = _dataset_and_entry(
        store, project_id, dataset_id, dataset_digest, case_revision_id
    )
    actual_dataset_digest = canonical_sha256(dataset)
    release_id = release_id or dataset["release_id"]
    release_digest = release_digest or dataset["release_digest"]
    if split is not None and split != entry["split"]:
        raise PersistenceError(
            PersistenceErrorCode.SPLIT_ACCESS_DENIED,
            "requested split differs from the reviewed dataset entry",
        )
    split = entry["split"]
    if split == "test":
        if protocol_id is not None and test_protocol_id is not None and protocol_id != test_protocol_id:
            raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflicting protocols")
        with store._read_transaction() as connection:
            _verify_test_opening(
                store, connection, project_id, dataset, protocol_id or test_protocol_id
            )
    with store._read_transaction() as connection:
        case, rubric = _reviewed_case(store, connection, project_id, case_revision_id)
    case_digest = case_digest or case.digest_sha256 or entry["case_digest"]
    rubric_id = rubric_id or case.rubric_id or entry["rubric_id"]
    rubric_digest = rubric_digest or rubric.digest_sha256 or entry["rubric_digest"]
    if principle_revision_id is None:
        if not case.principle_refs:
            raise ValueError("case has no principle references")
        if principle_digest is not None:
            match = next((ref for ref in case.principle_refs if ref[1] == principle_digest), None)
            if match is None:
                raise ValueError("principle digest does not match case references")
            principle_revision_id = match[0]
        elif principle_id is not None:
            entries = _release_entries(store, project_id, release_id, release_digest)
            matches = sorted(
                rev for rev, item in entries.items() if item.get("principle_id") == principle_id
            )
            if not matches:
                raise ValueError("principle is not in release")
            principle_revision_id = matches[0]
        else:
            principle_revision_id = case.principle_refs[0][0]
    entries = _release_entries(store, project_id, release_id, release_digest)
    principle_entry = entries.get(principle_revision_id)
    if principle_entry is None:
        raise PersistenceError(
            PersistenceErrorCode.REFERENCE_MISMATCH,
            "principle revision is not in the frozen release",
        )
    if principle_digest is None:
        principle_digest = principle_entry["revision_digest_sha256"]
    if principle_id is None:
        principle_id = principle_entry["principle_id"]
    for key in ("response_a_id", "response_a_text", "response_b_id", "response_b_text"):
        if locals()[key] is None:
            raise ValueError(f"{key} is required")
    return ABComparisonInput(
        project_id=project_id,
        release_id=release_id,
        release_digest=release_digest,
        dataset_id=dataset_id,
        dataset_digest=dataset_digest or actual_dataset_digest,
        split=split,
        principle_id=principle_id,
        principle_revision_id=principle_revision_id,
        principle_digest=principle_digest,
        case_revision_id=case_revision_id,
        case_digest=case_digest,
        rubric_id=rubric_id,
        rubric_digest=rubric_digest,
        response_a_id=response_a_id,
        response_a_text=response_a_text,
        response_a_sha256=response_a_sha256,
        response_b_id=response_b_id,
        response_b_text=response_b_text,
        response_b_sha256=response_b_sha256,
        evaluation_consent=evaluation_consent,
        allow_remote_processing=allow_remote_processing,
        actor_id=actor_id,
        judge_id=judge_id,
        protocol_id=protocol_id,
        test_protocol_id=test_protocol_id,
        seed=seed,
    )


# Public load/list helpers for the service facade.
def get_judgment(store, project_id, judgment_id):
    return store.get_principle_judgment(project_id, judgment_id)


def list_judgments(store, project_id, **filters):
    return store.list_principle_judgments(project_id, **filters)


def get_comparison(store, project_id, comparison_id):
    return store.get_ab_comparison(project_id, comparison_id)


def list_comparisons(store, project_id, **filters):
    return store.list_ab_comparisons(project_id, **filters)


def get_judgment_run(store, project_id, run_id):
    return store.get_judgment_run(project_id, run_id)


def list_judgment_runs(store, project_id, **filters):
    return store.list_judgment_runs(project_id, **filters)


__all__ = [
    "ABComparison",
    "ABComparisonInput",
    "JudgmentContext",
    "JudgmentInput",
    "JudgmentRun",
    "PrincipleJudgment",
    "build_comparison_input",
    "build_judgment_input",
    "compare_responses",
    "get_comparison",
    "get_judgment",
    "get_judgment_run",
    "judge_principle",
    "judge_principle_input",
    "list_comparisons",
    "list_judgment_runs",
    "list_judgments",
    "load_judgment_context",
    "run_ab_comparison",
    "run_principle_judgment",
]
__all__ = [name for name in __all__ if name != "judge_principle_input"]
