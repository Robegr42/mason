"""Proveedores, plantillas y límites de ejecución constitucional (CAI-04)."""

from .cache import (
    MemoryResultCache,
    ResultCache,
    SQLiteResultCache,
    build_cache_key,
)
from .errors import (
    TRANSIENT_PROVIDER_ERRORS,
    ProviderError,
    ProviderErrorCode,
)
from .execution import (
    ExecutionClock,
    ExecutionLimits,
    ExecutionPolicy,
    ExecutionResult,
    GenerationRequest,
    ProviderExecutor,
)
from .fake import FakeCall, FakePricing, FakeProvider, FakeReply
from .ports import (
    MessageRole,
    Provider,
    ProviderDescriptor,
    ProviderMessage,
    ProviderResponse,
    ProviderUsage,
)
from .validation import (
    validate_extraction_response,
    validate_payload,
    validate_structured_response,
)
from .transmission import EvaluationTransmission, TransmissionInput
from .local_transformers import LocalTransformersProvider

__all__ = [
    "EvaluationTransmission",
    "ExecutionClock",
    "ExecutionLimits",
    "ExecutionPolicy",
    "ExecutionResult",
    "FakeCall",
    "FakePricing",
    "FakeProvider",
    "FakeReply",
    "GenerationRequest",
    "LocalTransformersProvider",
    "MemoryResultCache",
    "MessageRole",
    "Provider",
    "ProviderDescriptor",
    "ProviderError",
    "ProviderErrorCode",
    "ProviderExecutor",
    "ProviderMessage",
    "ProviderResponse",
    "ProviderUsage",
    "ResultCache",
    "SQLiteResultCache",
    "TRANSIENT_PROVIDER_ERRORS",
    "TransmissionInput",
    "build_cache_key",
    "validate_extraction_response",
    "validate_payload",
    "validate_structured_response",
]
