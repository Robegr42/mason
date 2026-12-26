"""Ejecución controlada de proveedores generativos (CAI-04).

El proveedor nunca recibe autoridad normativa. Este módulo aplica, en orden:
validación de la petición, autorización de red y permisos remotos, caché de
resultados validados, presupuestos y timeouts, reintentos transitorios,
validación estricta de la respuesta y registro en ``RunStore`` de CAI-02.
"""

from __future__ import annotations

import math
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from mason.contracts import (
    EvidenceSpan,
    PermissionPurpose,
    PermissionStatus,
    SourceRecord,
    SourceStatus,
    canonical_json_bytes,
    canonical_sha256,
    parse_json,
    parse_json_object,
)
from mason.contracts.errors import ContractError

from ..core.diagnostics import Diagnostic, DiagnosticSeverity, ValidationError
from ..core.fields import (
    require_bool,
    require_id,
    require_int,
    require_optional_hash,
    require_optional_id,
    require_optional_token,
    require_token,
    require_tuple,
    require_unique,
)
from ..persistence.ports import RunStore
from ..persistence.runs import (
    RunCreate,
    RunOutputRef,
    RunRecord,
    RunStatus,
    RunUsage,
)
from ..prompts.templates import PromptTemplate
from .cache import MemoryResultCache, ResultCache, build_cache_key
from .errors import (
    TRANSIENT_PROVIDER_ERRORS,
    ProviderError,
    ProviderErrorCode,
)
from .ports import (
    Provider,
    ProviderDescriptor,
    ProviderMessage,
    ProviderResponse,
)
from .validation import (
    validate_extraction_response,
    validate_payload,
    validate_structured_response,
)
from .transmission import EvaluationTransmission, TransmissionInput

_SECRET_KEY_SUBSTRINGS = (
    "apikey",
    "secret",
    "password",
    "passwd",
    "credential",
    "authorization",
    "accesstoken",
    "refreshtoken",
    "privatekey",
)


