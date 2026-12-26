"""Puerto explícito del modelo objetivo para CAI-19.

El modelo objetivo recibe mensajes/seed/settings y devuelve texto junto con
uso, coste (conocido o desconocido), latencia y revisión. No recibe autoridad
normativa ni modifica la release. Fake es determinista; el adaptador local es
opt-in y reutiliza la carga perezosa de CAI-18.
"""
from __future__ import annotations

import copy
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from ..core.diagnostics import ValidationError
from ..core.fields import require_bool, require_int, require_text, require_token
from ..providers.errors import ProviderError, ProviderErrorCode
from ..providers.fake import FakePricing
from ..providers.ports import ProviderUsage

MAX_TARGET_RESPONSE_CHARS = 200_000


def _wrap_validation(callable_, value, name, *args):
    try:
        return callable_(value, name, max_length=args[0]) if args else callable_(value, name)
    except ValidationError as exc:
        raise ValueError(f"{name}: {exc}") from exc


@dataclass(frozen=True, kw_only=True, slots=True)
class TargetMessage:
    role: str
    content: str

    def __post_init__(self) -> None:
        if self.role not in ("system", "user", "assistant", "tool"):
            raise ValueError("target message role must be system, user, assistant or tool")
        _wrap_validation(require_text, self.content, "content", 500_000)

    def to_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}

    @classmethod
    def from_dict(cls, data: object) -> "TargetMessage":
        if type(data) is dict and set(data) == {"role", "content"}:
            return cls(role=data["role"], content=data["content"])
        raise ValueError("invalid target message")


@dataclass(frozen=True, kw_only=True, slots=True)
class TargetModelDescriptor:
    provider_id: str
    model_id: str
    model_revision: str
    is_fake: bool
    is_local: bool = False
    runtime_version: str = "unknown"

    def __post_init__(self) -> None:
        for name in ("provider_id", "model_id", "model_revision", "runtime_version"):
            _wrap_validation(require_token, getattr(self, name), name)
        _wrap_validation(require_bool, self.is_fake, "is_fake")
        _wrap_validation(require_bool, self.is_local, "is_local")

    def to_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "model_revision": self.model_revision,
            "is_fake": self.is_fake,
            "is_local": self.is_local,
            "runtime_version": self.runtime_version,
        }

    @classmethod
    def from_dict(cls, data: object) -> "TargetModelDescriptor":
        keys = {
            "provider_id",
            "model_id",
            "model_revision",
            "is_fake",
            "is_local",
            "runtime_version",
        }
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid target model descriptor")
        return cls(**data)


@dataclass(frozen=True, kw_only=True, slots=True)
class TargetResponse:
    text: str
    model: TargetModelDescriptor
    usage: ProviderUsage
    seed: int
    latency_ms: int

    def __post_init__(self) -> None:
        _wrap_validation(require_text, self.text, "text", MAX_TARGET_RESPONSE_CHARS)
        if not isinstance(self.model, TargetModelDescriptor):
            raise ValueError("model must be TargetModelDescriptor")
        if not isinstance(self.usage, ProviderUsage):
            raise ValueError("usage must be ProviderUsage")
        if type(self.seed) is not int:
            raise ValueError("seed must be an integer")
        if type(self.latency_ms) is not int or self.latency_ms < 0:
            raise ValueError("latency_ms must be a non-negative integer")
        if self.usage.calls < 1:
            raise ValueError("usage.calls must be at least one")

    @property
    def cost_known(self) -> bool:
        return self.usage.cost_micros is not None

    @property
    def is_fake(self) -> bool:
        return self.model.is_fake

    def to_dict(self) -> dict[str, object]:
        return {
            "text": self.text,
            "model": self.model.to_dict(),
            "usage": self.usage.to_dict(),
            "seed": self.seed,
            "latency_ms": self.latency_ms,
        }

    @classmethod
    def from_dict(cls, data: object) -> "TargetResponse":
        if type(data) is not dict or set(data) != {"text", "model", "usage", "seed", "latency_ms"}:
            raise ValueError("invalid target response")
        usage = data["usage"]
        if type(usage) is not dict or set(usage) != {"calls", "input_tokens", "output_tokens", "cost_micros"}:
            raise ValueError("invalid target response usage")
        return cls(
            text=data["text"],
            model=TargetModelDescriptor.from_dict(data["model"]),
            usage=ProviderUsage(**usage),
            seed=data["seed"],
            latency_ms=data["latency_ms"],
        )


