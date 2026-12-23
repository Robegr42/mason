"""Modelo y comandos del manifiesto de ejecución (RunStore, CAI-02).

El manifiesto guarda identidades, hashes, estado, salidas, uso y diagnósticos.
No define campos para claves, tokens u otros secretos; la serialización es
estricta y rechaza campos desconocidos.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import ClassVar

from mason.contracts.canonical import (
    SCHEMA_VERSION,
    canonical_json_bytes,
    parse_json_object,
    sha256_bytes,
)
from mason.contracts.errors import ContractError

from ..core.diagnostics import Diagnostic, ValidationError
from ..core.fields import (
    check_record_type,
    ensure_exact_fields,
    ensure_mapping,
    field_names,
    json_enum,
    json_int,
    json_list,
    json_optional_str,
    json_str,
    require_enum,
    require_hash,
    require_id,
    require_instance,
    require_int,
    require_optional_hash,
    require_optional_id,
    require_optional_token,
    require_schema_version,
    require_timestamp,
    require_token,
    require_tuple,
)
from .errors import PersistenceError, PersistenceErrorCode


class RunStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


RUN_STATUS_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.PENDING: frozenset(
        {RunStatus.RUNNING, RunStatus.PAUSED, RunStatus.FAILED, RunStatus.CANCELLED}
    ),
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.PAUSED,
            RunStatus.COMPLETED,
            RunStatus.PARTIAL,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        }
    ),
    RunStatus.PAUSED: frozenset(
        {RunStatus.RUNNING, RunStatus.FAILED, RunStatus.CANCELLED}
    ),
    RunStatus.COMPLETED: frozenset(),
    RunStatus.PARTIAL: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
}


def _wrap_validation(callable, *args, **kwargs):
    try:
        return callable(*args, **kwargs)
    except ValidationError as exc:
        raise PersistenceError(
            PersistenceErrorCode.INVALID_RUN_RECORD,
            "; ".join(f"{item.code}: {item.message}" for item in exc.diagnostics),
            diagnostics=exc.diagnostics,
        ) from exc


def _require_non_negative(value: object, field_name: str) -> int:
    checked = _wrap_validation(require_int, value, field_name)
    if checked < 0:
        raise PersistenceError(
            PersistenceErrorCode.INVALID_RUN_RECORD,
            f"{field_name} must be >= 0",
        )
    return checked


@dataclass(frozen=True, kw_only=True, slots=True)
class RunUsage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_micros: int | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "run_usage"

    def __post_init__(self) -> None:
        _wrap_validation(require_schema_version, self.schema_version)
        _require_non_negative(self.calls, "calls")
        _require_non_negative(self.input_tokens, "input_tokens")
        _require_non_negative(self.output_tokens, "output_tokens")
        if self.cost_micros is not None:
            _require_non_negative(self.cost_micros, "cost_micros")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_micros": self.cost_micros,
        }

    @classmethod
    def from_dict(cls, data: object) -> RunUsage:
        try:
            mapping = ensure_mapping(data)
            ensure_exact_fields(mapping, field_names(cls))
            check_record_type(mapping, cls.RECORD_TYPE)
            return cls(
                schema_version=json_str(mapping["schema_version"], "schema_version"),
                calls=json_int(mapping["calls"], "calls"),
                input_tokens=json_int(mapping["input_tokens"], "input_tokens"),
                output_tokens=json_int(mapping["output_tokens"], "output_tokens"),
                cost_micros=(
                    None
                    if mapping["cost_micros"] is None
                    else json_int(mapping["cost_micros"], "cost_micros")
                ),
            )
        except ValidationError as exc:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_RUN_RECORD,
                f"invalid run usage: {exc}",
                diagnostics=exc.diagnostics,
            ) from exc


@dataclass(frozen=True, kw_only=True, slots=True)
class RunOutputRef:
    artifact_type: str
    artifact_id: str
    digest_sha256: str
    locator: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "run_output_ref"

    def __post_init__(self) -> None:
        _wrap_validation(require_schema_version, self.schema_version)
        _wrap_validation(require_token, self.artifact_type, "artifact_type")
        _wrap_validation(require_id, self.artifact_id, "artifact_id")
        _wrap_validation(require_hash, self.digest_sha256, "digest_sha256")
        if self.locator is not None:
            _wrap_validation(require_token, self.locator, "locator")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "artifact_type": self.artifact_type,
            "artifact_id": self.artifact_id,
            "digest_sha256": self.digest_sha256,
            "locator": self.locator,
        }

    @classmethod
    def from_dict(cls, data: object) -> RunOutputRef:
        try:
            mapping = ensure_mapping(data)
            ensure_exact_fields(mapping, field_names(cls))
            check_record_type(mapping, cls.RECORD_TYPE)
            return cls(
                schema_version=json_str(mapping["schema_version"], "schema_version"),
                artifact_type=json_str(mapping["artifact_type"], "artifact_type"),
                artifact_id=json_str(mapping["artifact_id"], "artifact_id"),
                digest_sha256=json_str(mapping["digest_sha256"], "digest_sha256"),
                locator=json_optional_str(mapping["locator"], "locator"),
            )
        except ValidationError as exc:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_RUN_RECORD,
                f"invalid run output reference: {exc}",
                diagnostics=exc.diagnostics,
            ) from exc


@dataclass(frozen=True, kw_only=True, slots=True)
class RunCreate:
    """Comando de creación de un run; el RunStore fija estado y timestamps."""

    run_id: str
    project_id: str
    kind: str
    input_sha256: str
    config_sha256: str
    policy_sha256: str
    parent_run_id: str | None = None
    prompt_sha256: str | None = None
    software_commit: str | None = None
    software_version: str | None = None
    provider_id: str | None = None
    model_id: str | None = None
    seed: int | None = None

    def __post_init__(self) -> None:
        _wrap_validation(require_id, self.run_id, "run_id")
        _wrap_validation(require_id, self.project_id, "project_id")
        _wrap_validation(require_token, self.kind, "kind")
        _wrap_validation(require_hash, self.input_sha256, "input_sha256")
        _wrap_validation(require_hash, self.config_sha256, "config_sha256")
        _wrap_validation(require_hash, self.policy_sha256, "policy_sha256")
        _wrap_validation(require_optional_id, self.parent_run_id, "parent_run_id")
        _wrap_validation(require_optional_hash, self.prompt_sha256, "prompt_sha256")
        _wrap_validation(require_optional_token, self.software_commit, "software_commit")
        _wrap_validation(
            require_optional_token,
            self.software_version,
            "software_version",
        )
        _wrap_validation(require_optional_token, self.provider_id, "provider_id")
        _wrap_validation(require_optional_token, self.model_id, "model_id")
        if self.seed is not None:
            _wrap_validation(require_int, self.seed, "seed")
        if self.parent_run_id == self.run_id:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_RUN_RECORD,
                "a run cannot be its own parent",
            )


@dataclass(frozen=True, kw_only=True, slots=True)
class RunRecord:
    run_id: str
    project_id: str
    kind: str
    status: RunStatus
    created_at: str
    updated_at: str
    input_sha256: str
    config_sha256: str
    policy_sha256: str
    parent_run_id: str | None = None
    prompt_sha256: str | None = None
    software_commit: str | None = None
    software_version: str | None = None
    provider_id: str | None = None
    model_id: str | None = None
    seed: int | None = None
    outputs: tuple[RunOutputRef, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    usage: RunUsage = field(default_factory=RunUsage)
    version: int = 1
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "run_manifest"

    def __post_init__(self) -> None:
        _wrap_validation(require_schema_version, self.schema_version)
        _wrap_validation(require_id, self.run_id, "run_id")
        _wrap_validation(require_id, self.project_id, "project_id")
        _wrap_validation(require_token, self.kind, "kind")
        _wrap_validation(require_enum, self.status, RunStatus, "status")
        _wrap_validation(require_timestamp, self.created_at, "created_at")
        _wrap_validation(require_timestamp, self.updated_at, "updated_at")
        _wrap_validation(require_hash, self.input_sha256, "input_sha256")
        _wrap_validation(require_hash, self.config_sha256, "config_sha256")
        _wrap_validation(require_hash, self.policy_sha256, "policy_sha256")
        _wrap_validation(require_optional_id, self.parent_run_id, "parent_run_id")
        _wrap_validation(require_optional_hash, self.prompt_sha256, "prompt_sha256")
        _wrap_validation(require_optional_token, self.software_commit, "software_commit")
        _wrap_validation(
            require_optional_token,
            self.software_version,
            "software_version",
        )
        _wrap_validation(require_optional_token, self.provider_id, "provider_id")
        _wrap_validation(require_optional_token, self.model_id, "model_id")
        if self.seed is not None:
            _wrap_validation(require_int, self.seed, "seed")
        if self.parent_run_id == self.run_id:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_RUN_RECORD,
                "a run cannot be its own parent",
            )
        outputs = _wrap_validation(require_tuple, self.outputs, "outputs")
        seen_outputs: set[tuple[str, str]] = set()
        for index, item in enumerate(outputs):
            _wrap_validation(
                require_instance,
                item,
                RunOutputRef,
                f"outputs[{index}]",
            )
            assert isinstance(item, RunOutputRef)
            key = (item.artifact_type, item.artifact_id)
            if key in seen_outputs:
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_RUN_RECORD,
                    f"duplicate output reference {key!r}",
                )
            seen_outputs.add(key)
        diagnostics = _wrap_validation(require_tuple, self.diagnostics, "diagnostics")
        for index, item in enumerate(diagnostics):
            _wrap_validation(
                require_instance,
                item,
                Diagnostic,
                f"diagnostics[{index}]",
            )
        _wrap_validation(require_instance, self.usage, RunUsage, "usage")
        version = _wrap_validation(require_int, self.version, "version")
        if version < 1:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_RUN_RECORD,
                "version must be >= 1",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "project_id": self.project_id,
            "kind": self.kind,
            "status": self.status.value,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "input_sha256": self.input_sha256,
            "config_sha256": self.config_sha256,
            "policy_sha256": self.policy_sha256,
            "parent_run_id": self.parent_run_id,
            "prompt_sha256": self.prompt_sha256,
            "software_commit": self.software_commit,
            "software_version": self.software_version,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "seed": self.seed,
            "outputs": [item.to_dict() for item in self.outputs],
            "diagnostics": [item.to_dict() for item in self.diagnostics],
            "usage": self.usage.to_dict(),
            "version": self.version,
        }

    @classmethod
    def from_dict(cls, data: object) -> RunRecord:
        try:
            mapping = ensure_mapping(data)
            ensure_exact_fields(mapping, field_names(cls))
            check_record_type(mapping, cls.RECORD_TYPE)
            outputs = tuple(
                RunOutputRef.from_dict(item)
                for item in json_list(mapping["outputs"], "outputs")
            )
            diagnostics = tuple(
                Diagnostic.from_dict(item)
                for item in json_list(mapping["diagnostics"], "diagnostics")
            )
            raw_usage = mapping["usage"]
            if type(raw_usage) is not dict:
                raise ValidationError(
                    (
                        Diagnostic(
                            code="INVALID_TYPE",
                            message="expected JSON object for usage",
                            field="usage",
                        ),
                    )
                )
            usage = RunUsage.from_dict(raw_usage)
            return cls(
                schema_version=json_str(mapping["schema_version"], "schema_version"),
                run_id=json_str(mapping["run_id"], "run_id"),
                project_id=json_str(mapping["project_id"], "project_id"),
                kind=json_str(mapping["kind"], "kind"),
                status=json_enum(mapping["status"], RunStatus, "status"),
                created_at=json_str(mapping["created_at"], "created_at"),
                updated_at=json_str(mapping["updated_at"], "updated_at"),
                input_sha256=json_str(mapping["input_sha256"], "input_sha256"),
                config_sha256=json_str(mapping["config_sha256"], "config_sha256"),
                policy_sha256=json_str(mapping["policy_sha256"], "policy_sha256"),
                parent_run_id=json_optional_str(
                    mapping["parent_run_id"], "parent_run_id"
                ),
                prompt_sha256=json_optional_str(
                    mapping["prompt_sha256"], "prompt_sha256"
                ),
                software_commit=json_optional_str(
                    mapping["software_commit"], "software_commit"
                ),
                software_version=json_optional_str(
                    mapping["software_version"], "software_version"
                ),
                provider_id=json_optional_str(mapping["provider_id"], "provider_id"),
                model_id=json_optional_str(mapping["model_id"], "model_id"),
                seed=(
                    None if mapping["seed"] is None else json_int(mapping["seed"], "seed")
                ),
                outputs=outputs,
                diagnostics=diagnostics,
                usage=usage,
                version=json_int(mapping["version"], "version"),
            )
        except ValidationError as exc:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_RUN_RECORD,
                f"invalid run manifest: {exc}",
                diagnostics=exc.diagnostics,
            ) from exc


def run_to_canonical_bytes(run: RunRecord) -> bytes:
    try:
        return canonical_json_bytes(run.to_dict())
    except ContractError as exc:
        raise PersistenceError(
            PersistenceErrorCode.INVALID_RUN_RECORD,
            f"cannot serialize run manifest: {exc.message}",
        ) from exc


def run_digest(run: RunRecord) -> str:
    return sha256_bytes(run_to_canonical_bytes(run))


def load_run_from_json(raw: str | bytes) -> RunRecord:
    try:
        data = parse_json_object(raw)
    except ContractError as exc:
        raise PersistenceError(
            PersistenceErrorCode.CORRUPT_RECORD,
            f"stored run manifest is not valid JSON: {exc.message}",
        ) from exc
    return RunRecord.from_dict(data)
