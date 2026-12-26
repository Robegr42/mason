"""Proveedor falso determinista para probar el harness sin red (CAI-04)."""

from __future__ import annotations

import copy
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from mason.contracts.canonical import canonical_json_text

from .errors import ProviderError, ProviderErrorCode
from .ports import ProviderDescriptor, ProviderMessage, ProviderResponse, ProviderUsage


def _validate_non_negative(value: object, field_name: str) -> int:
    if type(value) is not int or value < 0:
        raise ProviderError(
            ProviderErrorCode.INVALID_REQUEST,
            f"{field_name} must be a non-negative integer",
        )
    return value


@dataclass(frozen=True, kw_only=True, slots=True)
class FakePricing:
    """Precio sintético por millón de tokens, en micros (solo para pruebas)."""

    input_micros_per_million_tokens: int = 0
    output_micros_per_million_tokens: int = 0

    def __post_init__(self) -> None:
        _validate_non_negative(
            self.input_micros_per_million_tokens,
            "input_micros_per_million_tokens",
        )
        _validate_non_negative(
            self.output_micros_per_million_tokens,
            "output_micros_per_million_tokens",
        )

    def estimate_cost_micros(self, input_tokens: int, output_tokens: int) -> int:
        _validate_non_negative(input_tokens, "input_tokens")
        _validate_non_negative(output_tokens, "output_tokens")
        numerator = (
            input_tokens * self.input_micros_per_million_tokens
            + output_tokens * self.output_micros_per_million_tokens
        )
        return (numerator + 999_999) // 1_000_000


@dataclass(frozen=True, kw_only=True, slots=True)
class FakeReply:
    text: str
    usage: ProviderUsage = field(default_factory=ProviderUsage)

    def __post_init__(self) -> None:
        if type(self.text) is not str:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "FakeReply.text must be a string",
            )
        try:
            self.text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "FakeReply.text must be valid UTF-8",
            ) from exc
        if not isinstance(self.usage, ProviderUsage):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "FakeReply.usage must be ProviderUsage",
            )


@dataclass(frozen=True, kw_only=True, slots=True)
class FakeCall:
    messages: tuple[ProviderMessage, ...]
    response_schema: dict[str, object]
    settings: dict[str, object]


def _minimal_value(schema: object) -> object:
    if type(schema) is not dict:
        return None
    if "const" in schema:
        return copy.deepcopy(schema["const"])
    if "enum" in schema and type(schema["enum"]) is list and schema["enum"]:
        return copy.deepcopy(schema["enum"][0])
    expected = schema.get("type")
    if expected == "object":
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if type(properties) is not dict:
            properties = {}
        if type(required) is not list:
            required = []
        return {
            item: _minimal_value(properties.get(item, {}))
            for item in required
            if type(item) is str
        }
    if expected == "array":
        min_items = schema.get("minItems", 0)
        count = min_items if type(min_items) is int and min_items > 0 else 0
        items = schema.get("items", {})
        return [_minimal_value(items) for _ in range(count)]
    if expected == "string":
        min_length = schema.get("minLength", 0)
        length = min_length if type(min_length) is int and min_length > 0 else 1
        return "x" * length
    if expected == "integer":
        return schema.get("minimum", 0) if type(schema.get("minimum")) is int else 0
    if expected == "number":
        minimum = schema.get("minimum")
        return minimum if type(minimum) in (int, float) and not isinstance(minimum, bool) else 0
    if expected == "boolean":
        return False
    if expected == "null":
        return None
    return None


class FakeProvider:
    """Proveedor determinista en memoria; nunca abre conexiones de red."""

    is_local = True

    def __init__(
        self,
        *,
        provider_id: str = "fake",
        model_id: str = "fake-model",
        model_revision: str = "1.0",
        script: Sequence[FakeReply | ProviderError] = (),
        default_reply: FakeReply | None = None,
        default_usage: ProviderUsage | None = None,
        pricing: FakePricing | None = None,
        on_call: Callable[[FakeCall], None] | None = None,
    ) -> None:
        self._descriptor = ProviderDescriptor(
            provider_id=provider_id,
            model_id=model_id,
            model_revision=model_revision,
        )
        steps: list[FakeReply | ProviderError] = []
        for item in script:
            if not isinstance(item, (FakeReply, ProviderError)):
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    "FakeProvider script items must be FakeReply or ProviderError",
                )
            steps.append(item)
        self._script = tuple(steps)
        if default_reply is not None and not isinstance(default_reply, FakeReply):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "default_reply must be FakeReply",
            )
        if default_usage is not None and not isinstance(default_usage, ProviderUsage):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "default_usage must be ProviderUsage",
            )
        if pricing is not None and not isinstance(pricing, FakePricing):
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "pricing must be FakePricing",
            )
        self._default_reply = default_reply
        self._default_usage = default_usage or ProviderUsage()
        self._pricing = pricing
        self._on_call = on_call
        self._calls: list[FakeCall] = []
        self._index = 0

    @property
    def descriptor(self) -> ProviderDescriptor:
        return self._descriptor

    @property
    def calls(self) -> tuple[FakeCall, ...]:
        return tuple(self._calls)

    @property
    def call_count(self) -> int:
        return len(self._calls)

    def estimate_cost_micros(
        self,
        input_tokens: int,
        output_tokens: int,
    ) -> int | None:
        if self._pricing is None:
            return None
        return self._pricing.estimate_cost_micros(input_tokens, output_tokens)

    def generate(
        self,
        messages: tuple[ProviderMessage, ...],
        response_schema: dict[str, object],
        settings: dict[str, object],
    ) -> ProviderResponse:
        call = FakeCall(
            messages=tuple(messages),
            response_schema=copy.deepcopy(response_schema),
            settings=copy.deepcopy(settings),
        )
        self._calls.append(call)
        step: FakeReply | ProviderError | None = None
        if self._index < len(self._script):
            step = self._script[self._index]
        self._index += 1
        if self._on_call is not None:
            self._on_call(call)
        if isinstance(step, ProviderError):
            raise step
        if isinstance(step, FakeReply):
            reply = step
        elif self._default_reply is not None:
            reply = self._default_reply
        else:
            schema = call.response_schema
            reply = FakeReply(
                text=canonical_json_text(_minimal_value(schema)),
                usage=self._default_usage,
            )
        return ProviderResponse(text=reply.text, usage=reply.usage)