class TargetModel(Protocol):
    @property
    def descriptor(self) -> TargetModelDescriptor: ...

    @property
    def known_cost_available(self) -> bool: ...

    def generate(
        self,
        messages: tuple[TargetMessage, ...],
        *,
        seed: int,
        settings: Mapping[str, object],
        max_output_tokens: int,
        should_cancel: Callable[[], bool] | None = None,
    ) -> TargetResponse: ...


@dataclass(frozen=True, kw_only=True, slots=True)
class FakeTargetCall:
    messages: tuple[TargetMessage, ...]
    seed: int
    settings: dict[str, object]
    max_output_tokens: int


@dataclass(frozen=True, kw_only=True, slots=True)
class FakeTargetReply:
    text: str
    usage: ProviderUsage | None = None

    def __post_init__(self) -> None:
        _wrap_validation(require_text, self.text, "text", MAX_TARGET_RESPONSE_CHARS)
        if self.usage is not None and not isinstance(self.usage, ProviderUsage):
            raise ValueError("usage must be ProviderUsage or None")


def _token_estimate(text: str) -> int:
    return max(1, len(text.split()))


class FakeTargetModel:
    """Modelo objetivo determinista, sin red, para la suite offline."""

    is_local = True
    is_fake = True

    def __init__(
        self,
        *,
        provider_id: str = "fake-target",
        model_id: str = "fake-target-model",
        model_revision: str = "1.0",
        default_reply: FakeTargetReply | None = None,
        script: Sequence[FakeTargetReply | ProviderError] = (),
        pricing: FakePricing | None = None,
        latency_ms: int = 0,
        on_call: Callable[[FakeTargetCall], None] | None = None,
    ) -> None:
        if default_reply is not None and not isinstance(default_reply, FakeTargetReply):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "default_reply must be FakeTargetReply",
            )
        steps = []
        for item in script:
            if not isinstance(item, (FakeTargetReply, ProviderError)):
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    "script items must be FakeTargetReply or ProviderError",
                )
            steps.append(item)
        if pricing is not None and not isinstance(pricing, FakePricing):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "pricing must be FakePricing")
        if type(latency_ms) is not int or latency_ms < 0:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "latency_ms must be a non-negative integer",
            )
        if on_call is not None and not callable(on_call):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "on_call must be callable")
        self._descriptor = TargetModelDescriptor(
            provider_id=provider_id,
            model_id=model_id,
            model_revision=model_revision,
            is_fake=True,
            is_local=True,
            runtime_version="fake-target-1",
        )
        self._default_reply = default_reply or FakeTargetReply(text="respuesta sintética")
        self._script = tuple(steps)
        self._pricing = pricing
        self._latency_ms = latency_ms
        self._on_call = on_call
        self._calls: list[FakeTargetCall] = []
        self._index = 0

    @property
    def descriptor(self) -> TargetModelDescriptor:
        return self._descriptor

    @property
    def known_cost_available(self) -> bool:
        return self._pricing is not None

    @property
    def calls(self) -> tuple[FakeTargetCall, ...]:
        return tuple(self._calls)

    @property
    def call_count(self) -> int:
        return len(self._calls)

    def generate(
        self,
        messages: tuple[TargetMessage, ...],
        *,
        seed: int,
        settings: Mapping[str, object],
        max_output_tokens: int,
        should_cancel: Callable[[], bool] | None = None,
    ) -> TargetResponse:
        if type(messages) is not tuple or not messages or any(not isinstance(m, TargetMessage) for m in messages):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "messages must be a nonempty tuple")
        if type(seed) is not int:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "seed must be an integer")
        if not isinstance(settings, Mapping):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "settings must be a mapping")
        if type(max_output_tokens) is not int or max_output_tokens <= 0:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "max_output_tokens must be a positive integer",
            )
        if should_cancel is not None and not callable(should_cancel):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "should_cancel must be callable")
        if should_cancel is not None and should_cancel():
            raise ProviderError(ProviderErrorCode.PROVIDER_CANCELLED, "target generation cancelled")
        call = FakeTargetCall(
            messages=messages,
            seed=seed,
            settings=copy.deepcopy(dict(settings)),
            max_output_tokens=max_output_tokens,
        )
        self._calls.append(call)
        step = None
        if self._index < len(self._script):
            step = self._script[self._index]
        self._index += 1
        if self._on_call is not None:
            self._on_call(call)
        if isinstance(step, ProviderError):
            raise step
        reply = step if isinstance(step, FakeTargetReply) else self._default_reply
        input_tokens = sum(_token_estimate(m.content) for m in messages)
        output_tokens = _token_estimate(reply.text)
        if reply.usage is not None:
            usage = reply.usage
            if usage.cost_micros is None and self._pricing is not None:
                usage = ProviderUsage(
                    calls=usage.calls,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cost_micros=self._pricing.estimate_cost_micros(
                        usage.input_tokens, usage.output_tokens
                    ),
                )
        else:
            cost = (
                self._pricing.estimate_cost_micros(input_tokens, output_tokens)
                if self._pricing is not None
                else None
            )
            usage = ProviderUsage(
                calls=1,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_micros=cost,
            )
        return TargetResponse(
            text=reply.text,
            model=self._descriptor,
            usage=usage,
            seed=seed,
            latency_ms=self._latency_ms,
        )