def _wrap_validation(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except ValidationError as exc:
        raise ProviderError(
            ProviderErrorCode.INVALID_REQUEST,
            "; ".join(f"{item.code}: {item.message}" for item in exc.diagnostics),
        ) from exc


def _require_non_negative_int(value: object, field_name: str) -> int:
    checked = _wrap_validation(require_int, value, field_name)
    if checked < 0:
        raise ProviderError(
            ProviderErrorCode.INVALID_REQUEST,
            f"{field_name} must be >= 0",
        )
    return checked


def _require_positive_float(value: object, field_name: str) -> float:
    if type(value) not in (int, float) or isinstance(value, bool):
        raise ProviderError(
            ProviderErrorCode.INVALID_REQUEST,
            f"{field_name} must be a positive finite number",
        )
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ProviderError(
            ProviderErrorCode.INVALID_REQUEST,
            f"{field_name} must be a positive finite number",
        )
    return number


def _clone_json_object(value: object, field_name: str) -> dict[str, object]:
    if type(value) is not dict:
        raise ProviderError(
            ProviderErrorCode.INVALID_REQUEST,
            f"{field_name} must be a JSON object",
        )
    try:
        raw = canonical_json_bytes(value)
    except ContractError as exc:
        raise ProviderError(
            ProviderErrorCode.INVALID_REQUEST,
            f"{field_name} must be canonical JSON-serializable",
        ) from exc
    if len(raw) > 2_000_000:
        raise ProviderError(
            ProviderErrorCode.INVALID_REQUEST,
            f"{field_name} exceeds maximum size",
        )
    return parse_json_object(raw)


def _normalized_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _is_secret_key(key: str) -> bool:
    normalized = _normalized_key(key)
    if normalized in {"token", "auth", "bearer"}:
        return True
    if normalized.endswith("token"):
        return True
    return any(part in normalized for part in _SECRET_KEY_SUBSTRINGS)


def _contains_secret_key(value: object) -> bool:
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is str and _is_secret_key(key):
                return True
            if _contains_secret_key(item):
                return True
    elif type(value) is list:
        return any(_contains_secret_key(item) for item in value)
    return False


@dataclass(frozen=True, kw_only=True, slots=True)
class ExecutionPolicy:
    """Política de autorización de red y finalidades para un proyecto."""

    project_id: str
    authorized_providers: tuple[str, ...] = ()
    authorized_purposes: tuple[PermissionPurpose, ...] = (
        PermissionPurpose.CONSTITUTIONAL_SOURCES,
    )
    external_policy_sha256: str | None = None

    def __post_init__(self) -> None:
        _wrap_validation(require_id, self.project_id, "project_id")
        providers = _wrap_validation(
            require_tuple,
            self.authorized_providers,
            "authorized_providers",
        )
        for index, provider_id in enumerate(providers):
            _wrap_validation(
                require_token,
                provider_id,
                f"authorized_providers[{index}]",
            )
        _wrap_validation(require_unique, providers, "authorized_providers")
        purposes = _wrap_validation(
            require_tuple,
            self.authorized_purposes,
            "authorized_purposes",
        )
        for index, purpose in enumerate(purposes):
            if not isinstance(purpose, PermissionPurpose):
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    f"authorized_purposes[{index}] must be PermissionPurpose",
                )
        _wrap_validation(require_unique, purposes, "authorized_purposes")
        _wrap_validation(
            require_optional_hash,
            self.external_policy_sha256,
            "external_policy_sha256",
        )

    def allows_provider(self, provider_id: str) -> bool:
        return provider_id in self.authorized_providers

    def digest(self) -> str:
        return canonical_sha256(
            {
                "project_id": self.project_id,
                "authorized_providers": sorted(self.authorized_providers),
                "authorized_purposes": sorted(
                    purpose.value for purpose in self.authorized_purposes
                ),
                "external_policy_sha256": self.external_policy_sha256,
            }
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ExecutionLimits:
    max_calls: int = 4
    max_tokens: int = 32_000
    max_cost_micros: int | None = None
    estimated_output_tokens: int = 512
    call_timeout_seconds: float = 30.0
    max_total_seconds: float = 120.0
    max_retries: int = 2
    retry_base_seconds: float = 0.25
    retry_max_seconds: float = 2.0
    max_response_bytes: int = 200_000
    max_request_bytes: int = 500_000

    def __post_init__(self) -> None:
        _require_non_negative_int(self.max_calls, "max_calls")
        _require_non_negative_int(self.max_tokens, "max_tokens")
        if self.max_cost_micros is not None:
            _require_non_negative_int(self.max_cost_micros, "max_cost_micros")
        _require_non_negative_int(
            self.estimated_output_tokens,
            "estimated_output_tokens",
        )
        _require_positive_float(self.call_timeout_seconds, "call_timeout_seconds")
        _require_positive_float(self.max_total_seconds, "max_total_seconds")
        _require_non_negative_int(self.max_retries, "max_retries")
        _require_positive_float(self.retry_base_seconds, "retry_base_seconds")
        _require_positive_float(self.retry_max_seconds, "retry_max_seconds")
        _require_non_negative_int(self.max_response_bytes, "max_response_bytes")
        _require_non_negative_int(self.max_request_bytes, "max_request_bytes")


@dataclass(frozen=True, kw_only=True, slots=True)
class ExecutionClock:
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    jitter: Callable[[], float] = random.random

    def __post_init__(self) -> None:
        for field_name in ("monotonic", "sleep", "jitter"):
            if not callable(getattr(self, field_name)):
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    f"ExecutionClock.{field_name} must be callable",
                )


