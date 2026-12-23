from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from .canonical import SCHEMA_VERSION, exact_text_sha256
from .errors import ContractError
from .validation import (
    check_record_type,
    ensure_exact_fields,
    ensure_mapping,
    field_names,
    json_bool,
    json_enum,
    json_int,
    json_list,
    json_optional_int,
    json_optional_str,
    json_str,
    require_bool,
    require_diagnostic_code,
    require_entity_schema_version,
    require_enum,
    require_hash,
    require_id,
    require_instance,
    require_int,
    require_optional_date,
    require_optional_hash,
    require_optional_id,
    require_optional_language_tag,
    require_optional_reference_text,
    require_optional_text,
    require_optional_timestamp,
    require_optional_token,
    require_schema_version,
    require_text,
    require_token,
    require_tuple,
)


class PermissionPurpose(Enum):
    KNOWLEDGE = "knowledge"
    CONSTITUTIONAL_SOURCES = "constitutional_sources"
    TRAINING = "training"
    EVALUATION = "evaluation"


class PermissionStatus(Enum):
    ALLOWED = "allowed"
    DENIED = "denied"
    REVIEW_REQUIRED = "review_required"
    UNKNOWN = "unknown"


class SourceStatus(Enum):
    REGISTERED = "registered"
    REVIEW_REQUIRED = "review_required"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    UNAVAILABLE = "unavailable"


class SpanCoverage(Enum):
    FULL_BLOCK = "full_block"
    PARTIAL_BLOCK = "partial_block"
    UNKNOWN = "unknown"


