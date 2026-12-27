"""Representación inmutable y snapshots canónicos del IR documental 1.x."""
from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Mapping
from types import MappingProxyType
import math
from enum import Enum
from mason.contracts import (ContractError, DocumentRevision, SourceRecord,
                             canonical_json_bytes, canonical_sha256, parse_json_object)
from mason.contracts.validation import (require_id, require_token, require_diagnostic_code,
                                        require_optional_reference_text)


def fail(code: str, message: str) -> None:
    raise ContractError(code, message)


def fields(data: object, expected: set[str]) -> dict:
    if type(data) is not dict or set(data) != expected:
        fail("INVALID_FIELDS", "object has missing or unknown fields")
    return data


def optional_fields(data: object, required: set[str], optional: set[str]) -> dict:
    if type(data) is not dict or not required <= data.keys() or data.keys() - required - optional:
        fail("INVALID_FIELDS", "object has missing or unknown fields")
    return data


def freeze_json(value: object) -> object:
    """Copy JSON values recursively into immutable containers."""
    if isinstance(value, Mapping):
        if any(type(k) is not str for k in value):
            fail("INVALID_JSON_KEY", "attribute keys must be strings")
        return MappingProxyType({k: freeze_json(v) for k, v in value.items()})
    if type(value) in (list, tuple):
        return tuple(freeze_json(v) for v in value)
    canonical_json_bytes(value)
    return value


def thaw_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {k: thaw_json(v) for k, v in value.items()}
    if type(value) is tuple:
        return [thaw_json(v) for v in value]
    return value