@dataclass(frozen=True, kw_only=True, slots=True)
class GenerationRequest:
    run_id: str
    policy: ExecutionPolicy
    template: PromptTemplate
    parameters: dict[str, object]
    settings: dict[str, object] = field(default_factory=dict)
    sources: tuple[SourceRecord, ...] = ()
    spans: tuple[EvidenceSpan, ...] = ()
    kind: str = "provider-generation"
    parent_run_id: str | None = None
    seed: int | None = None
    software_commit: str | None = None
    software_version: str | None = None
    output_artifact_id: str | None = None
    should_cancel: Callable[[], bool] | None = None
    limits: ExecutionLimits = field(default_factory=ExecutionLimits)
    evaluation_transmission: EvaluationTransmission | None = None
    require_evaluation_transmission: bool = False

    def __post_init__(self) -> None:
        _wrap_validation(require_id, self.run_id, "run_id")
        if not isinstance(self.policy, ExecutionPolicy):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "policy must be ExecutionPolicy",
            )
        if not isinstance(self.template, PromptTemplate):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "template must be PromptTemplate",
            )
        if not isinstance(self.limits, ExecutionLimits):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "limits must be ExecutionLimits",
            )
        parameters = _clone_json_object(self.parameters, "parameters")
        settings = _clone_json_object(self.settings, "settings")
        if _contains_secret_key(settings):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "settings must not contain credentials or secret fields",
            )
        object.__setattr__(self, "parameters", parameters)
        object.__setattr__(self, "settings", settings)

        sources = _wrap_validation(require_tuple, self.sources, "sources")
        seen_sources: set[tuple[str, str, str]] = set()
        for index, source in enumerate(sources):
            if not isinstance(source, SourceRecord):
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    f"sources[{index}] must be SourceRecord",
                )
            key = (source.project_id, source.source_id, source.source_revision)
            if key in seen_sources:
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    "sources must not contain duplicate source revisions",
                )
            seen_sources.add(key)

        spans = _wrap_validation(require_tuple, self.spans, "spans")
        seen_spans: set[str] = set()
        for index, span in enumerate(spans):
            if not isinstance(span, EvidenceSpan):
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    f"spans[{index}] must be EvidenceSpan",
                )
            if span.span_id in seen_spans:
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    "spans must not contain duplicate span_id values",
                )
            seen_spans.add(span.span_id)

        _wrap_validation(require_token, self.kind, "kind")
        _wrap_validation(require_optional_id, self.parent_run_id, "parent_run_id")
        if self.seed is not None:
            _wrap_validation(require_int, self.seed, "seed")
        _wrap_validation(
            require_optional_token,
            self.software_commit,
            "software_commit",
        )
        _wrap_validation(
            require_optional_token,
            self.software_version,
            "software_version",
        )
        _wrap_validation(
            require_optional_id,
            self.output_artifact_id,
            "output_artifact_id",
        )
        if self.should_cancel is not None and not callable(self.should_cancel):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "should_cancel must be callable or None",
            )
        if self.parent_run_id == self.run_id:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "a run cannot be its own parent",
            )
        if self.evaluation_transmission is not None and not isinstance(
            self.evaluation_transmission, EvaluationTransmission
        ):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "evaluation_transmission must be EvaluationTransmission or None",
            )
        _wrap_validation(
            require_bool,
            self.require_evaluation_transmission,
            "require_evaluation_transmission",
        )
        if self.require_evaluation_transmission and self.evaluation_transmission is None:
            raise ProviderError(
                ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
                "evaluation request requires an explicit transmission contract",
            )


@dataclass(frozen=True, kw_only=True, slots=True)
class ExecutionResult:
    run: RunRecord
    validated_payload: object
    output: RunOutputRef
    cache_hit: bool
    attempts: int


@dataclass(slots=True)
class _CallState:
    attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_known_total: int = 0
    cost_unknown: bool = False
    response_used: bool = False


def _authorize_evaluation_transmission(
    request: GenerationRequest,
    descriptor: ProviderDescriptor,
    provider: object,
) -> None:
    if request.evaluation_transmission is None:
        if request.require_evaluation_transmission:
            raise ProviderError(
                ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
                "evaluation request requires an explicit transmission contract",
            )
        return
    if getattr(provider, "is_local", False) is True:
        return
    # Un proveedor remoto o desconocido falla cerrado: todos los insumos
    # necesitan consentimiento de evaluación y procesamiento remoto explícitos.
    policy = request.policy
    if PermissionPurpose.EVALUATION not in policy.authorized_purposes:
        raise ProviderError(
            ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
            "evaluation purpose is not authorized for remote transmission",
        )
    for item in request.evaluation_transmission.inputs:
        if not item.evaluation_consent or not item.allow_remote_processing:
            raise ProviderError(
                ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
                "all evaluation inputs require evaluation consent and remote-processing permission",
            )