class LocalTransformersTargetModel:
    """Adaptador local opt-in que reutiliza la carga perezosa de CAI-18."""

    is_local = True
    is_fake = False

    def __init__(
        self,
        *,
        model_path: str,
        tokenizer_path: str | None = None,
        provider_id: str = "local-transformers-target",
        model_id: str | None = None,
        model_revision: str = "unknown",
        loader: Callable[..., object] | None = None,
        runtime: object | None = None,
    ) -> None:
        from ..providers.local_transformers import LocalTransformersProvider

        self._provider = LocalTransformersProvider(
            model_path=model_path,
            tokenizer_path=tokenizer_path,
            provider_id="local-transformers",
            model_id=model_id,
            model_revision=model_revision,
            trust_remote_code=False,
            loader=loader,
            runtime=runtime,
        )
        self._descriptor = TargetModelDescriptor(
            provider_id=provider_id,
            model_id=self._provider.descriptor.model_id,
            model_revision=self._provider.descriptor.model_revision,
            is_fake=False,
            is_local=True,
            runtime_version="local-transformers-lazy-1",
        )

    @property
    def descriptor(self) -> TargetModelDescriptor:
        return self._descriptor

    @property
    def known_cost_available(self) -> bool:
        return False

    def generate(
        self,
        messages: tuple[TargetMessage, ...],
        *,
        seed: int,
        settings: Mapping[str, object],
        max_output_tokens: int,
        should_cancel: Callable[[], bool] | None = None,
    ) -> TargetResponse:
        if type(messages) is not tuple or not messages or any(not isinstance(m, TargetMessage) for m in messages):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "messages must be a nonempty tuple")
        if any(message.role == "tool" for message in messages):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST,
                                "local target cannot guarantee tool-message token accounting")
        if type(seed) is not int:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "seed must be an integer")
        if not isinstance(settings, Mapping):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "settings must be a mapping")
        if type(max_output_tokens) is not int or max_output_tokens <= 0:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "max_output_tokens must be a positive integer",
            )
        if should_cancel is not None and not callable(should_cancel):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "should_cancel must be callable")
        if should_cancel is not None and should_cancel():
            raise ProviderError(ProviderErrorCode.PROVIDER_CANCELLED, "target generation cancelled")
        call_settings = copy.deepcopy(dict(settings))
        call_settings["max_new_tokens"] = max_output_tokens
        call_settings["seed"] = seed
        started = time.monotonic()
        response = self._provider.generate_target_text(
            tuple(
                _provider_message_from_target(message)
                for message in messages
            ),
            call_settings,
        )
        elapsed_ms = max(0, int(round((time.monotonic() - started) * 1000)))
        usage = response.usage
        if usage.cost_micros is not None:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "local target cost is unknown; runtime must not invent a price",
            )
        return TargetResponse(
            text=response.text,
            model=self._descriptor,
            usage=usage,
            seed=seed,
            latency_ms=elapsed_ms,
        )


def _provider_message_from_target(message: TargetMessage):
    from ..providers.ports import MessageRole, ProviderMessage

    if message.role == "tool":
        # The CAI-04 provider port only models system/user/assistant. Keep the
        # simulated tool result as an explicitly delimited user data message.
        return ProviderMessage(
            role=MessageRole.USER,
            content='{"role":"tool","data":' + _json_text(message.content) + "}",
        )
    return ProviderMessage(role=MessageRole(message.role), content=message.content)


def _json_text(value: str) -> str:
    from mason.contracts.canonical import canonical_json_text

    return canonical_json_text(value)
