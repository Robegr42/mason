"""Contrato explícito para transmitir insumos de evaluación (CAI-18).

La autorización documental de CAI-04 no se infiere para casos, rúbricas o
respuestas de evaluación. Los proveedores locales no transmiten datos fuera
del equipo; un proveedor remoto o desconocido exige permiso de evaluación y
procesamiento remoto para **todos** los insumos.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.fields import require_bool, require_id, require_hash, require_token
from ..core.diagnostics import ValidationError
from .errors import ProviderError, ProviderErrorCode


def _error(exc: ValidationError) -> ProviderError:
    return ProviderError(
        ProviderErrorCode.INVALID_REQUEST,
        "; ".join(f"{item.code}: {item.message}" for item in exc.diagnostics),
    )


@dataclass(frozen=True, kw_only=True, slots=True)
class TransmissionInput:
    """Un insumo exacto y su autorización para evaluación."""

    input_type: str
    input_id: str
    input_digest: str
    evaluation_consent: bool = False
    allow_remote_processing: bool = False
    purpose: str = "evaluation"

    def __post_init__(self) -> None:
        try:
            require_token(self.input_type, "input_type")
            require_id(self.input_id, "input_id")
            require_hash(self.input_digest, "input_digest")
            require_bool(self.evaluation_consent, "evaluation_consent")
            require_bool(self.allow_remote_processing, "allow_remote_processing")
            require_token(self.purpose, "purpose")
        except ValidationError as exc:
            raise _error(exc) from exc
        if self.purpose != "evaluation":
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "transmission input purpose must be evaluation",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "input_type": self.input_type,
            "input_id": self.input_id,
            "input_digest": self.input_digest,
            "evaluation_consent": self.evaluation_consent,
            "allow_remote_processing": self.allow_remote_processing,
            "purpose": self.purpose,
        }


@dataclass(frozen=True, kw_only=True, slots=True)
class EvaluationTransmission:
    """Conjunto no vacío de insumos que autoriza la evaluación."""

    inputs: tuple[TransmissionInput, ...]
    purpose: str = "evaluation"

    def __post_init__(self) -> None:
        if type(self.inputs) is not tuple or not self.inputs:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "evaluation transmission requires at least one input",
            )
        if type(self.purpose) is not str or self.purpose != "evaluation":
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "evaluation transmission purpose must be evaluation",
            )
        seen: set[tuple[str, str, str]] = set()
        for index, item in enumerate(self.inputs):
            if not isinstance(item, TransmissionInput):
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    f"evaluation transmission inputs[{index}] must be TransmissionInput",
                )
            key = (item.input_type, item.input_id, item.input_digest)
            if key in seen:
                raise ProviderError(
                    ProviderErrorCode.INVALID_REQUEST,
                    "evaluation transmission contains duplicate inputs",
                )
            seen.add(key)

    def to_dict(self) -> dict[str, object]:
        return {
            "purpose": self.purpose,
            "inputs": [item.to_dict() for item in self.inputs],
        }