def freeze_mapping(value: object, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        fail("INVALID_TYPE", f"{name} must be an object")
    frozen = freeze_json(value)
    canonical_json_bytes(thaw_json(frozen))
    return frozen


def validate_location(page: int | None, section: str | None) -> None:
    if page is not None and (type(page) is not int or page < 1):
        fail("INVALID_LOCATOR", "page must be a positive integer")
    if section is not None and (type(section) is not str or not section.strip()):
        fail("INVALID_LOCATOR", "section must be nonempty")
    canonical_json_bytes(section)


def stable_block_id(document_id: str, locator: str) -> str:
    require_id(document_id, "document_id")
    require_optional_reference_text(locator, "locator")
    if locator is None:
        fail("INVALID_LOCATOR", "locator is required")
    return "b-" + canonical_sha256({"document_id": document_id, "locator": locator})


@dataclass(frozen=True, slots=True)
class Provenance:
    source_id: str
    source_revision: str
    locator: str
    page: int | None = None
    section: str | None = None
    bbox: tuple[float, float, float, float] | None = None
    bbox_space: str | None = None
    extractor: str | None = None
    extractor_version: str | None = None
    attributes: Mapping[str, object] = field(default_factory=dict)
    def __post_init__(self):
        require_id(self.source_id, "source_id")
        require_id(self.source_revision, "source_revision")
        require_optional_reference_text(self.locator, "locator")
        if self.locator is None:
            fail("INVALID_LOCATOR", "locator is required")
        validate_location(self.page, self.section)
        if self.bbox is not None:
            if (type(self.bbox) is not tuple or len(self.bbox) != 4 or
                any(type(v) not in (int, float) or not math.isfinite(v) for v in self.bbox) or
                self.bbox[0] > self.bbox[2] or self.bbox[1] > self.bbox[3]):
                fail("INVALID_BBOX", "bbox must contain finite ordered coordinates")
            require_token(self.bbox_space, "bbox_space")
        elif self.bbox_space is not None:
            fail("INVALID_BBOX", "bbox_space requires bbox")
        if self.extractor is not None:
            require_token(self.extractor, "extractor")
        if self.extractor_version is not None:
            require_token(self.extractor_version, "extractor_version")
            if self.extractor is None:
                fail("INVALID_PROVENANCE", "extractor_version requires extractor")
        object.__setattr__(self, "attributes", freeze_mapping(self.attributes, "attributes"))
    def to_dict(self):
        data = {"source_id": self.source_id, "source_revision": self.source_revision, "locator": self.locator}
        for key in ("page", "section", "bbox", "bbox_space", "extractor", "extractor_version"):
            value = getattr(self, key)
            if value is not None:
                data[key] = list(value) if key == "bbox" else value
        if self.attributes:
            data["attributes"] = thaw_json(self.attributes)
        return data
    @classmethod
    def from_dict(cls, value):
        d = dict(optional_fields(value, {"source_id", "source_revision", "locator"},
                                {"page", "section", "bbox", "bbox_space", "extractor", "extractor_version", "attributes"}))
        if "bbox" in d:
            if type(d["bbox"]) is not list:
                fail("INVALID_BBOX", "bbox must be an array")
            d["bbox"] = tuple(d["bbox"])
        return cls(**d)


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    FATAL = "fatal"


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    message: str
    severity: Severity = Severity.INFO
    stage: str = "unknown"
    locator: str | None = None
    details: Mapping[str, object] = field(default_factory=dict)
    def __post_init__(self):
        require_diagnostic_code(self.code, "code")
        if type(self.message) is not str or not self.message.strip():
            fail("INVALID_DIAGNOSTIC", "diagnostic message is required")
        canonical_json_bytes(self.message)
        if not isinstance(self.severity, Severity):
            fail("INVALID_DIAGNOSTIC", "severity must be a Severity")
        require_token(self.stage, "stage")
        require_optional_reference_text(self.locator, "locator")
        object.__setattr__(self, "details", freeze_mapping(self.details, "details"))
    def to_dict(self):
        data = {"code": self.code, "message": self.message}
        if self.severity is not Severity.INFO:
            data["severity"] = self.severity.value
        if self.stage != "unknown":
            data["stage"] = self.stage
        if self.locator is not None:
            data["locator"] = self.locator
        if self.details:
            data["details"] = thaw_json(self.details)
        return data
    @classmethod
    def from_dict(cls, value):
        d = dict(optional_fields(value, {"code", "message"}, {"severity", "stage", "locator", "details"}))
        if "severity" in d:
            try:
                d["severity"] = Severity(d["severity"])
            except (ValueError, TypeError):
                fail("INVALID_DIAGNOSTIC", "unknown severity")
        return cls(**d)


@dataclass(frozen=True, slots=True)
class Block:
    block_id: str
    kind: str
    text: str | None
    provenance: tuple[Provenance, ...]
    children: tuple[Block, ...] = ()
    partial: bool = False
    page: int | None = None
    section: str | None = None
    locator: str | None = None
    attributes: Mapping[str, object] = field(default_factory=dict)
    def __post_init__(self):
        require_id(self.block_id, "block_id")
        require_token(self.kind, "kind")
        if type(self.children) is not tuple or any(not isinstance(x, Block) for x in self.children):
            fail("INVALID_BLOCK", "children must be a tuple of blocks")
        if type(self.provenance) is not tuple or not self.provenance or any(not isinstance(x, Provenance) for x in self.provenance):
            fail("INVALID_PROVENANCE", "at least one provenance is required")
        if type(self.partial) is not bool:
            fail("INVALID_BLOCK", "partial must be bool")
        if self.children and self.text is not None:
            fail("DUPLICATE_TEXT", "parent blocks cannot contain text")
        if not self.children and self.text is None and not self.partial:
            fail("MISSING_TEXT", "missing leaf text must be partial")
        if self.text is not None:
            if type(self.text) is not str or not self.text:
                fail("INVALID_TEXT", "text must be nonempty or absent")
            canonical_json_bytes(self.text)
        validate_location(self.page, self.section)
        require_optional_reference_text(self.locator, "locator")
        object.__setattr__(self, "attributes", freeze_mapping(self.attributes, "attributes"))
    def leaves(self):
        return tuple(leaf for child in self.children for leaf in child.leaves()) if self.children else (self,)
    def to_dict(self):
        data = {"block_id": self.block_id, "kind": self.kind, "text": self.text,
                "provenance": [p.to_dict() for p in self.provenance],
                "children": [c.to_dict() for c in self.children], "partial": self.partial,
                "page": self.page, "section": self.section, "locator": self.locator}
        if self.attributes:
            data["attributes"] = thaw_json(self.attributes)
        return data
    @classmethod
    def from_dict(cls, value):
        d = optional_fields(value, {"block_id", "kind", "text", "provenance", "children", "partial", "page", "section", "locator"}, {"attributes"})
        if type(d["children"]) is not list or type(d["provenance"]) is not list:
            fail("INVALID_BLOCK", "children and provenance must be arrays")
        return cls(d["block_id"], d["kind"], d["text"], tuple(Provenance.from_dict(p) for p in d["provenance"]),
                   tuple(cls.from_dict(c) for c in d["children"]), d["partial"], d["page"], d["section"], d["locator"], d.get("attributes", {}))


def derived_digest(blocks: tuple[Block, ...]) -> str:
    return canonical_sha256({"algorithm": "mason-leaves-1", "leaves": [
        {"block_id": b.block_id, "text": b.text} for root in blocks for b in root.leaves()]})


@dataclass(frozen=True, slots=True)
class Source:
    """Source bytes are supplied explicitly; metadata remains in SourceRecord."""
    record: SourceRecord
    content: bytes
    def __post_init__(self):
        from mason.contracts import sha256_bytes
        if not isinstance(self.record, SourceRecord) or type(self.content) is not bytes:
            fail("INVALID_SOURCE", "expected SourceRecord and bytes")
        if sha256_bytes(self.content) != self.record.source_sha256:
            fail("SOURCE_HASH_MISMATCH", "source bytes differ")


@dataclass(frozen=True, slots=True)
class Document:
    project_id: str
    revision: DocumentRevision
    blocks: tuple[Block, ...]
    diagnostics: tuple[Diagnostic, ...] = ()
    partial: bool = False
    def __post_init__(self):
        require_id(self.project_id, "project_id")
        if not isinstance(self.revision, DocumentRevision) or self.revision.ir_schema_version not in ("1.0", "1.1"):
            fail("UNSUPPORTED_SCHEMA_VERSION", "expected DocumentIR 1.0 or 1.1")
        if self.revision.extractor_name == "utf8":
            fail("INCOMPATIBLE_HASH", "historical utf8 revisions use a different digest")
        if type(self.blocks) is not tuple or not self.blocks or any(not isinstance(x, Block) for x in self.blocks):
            fail("INVALID_DOCUMENT", "blocks must be a nonempty tuple")
        if type(self.diagnostics) is not tuple or any(not isinstance(x, Diagnostic) for x in self.diagnostics):
            fail("INVALID_DOCUMENT", "diagnostics must be a tuple")
        if type(self.partial) is not bool:
            fail("INVALID_DOCUMENT", "partial must be bool")
        seen = set()
        partial_blocks = []
        def visit(b):
            if b.block_id in seen:
                fail("DUPLICATE_BLOCK", "block IDs must be unique and tree acyclic")
            seen.add(b.block_id)
            partial_blocks.append(b.partial)
            for c in b.children:
                visit(c)
        for b in self.blocks:
            visit(b)
        if self.revision.ir_schema_version == "1.0":
            def extended(b):
                return bool(b.attributes or any(len(p.to_dict()) > 3 for p in b.provenance) or any(extended(c) for c in b.children))
            if any(extended(b) for b in self.blocks) or any(len(d.to_dict()) > 2 for d in self.diagnostics):
                fail("UNSUPPORTED_SCHEMA_VERSION", "extended metadata requires DocumentIR 1.1")
        if any(partial_blocks) and not self.partial:
            fail("INVALID_PARTIALITY", "partial leaves require a partial document")
        if derived_digest(self.blocks) != self.revision.derived_sha256:
            fail("DERIVED_HASH_MISMATCH", "leaf digest differs from revision")
    def leaves(self):
        return tuple(leaf for block in self.blocks for leaf in block.leaves())
    def to_dict(self):
        return {"record_type": "document_ir", "ir_schema_version": self.revision.ir_schema_version, "project_id": self.project_id,
                "revision": self.revision.to_dict(), "blocks": [b.to_dict() for b in self.blocks],
                "diagnostics": [d.to_dict() for d in self.diagnostics], "partial": self.partial}
    @classmethod
    def from_dict(cls, value):
        d = fields(value, {"record_type", "ir_schema_version", "project_id", "revision", "blocks", "diagnostics", "partial"})
        if d["record_type"] != "document_ir" or d["ir_schema_version"] not in ("1.0", "1.1"):
            fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported document schema")
        if type(d["blocks"]) is not list or type(d["diagnostics"]) is not list:
            fail("INVALID_DOCUMENT", "blocks and diagnostics must be arrays")
        if d["ir_schema_version"] == "1.0":
            def check_legacy(block):
                b = fields(block, {"block_id", "kind", "text", "provenance", "children", "partial", "page", "section", "locator"})
                if type(b["children"]) is not list or type(b["provenance"]) is not list:
                    fail("INVALID_BLOCK", "children and provenance must be arrays")
                for provenance in b["provenance"]:
                    fields(provenance, {"source_id", "source_revision", "locator"})
                for child in b["children"]:
                    check_legacy(child)
            for block in d["blocks"]:
                check_legacy(block)
            for diagnostic in d["diagnostics"]:
                fields(diagnostic, {"code", "message"})
        revision = DocumentRevision.from_dict(d["revision"])
        if d["ir_schema_version"] != revision.ir_schema_version:
            fail("UNSUPPORTED_SCHEMA_VERSION", "document and revision schema versions differ")
        return cls(d["project_id"], revision, tuple(Block.from_dict(b) for b in d["blocks"]),
                   tuple(Diagnostic.from_dict(x) for x in d["diagnostics"]), d["partial"])
    def snapshot(self) -> bytes:
        payload = self.to_dict()
        return canonical_json_bytes({"snapshot_sha256": canonical_sha256(payload), "document": payload})
    @classmethod
    def from_snapshot(cls, raw: str | bytes):
        envelope = fields(parse_json_object(raw), {"snapshot_sha256", "document"})
        if envelope["snapshot_sha256"] != canonical_sha256(envelope["document"]):
            fail("SNAPSHOT_HASH_MISMATCH", "snapshot digest differs")
        return cls.from_dict(envelope["document"])


class ExtractionState(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    state: ExtractionState
    document: Document | None = None
    diagnostics: tuple[Diagnostic, ...] = ()
    def __post_init__(self):
        if not isinstance(self.state, ExtractionState) or type(self.diagnostics) is not tuple or any(not isinstance(x, Diagnostic) for x in self.diagnostics):
            fail("INVALID_RESULT", "invalid extraction result")
        if self.state is ExtractionState.FAILED:
            if self.document is not None or not self.diagnostics:
                fail("INVALID_RESULT", "failure requires diagnostics and no document")
        elif not isinstance(self.document, Document) or self.document.partial != (self.state is ExtractionState.PARTIAL):
            fail("INVALID_RESULT", "result state and document disagree")
