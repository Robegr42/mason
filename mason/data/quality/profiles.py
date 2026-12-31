"""Explicit, versioned opt-in technical policies independent of permissions."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mason.contracts import ContractError
from mason.contracts.validation import require_hash, require_token

POLICY_VERSION = "quality-profiles-1"
PROFILES = ("general", "literary", "code", "technical", "multilingual")
THRESHOLD_METRICS = ("private_use_ratio", "bidi_mark_ratio",
                     "unassigned_ratio", "uncertain_element_ratio")
THRESHOLD_ACTIONS = ("warning", "review", "reject")
PROSE_KINDS = frozenset({"paragraph", "heading", "title", "prose",
                         "caption", "footnote", "quote"})
PROTECTED_KINDS = frozenset({"code", "math", "equation", "table_cell",
                             "table", "verse", "unknown"})


@dataclass(frozen=True, slots=True)
class TechnicalThreshold:
    metric: str
    action: str
    at_least: float

    def __post_init__(self) -> None:
        if self.metric not in THRESHOLD_METRICS or self.action not in THRESHOLD_ACTIONS:
            raise ContractError("CONFIG_INVALID", "unsupported technical threshold")
        if (type(self.at_least) not in (int, float) or
                not 0 < self.at_least <= 1):
            raise ContractError("CONFIG_INVALID", "threshold must be in (0, 1]")

    def to_dict(self) -> dict[str, object]:
        return {"metric": self.metric, "action": self.action,
                "at_least": float(self.at_least)}


@dataclass(frozen=True, slots=True)
class LanguagePolicy:
    backend: str = "disabled"
    model_path: Path | None = None
    model_sha256: str | None = None
    model_version: str | None = None
    license_id: str | None = None

    def __post_init__(self) -> None:
        if self.backend not in {"disabled", "local_lexicon"}:
            raise ContractError("CONFIG_INVALID", "unsupported language backend")
        if self.backend == "disabled":
            if any(value is not None for value in (
                    self.model_path, self.model_sha256, self.model_version,
                    self.license_id)):
                raise ContractError("CONFIG_INVALID", "disabled detector cannot name a model")
        elif (not isinstance(self.model_path, Path) or
              self.model_sha256 is None or self.model_version is None or
              self.license_id is None):
            raise ContractError("CONFIG_INVALID", "local detector requires model identity")
        if self.model_sha256 is not None:
            require_hash(self.model_sha256, "model_sha256")
        if self.model_version is not None:
            require_token(self.model_version, "model_version")
        if self.license_id is not None:
            require_token(self.license_id, "license_id")


@dataclass(frozen=True, slots=True)
class QualityPolicy:
    profile: str = "general"
    thresholds: tuple[TechnicalThreshold, ...] = ()
    language: LanguagePolicy = LanguagePolicy()

    def __post_init__(self) -> None:
        if self.profile not in PROFILES:
            raise ContractError("CONFIG_INVALID", "unsupported quality profile")
        if (type(self.thresholds) is not tuple or
                any(not isinstance(item, TechnicalThreshold)
                    for item in self.thresholds)):
            raise ContractError("CONFIG_INVALID", "invalid technical thresholds")
        if len({(item.metric, item.action) for item in self.thresholds}) != len(self.thresholds):
            raise ContractError("CONFIG_INVALID", "duplicate technical threshold")
        if not isinstance(self.language, LanguagePolicy):
            raise ContractError("CONFIG_INVALID", "invalid language policy")

    def effective_dict(self, relative_path=None) -> dict[str, object]:
        language: dict[str, object] = {"backend": self.language.backend}
        if self.language.backend == "local_lexicon":
            path = self.language.model_path
            language.update({"model_path": relative_path(path) if relative_path else str(path),
                             "model_sha256": self.language.model_sha256,
                             "model_version": self.language.model_version,
                             "license_id": self.language.license_id})
        return {"policy_version": POLICY_VERSION,
                "profile": self.profile,
                "thresholds": [item.to_dict() for item in self.thresholds],
                "language": language}


def language_eligible(kind: str, profile: str) -> bool:
    if kind in PROTECTED_KINDS:
        return False
    if kind == "text":
        return profile != "code"
    return kind in PROSE_KINDS
