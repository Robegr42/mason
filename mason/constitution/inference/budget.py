"""Presupuestos y contadores de tokens explícitos para CAI-19."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from mason.contracts.canonical import canonical_sha256

from ..core.diagnostics import ValidationError
from ..core.fields import (
    require_bool,
    require_hash,
    require_int,
    require_optional_hash,
    require_text,
    require_token,
)
from .errors import InferenceError, InferenceErrorCode
from .ports import TargetMessage

COUNTER_KINDS = frozenset({"exact", "upper_bound", "heuristic"})


def _wrap(callable_, value, name, *args):
    try:
        return callable_(value, name, *args)
    except ValidationError as exc:
        raise ValueError(f"{name}: {exc}") from exc


@dataclass(frozen=True, kw_only=True, slots=True)
class TokenCounterIdentity:
    counter_id: str
    counter_revision: str
    kind: str
    tokenizer_id: str
    tokenizer_revision: str
    chat_template_sha256: str | None = None
    model_id: str | None = None
    model_revision: str | None = None

    def __post_init__(self) -> None:
        for name in ("counter_id", "counter_revision", "tokenizer_id", "tokenizer_revision"):
            _wrap(require_token, getattr(self, name), name)
        if self.kind not in COUNTER_KINDS:
            raise ValueError("counter kind must be exact, upper_bound or heuristic")
        if self.chat_template_sha256 is not None:
            _wrap(require_hash, self.chat_template_sha256, "chat_template_sha256")
        for name in ("model_id", "model_revision"):
            value = getattr(self, name)
            if value is not None:
                _wrap(require_token, value, name)

    @property
    def strict_capable(self) -> bool:
        return self.kind in ("exact", "upper_bound")

    def to_dict(self) -> dict[str, object]:
        return {
            "counter_id": self.counter_id,
            "counter_revision": self.counter_revision,
            "kind": self.kind,
            "tokenizer_id": self.tokenizer_id,
            "tokenizer_revision": self.tokenizer_revision,
            "chat_template_sha256": self.chat_template_sha256,
            "model_id": self.model_id,
            "model_revision": self.model_revision,
        }

    @classmethod
    def from_dict(cls, data: object) -> "TokenCounterIdentity":
        keys = {
            "counter_id",
            "counter_revision",
            "kind",
            "tokenizer_id",
            "tokenizer_revision",
            "chat_template_sha256",
            "model_id",
            "model_revision",
        }
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid token counter identity")
        return cls(**data)

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())


class TokenCounter(Protocol):
    @property
    def identity(self) -> TokenCounterIdentity: ...

    def count(self, messages: Sequence[TargetMessage]) -> int: ...


class CallableTokenCounter:
    """Contador inyectable para pruebas o tokenizadores locales explícitos."""

    def __init__(
        self,
        identity: TokenCounterIdentity,
        counter: Callable[[tuple[TargetMessage, ...]], int],
    ) -> None:
        if not isinstance(identity, TokenCounterIdentity):
            raise ValueError("identity must be TokenCounterIdentity")
        if not callable(counter):
            raise ValueError("counter must be callable")
        self._identity = identity
        self._counter = counter

    @property
    def identity(self) -> TokenCounterIdentity:
        return self._identity

    def count(self, messages: Sequence[TargetMessage]) -> int:
        if not isinstance(messages, (tuple, list)) or not messages or any(
            not isinstance(message, TargetMessage) for message in messages
        ):
            raise ValueError("messages must be a nonempty sequence of TargetMessage")
        value = self._counter(tuple(messages))
        if type(value) is not int or value < 0:
            raise ValueError("token counter must return a non-negative integer")
        return value


class HeuristicTokenCounter:
    """Estimación solo de previsualización; nunca satisface un límite duro."""

    def __init__(self, *, identity: TokenCounterIdentity | None = None) -> None:
        self._identity = identity or TokenCounterIdentity(
            counter_id="heuristic-utf8",
            counter_revision="1",
            kind="heuristic",
            tokenizer_id="heuristic",
            tokenizer_revision="1",
        )

    @property
    def identity(self) -> TokenCounterIdentity:
        return self._identity

    def count(self, messages: Sequence[TargetMessage]) -> int:
        if not isinstance(messages, (tuple, list)) or not messages or any(
            not isinstance(message, TargetMessage) for message in messages
        ):
            raise ValueError("messages must be a nonempty sequence of TargetMessage")
        return sum(1 + (len(message.content) + 3) // 4 for message in messages) + 1


class ByteUpperBoundTokenCounter:
    """Estimación por bytes y overhead fijo; no garantiza una cota de plantilla.

    El usuario debe aportar la huella de la plantilla de chat del modelo
    objetivo. No se presenta como contador exacto de un modelo concreto.
    """

    def __init__(
        self,
        *,
        overhead_per_message: int = 16,
        chat_template_sha256: str | None = None,
        tokenizer_id: str = "byte-upper-bound",
        tokenizer_revision: str = "1",
        model_id: str | None = None,
        model_revision: str | None = None,
    ) -> None:
        if type(overhead_per_message) is not int or overhead_per_message < 0:
            raise ValueError("overhead_per_message must be a non-negative integer")
        self._overhead = overhead_per_message
        self._identity = TokenCounterIdentity(
            counter_id="byte-upper-bound",
            counter_revision="1",
            kind="heuristic",
            tokenizer_id=tokenizer_id,
            tokenizer_revision=tokenizer_revision,
            chat_template_sha256=chat_template_sha256,
            model_id=model_id,
            model_revision=model_revision,
        )

    @property
    def identity(self) -> TokenCounterIdentity:
        return self._identity

    def count(self, messages: Sequence[TargetMessage]) -> int:
        if not isinstance(messages, (tuple, list)) or not messages or any(
            not isinstance(message, TargetMessage) for message in messages
        ):
            raise ValueError("messages must be a nonempty sequence of TargetMessage")
        payload = sum(len(message.content.encode("utf-8")) + self._overhead for message in messages)
        return payload + 4


@dataclass(frozen=True, kw_only=True, slots=True)
class ContextBudget:
    max_total_tokens: int
    reserved_output_tokens: int
    margin_tokens: int = 0
    strict: bool = True

    def __post_init__(self) -> None:
        for name in ("max_total_tokens", "reserved_output_tokens", "margin_tokens"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        _wrap(require_int, self.max_total_tokens, "max_total_tokens")
        if self.max_total_tokens <= 0:
            raise ValueError("max_total_tokens must be positive")
        if self.reserved_output_tokens <= 0:
            raise ValueError("reserved_output_tokens must be positive")
        if self.reserved_output_tokens + self.margin_tokens >= self.max_total_tokens:
            raise ValueError("output reservation and margin must leave room for prompt tokens")
        _wrap(require_bool, self.strict, "strict")

    @property
    def prompt_limit(self) -> int:
        return self.max_total_tokens - self.reserved_output_tokens - self.margin_tokens

    def require_fits(self, prompt_tokens: int) -> None:
        if type(prompt_tokens) is not int or prompt_tokens < 0:
            raise ValueError("prompt_tokens must be a non-negative integer")
        if prompt_tokens > self.prompt_limit:
            raise InferenceError(
                InferenceErrorCode.TOKEN_BUDGET_UNSATISFIABLE,
                f"prompt requires {prompt_tokens} tokens; strict limit is {self.prompt_limit} "
                f"(total={self.max_total_tokens}, reserved_output={self.reserved_output_tokens}, margin={self.margin_tokens})",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "max_total_tokens": self.max_total_tokens,
            "reserved_output_tokens": self.reserved_output_tokens,
            "margin_tokens": self.margin_tokens,
            "strict": self.strict,
        }

    @classmethod
    def from_dict(cls, data: object) -> "ContextBudget":
        keys = {"max_total_tokens", "reserved_output_tokens", "margin_tokens", "strict"}
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid context budget")
        return cls(**data)


@dataclass(frozen=True, kw_only=True, slots=True)
class InferenceBudget:
    """Límites acumulados del run y reservas por llamada."""

    max_calls: int
    max_input_tokens: int
    max_output_tokens: int
    max_cost_micros: int | None = None
    require_known_cost: bool = False
    target_output_reservation_tokens: int = 0
    judgment_output_reservation_tokens: int = 0
    reflect_max_rounds: int = 0
    reflect_max_attempts: int = 1

    def __post_init__(self) -> None:
        for name in (
            "max_calls",
            "max_input_tokens",
            "max_output_tokens",
            "target_output_reservation_tokens",
            "judgment_output_reservation_tokens",
            "reflect_max_rounds",
            "reflect_max_attempts",
        ):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if self.max_calls <= 0:
            raise ValueError("max_calls must be positive")
        if self.max_input_tokens <= 0 or self.max_output_tokens <= 0:
            raise ValueError("token limits must be positive")
        if self.target_output_reservation_tokens <= 0:
            raise ValueError("target_output_reservation_tokens must be positive")
        if self.max_cost_micros is not None and (
            type(self.max_cost_micros) is not int or self.max_cost_micros < 0
        ):
            raise ValueError("max_cost_micros must be a non-negative integer or None")
        _wrap(require_bool, self.require_known_cost, "require_known_cost")
        if self.reflect_max_attempts < 1 or self.reflect_max_attempts > 3:
            raise ValueError("reflect_max_attempts must be between 1 and 3")

    @property
    def cost_is_strict(self) -> bool:
        return self.require_known_cost or self.max_cost_micros is not None

    def to_dict(self) -> dict[str, object]:
        return {
            "max_calls": self.max_calls,
            "max_input_tokens": self.max_input_tokens,
            "max_output_tokens": self.max_output_tokens,
            "max_cost_micros": self.max_cost_micros,
            "require_known_cost": self.require_known_cost,
            "target_output_reservation_tokens": self.target_output_reservation_tokens,
            "judgment_output_reservation_tokens": self.judgment_output_reservation_tokens,
            "reflect_max_rounds": self.reflect_max_rounds,
            "reflect_max_attempts": self.reflect_max_attempts,
        }

    @classmethod
    def from_dict(cls, data: object) -> "InferenceBudget":
        keys = {
            "max_calls",
            "max_input_tokens",
            "max_output_tokens",
            "max_cost_micros",
            "require_known_cost",
            "target_output_reservation_tokens",
            "judgment_output_reservation_tokens",
            "reflect_max_rounds",
            "reflect_max_attempts",
        }
        if type(data) is not dict or set(data) != keys:
            raise ValueError("invalid inference budget")
        return cls(**data)


def local_counter(model_path, descriptor):
    """Use the exact same serialized messages and tokenization as CAI-19."""
    from transformers import AutoTokenizer
    from ..providers.render import render_chat

    tokenizer = AutoTokenizer.from_pretrained(str(model_path), trust_remote_code=False, local_files_only=True)
    template = tokenizer.get_chat_template()
    identity = TokenCounterIdentity(
        counter_id="transformers-chat", counter_revision="1", kind="exact",
        tokenizer_id=descriptor.model_id, tokenizer_revision=descriptor.model_revision,
        model_id=descriptor.model_id, model_revision=descriptor.model_revision,
        chat_template_sha256=canonical_sha256(template),
    )

    def count(messages):
        prompt = render_chat(tokenizer, [m.to_dict() for m in messages])
        return len(tokenizer(prompt, add_special_tokens=False)["input_ids"])

    return CallableTokenCounter(identity, count)


def synthetic_counter(descriptor):
    """Match the offline target's word-based usage convention, never a real model."""
    from .ports import _token_estimate

    return CallableTokenCounter(
        TokenCounterIdentity(counter_id="fixture-words", counter_revision="1", kind="exact",
                             tokenizer_id="fixture-words", tokenizer_revision="1",
                             model_id=descriptor.model_id, model_revision=descriptor.model_revision,
                             chat_template_sha256=canonical_sha256("per-message-whitespace-v1")),
        lambda messages: sum(_token_estimate(m.content) for m in messages),
    )