def _authorize_transmission(
    request: GenerationRequest,
    descriptor: ProviderDescriptor,
    provider: object | None = None,
) -> None:
    policy = request.policy
    template = request.template
    if not policy.allows_provider(descriptor.provider_id):
        raise ProviderError(
            ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
            "provider is not authorized for this project",
        )
    if provider is not None:
        _authorize_evaluation_transmission(request, descriptor, provider)
    if template.requires_sources and not request.sources:
        raise ProviderError(
            ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
            "source transmission requires at least one explicitly authorized source",
        )
    for source in request.sources:
        if source.project_id != policy.project_id:
            raise ProviderError(
                ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
                "source belongs to a different project",
            )
        if source.status in {
            SourceStatus.REJECTED,
            SourceStatus.UNAVAILABLE,
            SourceStatus.REVIEW_REQUIRED,
        }:
            raise ProviderError(
                ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
                "source status does not permit constitutional use",
            )
        permitted = any(
            permission.purpose in policy.authorized_purposes
            and permission.status is PermissionStatus.ALLOWED
            and permission.allow_remote_processing
            for permission in source.permissions
        )
        if not permitted:
            raise ProviderError(
                ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
                "source lacks allow_remote_processing for an authorized purpose",
            )
    authorized_sources = {
        (source.source_id, source.source_revision)
        for source in request.sources
        if source.project_id == policy.project_id
    }
    for span in request.spans:
        if (span.source_id, span.source_revision) not in authorized_sources:
            raise ProviderError(
                ProviderErrorCode.UNAUTHORIZED_TRANSMISSION,
                "evidence span belongs to an unauthorized source revision",
            )
    if template.requires_span_evidence and not request.spans:
        raise ProviderError(
            ProviderErrorCode.MISSING_EVIDENCE,
            "template requires at least one evidence span",
        )


