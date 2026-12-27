"""Reporte inmutable de normalización conservadora sin texto fuente."""
from __future__ import annotations

from dataclasses import dataclass

from mason.contracts import ContractError, canonical_json_bytes
from mason.contracts.validation import (require_hash, require_id,
                                        require_optional_id, require_token)
from mason.data.document import Document

NORMALIZATION_REPORT_SCHEMA_VERSION = "1.0"


def _fail(code: str, message: str) -> None:
    raise ContractError(code, message)


def _nonempty_text(value: object, field: str) -> str:
    if type(value) is not str or not value.strip():
        _fail("INVALID_NORMALIZATION_REPORT", f"{field} must be a nonempty string")
    canonical_json_bytes(value)
    return value


@dataclass(frozen=True, slots=True)
class NormalizationChange:
    block_id: str
    block_kind: str
    rule: str
    rule_version: str
    count: int
    reason: str
    before_length: int
    after_length: int

    def __post_init__(self) -> None:
        require_id(self.block_id, "block_id")
        require_token(self.block_kind, "block_kind")
        require_token(self.rule, "rule")
        require_token(self.rule_version, "rule_version")
        require_token(self.reason, "reason")
        if type(self.count) is not int or self.count < 1:
            _fail("INVALID_NORMALIZATION_REPORT", "change count must be positive")
        for name in ("before_length", "after_length"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                _fail("INVALID_NORMALIZATION_REPORT",
                      f"{name} must be a non-negative integer")

    def to_dict(self) -> dict[str, object]:
        return {
            "block_id": self.block_id,
            "block_kind": self.block_kind,
            "rule": self.rule,
            "rule_version": self.rule_version,
            "count": self.count,
            "reason": self.reason,
            "before_length": self.before_length,
            "after_length": self.after_length,
        }

    @classmethod
    def from_dict(cls, value: object) -> "NormalizationChange":
        keys = {"block_id", "block_kind", "rule", "rule_version", "count",
                "reason", "before_length", "after_length"}
        if type(value) is not dict or set(value) != keys:
            _fail("INVALID_NORMALIZATION_REPORT",
                  "normalization change has missing or unknown fields")
        return cls(**value)


@dataclass(frozen=True, slots=True)
class NormalizationBlockProfile:
    block_id: str
    block_kind: str
    profile: str
    reason: str

    def __post_init__(self) -> None:
        require_id(self.block_id, "block_id")
        require_token(self.block_kind, "block_kind")
        if self.profile not in {"prose", "protected", "abstained"}:
            _fail("INVALID_NORMALIZATION_REPORT", "unknown block normalization profile")
        require_token(self.reason, "reason")

    def to_dict(self) -> dict[str, object]:
        return {
            "block_id": self.block_id,
            "block_kind": self.block_kind,
            "profile": self.profile,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, value: object) -> "NormalizationBlockProfile":
        keys = {"block_id", "block_kind", "profile", "reason"}
        if type(value) is not dict or set(value) != keys:
            _fail("INVALID_NORMALIZATION_REPORT",
                  "block profile has missing or unknown fields")
        return cls(**value)


@dataclass(frozen=True, slots=True)
class NormalizationReport:
    schema_version: str
    profile: str
    rules_sha256: str
    changed: bool
    document_partial: bool
    input_revision_id: str
    output_revision_id: str
    parent_revision_id: str | None
    changes: tuple[NormalizationChange, ...]
    block_profiles: tuple[NormalizationBlockProfile, ...]

    def __post_init__(self) -> None:
        if self.schema_version != NORMALIZATION_REPORT_SCHEMA_VERSION:
            _fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported normalization report schema")
        _nonempty_text(self.profile, "profile")
        require_hash(self.rules_sha256, "rules_sha256")
        if type(self.changed) is not bool or type(self.document_partial) is not bool:
            _fail("INVALID_NORMALIZATION_REPORT", "changed and document_partial must be bool")
        require_id(self.input_revision_id, "input_revision_id")
        require_id(self.output_revision_id, "output_revision_id")
        require_optional_id(self.parent_revision_id, "parent_revision_id")
        if type(self.changes) is not tuple or any(
                not isinstance(item, NormalizationChange) for item in self.changes):
            _fail("INVALID_NORMALIZATION_REPORT", "changes must be a tuple")
        if type(self.block_profiles) is not tuple or any(
                not isinstance(item, NormalizationBlockProfile)
                for item in self.block_profiles):
            _fail("INVALID_NORMALIZATION_REPORT", "block_profiles must be a tuple")
        if self.changed:
            if not self.changes:
                _fail("INVALID_NORMALIZATION_REPORT",
                      "changed report requires at least one change")
            if self.parent_revision_id != self.input_revision_id:
                _fail("INVALID_NORMALIZATION_REPORT",
                      "changed report parent must be the input revision")
            if self.output_revision_id == self.input_revision_id:
                _fail("INVALID_NORMALIZATION_REPORT",
                      "changed report requires a derived revision")
        else:
            if self.changes:
                _fail("INVALID_NORMALIZATION_REPORT",
                      "unchanged report cannot contain changes")
            if self.parent_revision_id is not None:
                _fail("INVALID_NORMALIZATION_REPORT",
                      "unchanged report cannot have a parent revision")
            if self.output_revision_id != self.input_revision_id:
                _fail("INVALID_NORMALIZATION_REPORT",
                      "unchanged report must preserve the input revision")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "profile": self.profile,
            "rules_sha256": self.rules_sha256,
            "changed": self.changed,
            "document_partial": self.document_partial,
            "input_revision_id": self.input_revision_id,
            "output_revision_id": self.output_revision_id,
            "parent_revision_id": self.parent_revision_id,
            "changes": [item.to_dict() for item in self.changes],
            "block_profiles": [item.to_dict() for item in self.block_profiles],
        }

    @classmethod
    def from_dict(cls, value: object) -> "NormalizationReport":
        keys = {
            "schema_version", "profile", "rules_sha256", "changed",
            "document_partial", "input_revision_id", "output_revision_id",
            "parent_revision_id", "changes", "block_profiles",
        }
        if type(value) is not dict or set(value) != keys:
            _fail("INVALID_NORMALIZATION_REPORT",
                  "normalization report has missing or unknown fields")
        if type(value["changes"]) is not list or type(value["block_profiles"]) is not list:
            _fail("INVALID_NORMALIZATION_REPORT",
                  "changes and block_profiles must be arrays")
        return cls(
            schema_version=value["schema_version"],
            profile=value["profile"],
            rules_sha256=value["rules_sha256"],
            changed=value["changed"],
            document_partial=value["document_partial"],
            input_revision_id=value["input_revision_id"],
            output_revision_id=value["output_revision_id"],
            parent_revision_id=value["parent_revision_id"],
            changes=tuple(NormalizationChange.from_dict(item)
                          for item in value["changes"]),
            block_profiles=tuple(NormalizationBlockProfile.from_dict(item)
                                 for item in value["block_profiles"]),
        )


@dataclass(frozen=True, slots=True)
class NormalizationResult:
    document: Document
    report: NormalizationReport

    def __post_init__(self) -> None:
        if not isinstance(self.document, Document):
            _fail("INVALID_NORMALIZATION_REPORT", "expected Document")
        if not isinstance(self.report, NormalizationReport):
            _fail("INVALID_NORMALIZATION_REPORT", "expected NormalizationReport")
        if self.report.output_revision_id != self.document.revision.revision_id:
            _fail("INVALID_NORMALIZATION_REPORT",
                  "normalization report output differs from selected document")