@dataclass(frozen=True, kw_only=True, slots=True)
class SourcePermission:
    purpose: PermissionPurpose
    status: PermissionStatus
    scope: str | None = None
    decided_at: str | None = None
    decided_by: str | None = None
    allow_remote_processing: bool = False
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "source_permission"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_enum(self.purpose, PermissionPurpose, "purpose")
        require_enum(self.status, PermissionStatus, "status")
        require_optional_token(self.scope, "scope")
        require_optional_timestamp(self.decided_at, "decided_at")
        require_optional_token(self.decided_by, "decided_by")
        require_bool(self.allow_remote_processing, "allow_remote_processing")
        if (
            self.allow_remote_processing
            and self.status is not PermissionStatus.ALLOWED
        ):
            raise ContractError(
                "INVALID_STATE",
                "allow_remote_processing requires an allowed purpose permission",
                field="allow_remote_processing",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "purpose": self.purpose.value,
            "status": self.status.value,
            "scope": self.scope,
            "decided_at": self.decided_at,
            "decided_by": self.decided_by,
            "allow_remote_processing": self.allow_remote_processing,
        }

    @classmethod
    def from_dict(cls, data: object) -> SourcePermission:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            purpose=json_enum(mapping["purpose"], PermissionPurpose, "purpose"),
            status=json_enum(mapping["status"], PermissionStatus, "status"),
            scope=json_optional_str(mapping["scope"], "scope"),
            decided_at=json_optional_str(mapping["decided_at"], "decided_at"),
            decided_by=json_optional_str(mapping["decided_by"], "decided_by"),
            allow_remote_processing=json_bool(
                mapping["allow_remote_processing"],
                "allow_remote_processing",
            ),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class SourceRecord:
    project_id: str
    source_id: str
    source_revision: str
    source_type: str
    source_sha256: str
    document_id: str | None = None
    title: str | None = None
    author_or_entity: str | None = None
    document_date: str | None = None
    sanitized_uri: str | None = None
    derived_sha256: str | None = None
    language: str | None = None
    scope: str | None = None
    license: str | None = None
    permissions: tuple[SourcePermission, ...] = ()
    status: SourceStatus = SourceStatus.REGISTERED
    diagnostic_codes: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "source_record"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.project_id, "project_id")
        require_id(self.source_id, "source_id")
        require_id(self.source_revision, "source_revision")
        require_token(self.source_type, "source_type")
        require_hash(self.source_sha256, "source_sha256")
        require_optional_id(self.document_id, "document_id")
        require_optional_text(self.title, "title", max_length=1000)
        require_optional_text(self.author_or_entity, "author_or_entity", max_length=1000)
        require_optional_date(self.document_date, "document_date")
        require_optional_reference_text(self.sanitized_uri, "sanitized_uri")
        require_optional_hash(self.derived_sha256, "derived_sha256")
        require_optional_language_tag(self.language, "language")
        require_optional_token(self.scope, "scope")
        require_optional_text(self.license, "license", max_length=1000)
        require_enum(self.status, SourceStatus, "status")

        permissions = require_tuple(self.permissions, "permissions")
        seen_purposes: set[PermissionPurpose] = set()
        for index, permission in enumerate(permissions):
            require_instance(permission, SourcePermission, f"permissions[{index}]")
            assert isinstance(permission, SourcePermission)
            if permission.purpose in seen_purposes:
                raise ContractError(
                    "DUPLICATE_ITEM",
                    f"duplicate permission for purpose {permission.purpose.value!r}",
                    field="permissions",
                )
            seen_purposes.add(permission.purpose)

        codes = require_tuple(self.diagnostic_codes, "diagnostic_codes")
        seen_codes: set[str] = set()
        for index, code in enumerate(codes):
            validated = require_diagnostic_code(code, f"diagnostic_codes[{index}]")
            if validated in seen_codes:
                raise ContractError(
                    "DUPLICATE_ITEM",
                    f"duplicate diagnostic code {validated!r}",
                    field="diagnostic_codes",
                )
            seen_codes.add(validated)

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "source_id": self.source_id,
            "source_revision": self.source_revision,
            "source_type": self.source_type,
            "source_sha256": self.source_sha256,
            "document_id": self.document_id,
            "title": self.title,
            "author_or_entity": self.author_or_entity,
            "document_date": self.document_date,
            "sanitized_uri": self.sanitized_uri,
            "derived_sha256": self.derived_sha256,
            "language": self.language,
            "scope": self.scope,
            "license": self.license,
            "permissions": [item.to_dict() for item in self.permissions],
            "status": self.status.value,
            "diagnostic_codes": list(self.diagnostic_codes),
        }

    @classmethod
    def from_dict(cls, data: object) -> SourceRecord:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        permission_items = json_list(mapping["permissions"], "permissions")
        permissions = tuple(
            SourcePermission.from_dict(item) for item in permission_items
        )
        codes = tuple(
            json_str(item, f"diagnostic_codes[{index}]")
            for index, item in enumerate(
                json_list(mapping["diagnostic_codes"], "diagnostic_codes")
            )
        )
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            project_id=json_str(mapping["project_id"], "project_id"),
            source_id=json_str(mapping["source_id"], "source_id"),
            source_revision=json_str(mapping["source_revision"], "source_revision"),
            source_type=json_str(mapping["source_type"], "source_type"),
            source_sha256=json_str(mapping["source_sha256"], "source_sha256"),
            document_id=json_optional_str(mapping["document_id"], "document_id"),
            title=json_optional_str(mapping["title"], "title"),
            author_or_entity=json_optional_str(
                mapping["author_or_entity"],
                "author_or_entity",
            ),
            document_date=json_optional_str(mapping["document_date"], "document_date"),
            sanitized_uri=json_optional_str(mapping["sanitized_uri"], "sanitized_uri"),
            derived_sha256=json_optional_str(
                mapping["derived_sha256"],
                "derived_sha256",
            ),
            language=json_optional_str(mapping["language"], "language"),
            scope=json_optional_str(mapping["scope"], "scope"),
            license=json_optional_str(mapping["license"], "license"),
            permissions=permissions,
            status=json_enum(mapping["status"], SourceStatus, "status"),
            diagnostic_codes=codes,
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class DocumentRevision:
    document_id: str
    revision_id: str
    source_id: str
    source_revision: str
    source_sha256: str
    derived_sha256: str
    extractor_name: str
    extractor_version: str
    ir_schema_version: str = "1.0"
    config_sha256: str | None = None
    run_id: str | None = None
    parent_revision_id: str | None = None
    storage_ref: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "document_revision"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.document_id, "document_id")
        require_id(self.revision_id, "revision_id")
        require_id(self.source_id, "source_id")
        require_id(self.source_revision, "source_revision")
        require_hash(self.source_sha256, "source_sha256")
        require_hash(self.derived_sha256, "derived_sha256")
        require_token(self.extractor_name, "extractor_name")
        require_token(self.extractor_version, "extractor_version")
        require_entity_schema_version(
            self.ir_schema_version,
            "ir_schema_version",
        )
        require_optional_hash(self.config_sha256, "config_sha256")
        require_optional_id(self.run_id, "run_id")
        require_optional_id(self.parent_revision_id, "parent_revision_id")
        require_optional_reference_text(self.storage_ref, "storage_ref")
        if self.parent_revision_id == self.revision_id:
            raise ContractError(
                "INVALID_STATE",
                "a document revision cannot be its own parent",
                field="parent_revision_id",
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "document_id": self.document_id,
            "revision_id": self.revision_id,
            "source_id": self.source_id,
            "source_revision": self.source_revision,
            "source_sha256": self.source_sha256,
            "derived_sha256": self.derived_sha256,
            "extractor_name": self.extractor_name,
            "extractor_version": self.extractor_version,
            "ir_schema_version": self.ir_schema_version,
            "config_sha256": self.config_sha256,
            "run_id": self.run_id,
            "parent_revision_id": self.parent_revision_id,
            "storage_ref": self.storage_ref,
        }

    @classmethod
    def from_dict(cls, data: object) -> DocumentRevision:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            document_id=json_str(mapping["document_id"], "document_id"),
            revision_id=json_str(mapping["revision_id"], "revision_id"),
            source_id=json_str(mapping["source_id"], "source_id"),
            source_revision=json_str(mapping["source_revision"], "source_revision"),
            source_sha256=json_str(mapping["source_sha256"], "source_sha256"),
            derived_sha256=json_str(mapping["derived_sha256"], "derived_sha256"),
            extractor_name=json_str(mapping["extractor_name"], "extractor_name"),
            extractor_version=json_str(mapping["extractor_version"], "extractor_version"),
            ir_schema_version=json_str(
                mapping["ir_schema_version"],
                "ir_schema_version",
            ),
            config_sha256=json_optional_str(mapping["config_sha256"], "config_sha256"),
            run_id=json_optional_str(mapping["run_id"], "run_id"),
            parent_revision_id=json_optional_str(
                mapping["parent_revision_id"],
                "parent_revision_id",
            ),
            storage_ref=json_optional_str(mapping["storage_ref"], "storage_ref"),
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class EvidenceSpan:
    span_id: str
    source_id: str
    source_revision: str
    document_id: str
    revision_id: str
    derived_sha256: str
    block_id: str
    offset_start: int
    offset_end: int
    excerpt_sha256: str
    excerpt: str | None = None
    coverage: SpanCoverage = SpanCoverage.UNKNOWN
    page: int | None = None
    section: str | None = None
    locator: str | None = None
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[str] = "evidence_span"

    def __post_init__(self) -> None:
        require_schema_version(self.schema_version)
        require_id(self.span_id, "span_id")
        require_id(self.source_id, "source_id")
        require_id(self.source_revision, "source_revision")
        require_id(self.document_id, "document_id")
        require_id(self.revision_id, "revision_id")
        require_hash(self.derived_sha256, "derived_sha256")
        require_id(self.block_id, "block_id")
        start = require_int(self.offset_start, "offset_start")
        end = require_int(self.offset_end, "offset_end")
        if start < 0:
            raise ContractError(
                "INVALID_OFFSET",
                "offset_start must be >= 0",
                field="offset_start",
            )
        if end <= start:
            raise ContractError(
                "INVALID_OFFSET",
                "offset_end must be greater than offset_start",
                field="offset_end",
            )
        require_hash(self.excerpt_sha256, "excerpt_sha256")
        require_enum(self.coverage, SpanCoverage, "coverage")
        if self.page is not None:
            page = require_int(self.page, "page")
            if page < 1:
                raise ContractError(
                    "INVALID_OFFSET",
                    "page is 1-based when present",
                    field="page",
                )
        require_optional_text(self.section, "section", max_length=500)
        require_optional_text(self.locator, "locator", max_length=500)
        if self.excerpt is not None:
            require_text(self.excerpt, "excerpt", max_length=100_000)
            if len(self.excerpt) != end - start:
                raise ContractError(
                    "OFFSET_LENGTH_MISMATCH",
                    "excerpt length must equal offset_end - offset_start in Unicode code points",
                    field="excerpt",
                )
            if exact_text_sha256(self.excerpt) != self.excerpt_sha256:
                raise ContractError(
                    "EXCERPT_HASH_MISMATCH",
                    "excerpt_sha256 does not match the exact excerpt UTF-8 bytes",
                    field="excerpt_sha256",
                )

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": self.RECORD_TYPE,
            "schema_version": self.schema_version,
            "span_id": self.span_id,
            "source_id": self.source_id,
            "source_revision": self.source_revision,
            "document_id": self.document_id,
            "revision_id": self.revision_id,
            "derived_sha256": self.derived_sha256,
            "block_id": self.block_id,
            "offset_start": self.offset_start,
            "offset_end": self.offset_end,
            "excerpt_sha256": self.excerpt_sha256,
            "excerpt": self.excerpt,
            "coverage": self.coverage.value,
            "page": self.page,
            "section": self.section,
            "locator": self.locator,
        }

    @classmethod
    def from_dict(cls, data: object) -> EvidenceSpan:
        mapping = ensure_mapping(data)
        ensure_exact_fields(mapping, field_names(cls))
        check_record_type(mapping, cls.RECORD_TYPE)
        return cls(
            schema_version=json_str(mapping["schema_version"], "schema_version"),
            span_id=json_str(mapping["span_id"], "span_id"),
            source_id=json_str(mapping["source_id"], "source_id"),
            source_revision=json_str(mapping["source_revision"], "source_revision"),
            document_id=json_str(mapping["document_id"], "document_id"),
            revision_id=json_str(mapping["revision_id"], "revision_id"),
            derived_sha256=json_str(mapping["derived_sha256"], "derived_sha256"),
            block_id=json_str(mapping["block_id"], "block_id"),
            offset_start=json_int(mapping["offset_start"], "offset_start"),
            offset_end=json_int(mapping["offset_end"], "offset_end"),
            excerpt_sha256=json_str(mapping["excerpt_sha256"], "excerpt_sha256"),
            excerpt=json_optional_str(mapping["excerpt"], "excerpt"),
            coverage=json_enum(mapping["coverage"], SpanCoverage, "coverage"),
            page=json_optional_int(mapping["page"], "page"),
            section=json_optional_str(mapping["section"], "section"),
            locator=json_optional_str(mapping["locator"], "locator"),
        )