def _estimate_input_tokens(
    messages: tuple[ProviderMessage, ...],
    response_schema: dict[str, object],
) -> int:
    raw = canonical_json_bytes(
        {
            "messages": [
                {"role": message.role.value, "content": message.content}
                for message in messages
            ],
            "response_schema": response_schema,
        }
    )
    return max(1, (len(raw) + 3) // 4)


def _retry_delay(limits: ExecutionLimits, retry_index: int, clock: ExecutionClock) -> float:
    exponential = limits.retry_base_seconds * (2**retry_index)
    bounded = min(limits.retry_max_seconds, exponential)
    jitter_value = clock.jitter()
    if type(jitter_value) not in (int, float) or isinstance(jitter_value, bool):
        jitter_value = 1.0
    jitter_float = float(jitter_value)
    if not math.isfinite(jitter_float):
        jitter_float = 1.0
    jitter_float = min(max(jitter_float, 0.0), 1.0)
    return bounded * jitter_float


def _final_usage(state: _CallState, *, cache_hit: bool) -> RunUsage:
    if cache_hit or state.attempts == 0:
        cost_micros: int | None = 0
    elif state.response_used and not state.cost_unknown:
        cost_micros = state.cost_known_total
    else:
        cost_micros = None
    return RunUsage(
        calls=state.attempts,
        input_tokens=state.input_tokens,
        output_tokens=state.output_tokens,
        cost_micros=cost_micros,
    )


class ProviderExecutor:
    """Coordina una llamada generativa controlada y su manifiesto de run."""

    def __init__(
        self,
        store: RunStore,
        cache: ResultCache | None = None,
        *,
        clock: ExecutionClock | None = None,
    ) -> None:
        if store is None or not hasattr(store, "create_run") or not hasattr(store, "update_run"):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "store must implement RunStore",
            )
        self._store = store
        self._cache: ResultCache = cache if cache is not None else MemoryResultCache()
        self._clock = clock if clock is not None else ExecutionClock()
        if not isinstance(self._clock, ExecutionClock):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "clock must be ExecutionClock",
            )

    @property
    def cache(self) -> ResultCache:
        return self._cache

    def execute(
        self,
        request: GenerationRequest,
        provider: Provider,
        *,
        payload_validator: Callable[[object], None] | None = None,
    ) -> ExecutionResult:
        if not isinstance(request, GenerationRequest):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "request must be GenerationRequest",
            )
        # El Protocol no es runtime_checkable; se valida por atributos.
        if not callable(getattr(provider, "generate", None)) or not hasattr(
            provider,
            "descriptor",
        ):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "provider must implement descriptor and generate",
            )
        descriptor = provider.descriptor
        if not isinstance(descriptor, ProviderDescriptor):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "provider.descriptor must be ProviderDescriptor",
            )
        limits = request.limits
        messages = request.template.render(request.parameters)
        schema_copy = parse_json_object(
            canonical_json_bytes(request.template.response_schema)
        )
        settings_copy = parse_json_object(canonical_json_bytes(request.settings))
        request_blob = canonical_json_bytes(
            {
                "messages": [
                    {"role": message.role.value, "content": message.content}
                    for message in messages
                ],
                "response_schema": schema_copy,
                "settings": settings_copy,
            }
        )
        if len(request_blob) > limits.max_request_bytes:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "request exceeds configured maximum serialized size",
            )

        messages_for_hash = [
            {"role": message.role.value, "content": message.content}
            for message in messages
        ]
        spans_sorted = tuple(sorted(request.spans, key=lambda item: item.span_id))
        sources_sorted = tuple(
            sorted(
                request.sources,
                key=lambda item: (
                    item.project_id,
                    item.source_id,
                    item.source_revision,
                ),
            )
        )
        input_sha256 = canonical_sha256(
            {
                "messages": messages_for_hash,
                "spans": [span.to_dict() for span in spans_sorted],
                "sources": [source.to_dict() for source in sources_sorted],
            }
        )
        schema_sha256 = canonical_sha256(schema_copy)
        settings_sha256 = canonical_sha256(settings_copy)
        config_sha256 = canonical_sha256(
            {
                "kind": request.kind,
                "template_id": request.template.template_id,
                "template_version": request.template.version,
                "template_sha256": request.template.template_sha256,
                "role": request.template.role,
                "response_schema_sha256": schema_sha256,
                "provider_id": descriptor.provider_id,
                "model_id": descriptor.model_id,
                "model_revision": descriptor.model_revision,
                "settings_sha256": settings_sha256,
            }
        )
        policy_sha256 = request.policy.digest()
        cache_key = build_cache_key(
            project_id=request.policy.project_id,
            policy_sha256=policy_sha256,
            role=request.template.role,
            template_id=request.template.template_id,
            template_version=request.template.version,
            template_sha256=request.template.template_sha256,
            response_schema=schema_copy,
            messages=messages,
            provider=descriptor,
            settings=settings_copy,
            spans=spans_sorted,
            sources=sources_sorted,
        )
        project_id = request.policy.project_id
        created = self._store.create_run(
            RunCreate(
                run_id=request.run_id,
                project_id=project_id,
                kind=request.kind,
                input_sha256=input_sha256,
                config_sha256=config_sha256,
                policy_sha256=policy_sha256,
                parent_run_id=request.parent_run_id,
                prompt_sha256=request.template.template_sha256,
                software_commit=request.software_commit,
                software_version=request.software_version,
                provider_id=descriptor.provider_id,
                model_id=descriptor.model_id,
                seed=request.seed,
            )
        )
        running = self._store.update_run(
            project_id,
            request.run_id,
            expected_version=created.version,
            status=RunStatus.RUNNING,
        )

        state = _CallState()
        cache_hit = False
        payload: object | None = None
        failure: ProviderError | None = None
        try:
            _authorize_transmission(request, descriptor, provider)
            cached = self._cache.get(cache_key)
            if cached is not None:
                decoded = self._decode_cached(
                    cached,
                    request.template,
                    spans_sorted,
                    limits.max_response_bytes,
                )
                if decoded is not None:
                    payload = decoded
                    cache_hit = True
            if payload is None:
                payload = self._call_provider(
                    request=request,
                    provider=provider,
                    messages=messages,
                    schema_copy=schema_copy,
                    settings_copy=settings_copy,
                    spans_sorted=spans_sorted,
                    state=state,
                )
            if payload_validator is not None:
                payload_validator(payload)
        except ProviderError as exc:
            failure = exc

        if failure is None:
            assert payload is not None
            output_ref = self._output_ref(
                payload,
                locator="cache" if cache_hit else "provider",
                output_artifact_id=request.output_artifact_id,
            )
            usage = _final_usage(state, cache_hit=cache_hit)
            diagnostics: tuple[Diagnostic, ...] = ()
            if cache_hit:
                diagnostics = (
                    Diagnostic(
                        code="CACHE_HIT",
                        message="validated result reused from cache",
                        severity=DiagnosticSeverity.INFO,
                        target_type="provider-run",
                        target_id=request.run_id,
                    ),
                )
            final = self._store.update_run(
                project_id,
                request.run_id,
                expected_version=running.version,
                status=RunStatus.COMPLETED,
                outputs=(output_ref,),
                diagnostics=diagnostics,
                usage=usage,
            )
            if not cache_hit:
                self._cache.put(cache_key, canonical_json_bytes(payload))
            return ExecutionResult(
                run=final,
                validated_payload=payload,
                output=output_ref,
                cache_hit=cache_hit,
                attempts=state.attempts,
            )

        usage = _final_usage(state, cache_hit=False)
        status = (
            RunStatus.CANCELLED
            if failure.code is ProviderErrorCode.PROVIDER_CANCELLED
            else RunStatus.FAILED
        )
        diagnostics = failure.diagnostics or (
            failure.to_diagnostic(
                target_type="provider-run",
                target_id=request.run_id,
            ),
        )
        self._store.update_run(
            project_id,
            request.run_id,
            expected_version=running.version,
            status=status,
            outputs=(),
            diagnostics=diagnostics,
            usage=usage,
        )
        raise failure

    def _decode_cached(
        self,
        raw: object,
        template: PromptTemplate,
        spans: tuple[EvidenceSpan, ...],
        max_response_bytes: int,
    ) -> object | None:
        if not isinstance(raw, bytes):
            return None
        if len(raw) > max_response_bytes:
            return None
        try:
            parsed = parse_json(raw)
        except ContractError:
            return None
        try:
            validate_payload(
                parsed,
                template.response_schema,
                spans=spans if template.requires_span_evidence else None,
                require_span_evidence=template.requires_span_evidence,
            )
        except ProviderError:
            return None
        return parsed

    @staticmethod
    def _output_ref(
        payload: object,
        *,
        locator: str,
        output_artifact_id: str | None,
    ) -> RunOutputRef:
        digest = canonical_sha256(payload)
        artifact_id = output_artifact_id or f"response-{digest[:16]}"
        return RunOutputRef(
            artifact_type="validated-response",
            artifact_id=artifact_id,
            digest_sha256=digest,
            locator=locator,
        )

    def _call_provider(
        self,
        *,
        request: GenerationRequest,
        provider: Provider,
        messages: tuple[ProviderMessage, ...],
        schema_copy: dict[str, object],
        settings_copy: dict[str, object],
        spans_sorted: tuple[EvidenceSpan, ...],
        state: _CallState,
    ) -> object:
        limits = request.limits
        clock = self._clock
        start_total = clock.monotonic()
        estimated_input = _estimate_input_tokens(messages, schema_copy)
        estimated_output = limits.estimated_output_tokens
        retries_done = 0
        last_error: ProviderError | None = None
        budget_cost_used = 0

        while True:
            if request.should_cancel is not None and request.should_cancel():
                raise ProviderError(
                    ProviderErrorCode.PROVIDER_CANCELLED,
                    "execution cancelled",
                )
            if clock.monotonic() - start_total > limits.max_total_seconds:
                raise ProviderError(
                    ProviderErrorCode.PROVIDER_TIMEOUT,
                    "execution exceeded total time limit",
                )
            if state.attempts >= limits.max_calls:
                if last_error is not None:
                    raise last_error
                raise ProviderError(
                    ProviderErrorCode.BUDGET_EXHAUSTED,
                    "call budget exhausted",
                )
            used_tokens = state.input_tokens + state.output_tokens
            if used_tokens + estimated_input + estimated_output > limits.max_tokens:
                raise ProviderError(
                    ProviderErrorCode.BUDGET_EXHAUSTED,
                    "token budget exhausted before provider call",
                )
            cost_estimate: int | None = None
            if limits.max_cost_micros is not None:
                estimator = getattr(provider, "estimate_cost_micros", None)
                if not callable(estimator):
                    raise ProviderError(
                        ProviderErrorCode.BUDGET_EXHAUSTED,
                        "monetary budget requires a reliable provider cost estimate",
                    )
                try:
                    cost_estimate = estimator(estimated_input, estimated_output)
                except Exception as exc:
                    raise ProviderError(
                        ProviderErrorCode.BUDGET_EXHAUSTED,
                        "provider cost estimate failed",
                    ) from exc
                if type(cost_estimate) is not int or cost_estimate < 0:
                    raise ProviderError(
                        ProviderErrorCode.BUDGET_EXHAUSTED,
                        "monetary budget requires a reliable provider cost estimate",
                    )
                if budget_cost_used + cost_estimate > limits.max_cost_micros:
                    raise ProviderError(
                        ProviderErrorCode.BUDGET_EXHAUSTED,
                        "monetary budget exhausted before provider call",
                    )

            state.attempts += 1
            attempt_start = clock.monotonic()
            try:
                response = provider.generate(
                    messages,
                    parse_json_object(canonical_json_bytes(schema_copy)),
                    parse_json_object(canonical_json_bytes(settings_copy)),
                )
            except ProviderError as exc:
                if request.should_cancel is not None and request.should_cancel():
                    raise ProviderError(
                        ProviderErrorCode.PROVIDER_CANCELLED,
                        "execution cancelled",
                    ) from exc
                if exc.code in TRANSIENT_PROVIDER_ERRORS:
                    last_error = exc
                    retries_done += 1
                    if retries_done > limits.max_retries:
                        raise
                    if state.attempts >= limits.max_calls:
                        raise
                    delay = _retry_delay(limits, retries_done - 1, clock)
                    now = clock.monotonic()
                    if now - start_total + delay > limits.max_total_seconds:
                        raise ProviderError(
                            ProviderErrorCode.PROVIDER_TIMEOUT,
                            "retry backoff exceeds total time limit",
                        ) from exc
                    if delay > 0:
                        clock.sleep(delay)
                    continue
                raise
            except Exception as exc:
                wrapped = ProviderError(
                    ProviderErrorCode.PROVIDER_UNAVAILABLE,
                    "provider raised an unexpected error",
                )
                last_error = wrapped
                retries_done += 1
                if retries_done > limits.max_retries:
                    raise wrapped from exc
                if state.attempts >= limits.max_calls:
                    raise wrapped from exc
                delay = _retry_delay(limits, retries_done - 1, clock)
                now = clock.monotonic()
                if now - start_total + delay > limits.max_total_seconds:
                    raise ProviderError(
                        ProviderErrorCode.PROVIDER_TIMEOUT,
                        "retry backoff exceeds total time limit",
                    ) from exc
                if delay > 0:
                    clock.sleep(delay)
                continue

            if type(response) is not ProviderResponse:
                raise ProviderError(
                    ProviderErrorCode.PROVIDER_UNAVAILABLE,
                    "provider returned an invalid response object",
                )
            usage = response.usage
            state.input_tokens += usage.input_tokens
            state.output_tokens += usage.output_tokens
            state.response_used = True
            if usage.cost_micros is None:
                state.cost_unknown = True
                if cost_estimate is not None:
                    budget_cost_used += cost_estimate
            else:
                state.cost_known_total += usage.cost_micros
                budget_cost_used += usage.cost_micros

            if request.should_cancel is not None and request.should_cancel():
                raise ProviderError(
                    ProviderErrorCode.PROVIDER_CANCELLED,
                    "execution cancelled",
                )
            if clock.monotonic() - attempt_start > limits.call_timeout_seconds:
                raise ProviderError(
                    ProviderErrorCode.PROVIDER_TIMEOUT,
                    "provider call exceeded timeout",
                )
            if clock.monotonic() - start_total > limits.max_total_seconds:
                raise ProviderError(
                    ProviderErrorCode.PROVIDER_TIMEOUT,
                    "execution exceeded total time limit",
                )
            if state.input_tokens + state.output_tokens > limits.max_tokens:
                raise ProviderError(
                    ProviderErrorCode.BUDGET_EXHAUSTED,
                    "token budget exceeded by provider response",
                )
            if (
                limits.max_cost_micros is not None
                and budget_cost_used > limits.max_cost_micros
            ):
                raise ProviderError(
                    ProviderErrorCode.BUDGET_EXHAUSTED,
                    "monetary budget exceeded by provider response",
                )
            if request.template.requires_span_evidence:
                return validate_extraction_response(
                    response.text,
                    schema_copy,
                    spans_sorted,
                    max_bytes=limits.max_response_bytes,
                )
            return validate_structured_response(
                response.text,
                schema_copy,
                max_bytes=limits.max_response_bytes,
            )
