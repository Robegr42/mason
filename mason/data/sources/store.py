"""Almacén local inmutable de snapshots DocumentIR por revisión."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
import os
import tempfile

from mason.contracts import (ContractError, DocumentRevision, canonical_sha256,
                             parse_json_object, sha256_bytes)
from mason.contracts.validation import (require_entity_schema_version, require_hash,
                                        require_id, require_token)
from mason.data.document import Document

SNAPSHOT_REF_SCHEMA_VERSION = "1.0"
REVISIONS_DIR = ("sources", "revisions")


def _fail(code: str, message: str) -> None:
    raise ContractError(code, message)


def _legacy_path(revision_id: str) -> str:
    return "/".join((*REVISIONS_DIR, f"{revision_id}.json"))


def _valid_path(project_id: str, revision_id: str) -> str:
    return f"sources/projects/{project_id}/revisions/{revision_id}.json"


@dataclass(frozen=True, slots=True)
class SnapshotRef:
    project_id: str
    document_id: str
    revision_id: str
    source_id: str
    source_revision: str
    source_sha256: str
    derived_sha256: str
    extractor_name: str
    extractor_version: str
    ir_schema_version: str
    partial: bool
    snapshot_sha256: str
    file_sha256: str
    size_bytes: int
    path: str
    schema_version: str = SNAPSHOT_REF_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != SNAPSHOT_REF_SCHEMA_VERSION:
            _fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported snapshot reference schema")
        require_id(self.project_id, "project_id")
        require_id(self.document_id, "document_id")
        require_id(self.revision_id, "revision_id")
        require_id(self.source_id, "source_id")
        require_id(self.source_revision, "source_revision")
        require_hash(self.source_sha256, "source_sha256")
        require_hash(self.derived_sha256, "derived_sha256")
        require_token(self.extractor_name, "extractor_name")
        require_token(self.extractor_version, "extractor_version")
        require_entity_schema_version(self.ir_schema_version, "ir_schema_version")
        if self.ir_schema_version not in ("1.0", "1.1"):
            _fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported DocumentIR version")
        if type(self.partial) is not bool:
            _fail("INVALID_TYPE", "partial must be bool")
        require_hash(self.snapshot_sha256, "snapshot_sha256")
        require_hash(self.file_sha256, "file_sha256")
        if type(self.size_bytes) is not int or self.size_bytes < 1:
            _fail("INVALID_TYPE", "size_bytes must be positive")
        if type(self.path) is not str or self.path not in (_valid_path(self.project_id, self.revision_id), _legacy_path(self.revision_id)):
            _fail("INVALID_REFERENCE", "snapshot path does not match revision")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "document_id": self.document_id,
            "revision_id": self.revision_id,
            "source_id": self.source_id,
            "source_revision": self.source_revision,
            "source_sha256": self.source_sha256,
            "derived_sha256": self.derived_sha256,
            "extractor_name": self.extractor_name,
            "extractor_version": self.extractor_version,
            "ir_schema_version": self.ir_schema_version,
            "partial": self.partial,
            "snapshot_sha256": self.snapshot_sha256,
            "file_sha256": self.file_sha256,
            "size_bytes": self.size_bytes,
            "path": self.path,
        }

    @classmethod
    def from_dict(cls, value: object) -> "SnapshotRef":
        keys = {
            "schema_version", "project_id", "document_id", "revision_id",
            "source_id", "source_revision", "source_sha256", "derived_sha256",
            "extractor_name", "extractor_version", "ir_schema_version",
            "partial", "snapshot_sha256", "file_sha256", "size_bytes", "path",
        }
        if type(value) is not dict or set(value) != keys:
            _fail("INVALID_REFERENCE", "snapshot reference has missing or unknown fields")
        data = value
        if data["schema_version"] != SNAPSHOT_REF_SCHEMA_VERSION:
            _fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported snapshot reference schema")
        for name in ("project_id", "document_id", "revision_id", "source_id",
                     "source_revision", "source_sha256", "derived_sha256",
                     "extractor_name", "extractor_version", "ir_schema_version",
                     "snapshot_sha256", "file_sha256", "path"):
            if type(data[name]) is not str:
                _fail("INVALID_TYPE", f"{name} must be a string")
        if type(data["size_bytes"]) is not int:
            _fail("INVALID_TYPE", "size_bytes must be an int")
        return cls(
            project_id=data["project_id"],
            document_id=data["document_id"],
            revision_id=data["revision_id"],
            source_id=data["source_id"],
            source_revision=data["source_revision"],
            source_sha256=data["source_sha256"],
            derived_sha256=data["derived_sha256"],
            extractor_name=data["extractor_name"],
            extractor_version=data["extractor_version"],
            ir_schema_version=data["ir_schema_version"],
            partial=data["partial"],
            snapshot_sha256=data["snapshot_sha256"],
            file_sha256=data["file_sha256"],
            size_bytes=data["size_bytes"],
            path=data["path"],
            schema_version=data["schema_version"],
        )


def _ref_for(document: Document, raw: bytes) -> SnapshotRef:
    revision: DocumentRevision = document.revision
    envelope = parse_json_object(raw)
    snapshot_sha = envelope["snapshot_sha256"]
    if type(snapshot_sha) is not str:
        _fail("SNAPSHOT_HASH_MISMATCH", "invalid snapshot digest")
    return SnapshotRef(
        project_id=document.project_id,
        document_id=revision.document_id,
        revision_id=revision.revision_id,
        source_id=revision.source_id,
        source_revision=revision.source_revision,
        source_sha256=revision.source_sha256,
        derived_sha256=revision.derived_sha256,
        extractor_name=revision.extractor_name,
        extractor_version=revision.extractor_version,
        ir_schema_version=revision.ir_schema_version,
        partial=document.partial,
        snapshot_sha256=snapshot_sha,
        file_sha256=sha256_bytes(raw),
        size_bytes=len(raw),
        path=_valid_path(document.project_id, revision.revision_id),
    )


class SnapshotStore:
    """Escritura atómica e inmutable y lectura verificada de snapshots."""

    def __init__(self, storage_root: str | Path, *, project_id: str):
        self.storage_root = Path(storage_root).resolve()
        self.project_id = require_id(project_id, "project_id")
        self.revisions_dir = self.storage_root / "sources" / "projects" / self.project_id / "revisions"

    def _check_directory(self) -> None:
        if self.revisions_dir.resolve() != self.revisions_dir:
            _fail("SOURCE_ACCESS_DENIED", "snapshot directory contains a symlink")

    def path_for(self, revision_id: str) -> Path:
        require_id(revision_id, "revision_id")
        return self.revisions_dir / f"{revision_id}.json"

    def write(self, document: Document) -> SnapshotRef:
        if not isinstance(document, Document):
            _fail("INVALID_DOCUMENT", "expected Document")
        if document.project_id != self.project_id:
            _fail("SOURCE_ACCESS_DENIED", "document belongs to another project")
        self._check_directory()
        raw = document.snapshot()
        ref = _ref_for(document, raw)
        target = self.path_for(ref.revision_id)
        self.revisions_dir.mkdir(parents=True, exist_ok=True)
        self._check_directory()
        if target.resolve() != target:
            _fail("SOURCE_ACCESS_DENIED", "snapshot path contains a symlink")
        if target.exists():
            existing = target.read_bytes()
            if existing != raw:
                _fail("SNAPSHOT_CONFLICT", "revision snapshot already exists with different bytes")
            return ref
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{ref.revision_id}.", suffix=".tmp", dir=self.revisions_dir
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temp_name, target)
            except FileExistsError:
                if target.read_bytes() != raw:
                    _fail("SNAPSHOT_CONFLICT", "revision snapshot already exists with different bytes")
            os.unlink(temp_name)
            self._sync_directory()
        except BaseException:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise
        return ref

    def _sync_directory(self) -> None:
        try:
            fd = os.open(self.revisions_dir, os.O_RDONLY | os.O_DIRECTORY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    def read(self, ref: SnapshotRef) -> Document:
        if not isinstance(ref, SnapshotRef):
            _fail("INVALID_REFERENCE", "expected SnapshotRef")
        if ref.project_id != self.project_id:
            _fail("SOURCE_ACCESS_DENIED", "reference belongs to another project")
        target = self.storage_root / ref.path
        if target.resolve() != target:
            _fail("SOURCE_ACCESS_DENIED", "snapshot path contains a symlink")
        try:
            raw = target.read_bytes()
        except FileNotFoundError:
            _fail("SOURCE_REVISION_UNAVAILABLE", "snapshot is missing")
        except OSError as exc:
            _fail("SOURCE_REVISION_UNAVAILABLE", f"cannot read snapshot: {exc}")
        if len(raw) != ref.size_bytes:
            _fail("SNAPSHOT_HASH_MISMATCH", "snapshot size differs")
        if sha256_bytes(raw) != ref.file_sha256:
            _fail("SNAPSHOT_HASH_MISMATCH", "snapshot file digest differs")
        document = Document.from_snapshot(raw)
        derived = replace(_ref_for(document, raw), path=ref.path)
        if derived != ref:
            _fail("SNAPSHOT_HASH_MISMATCH", "snapshot metadata differs from reference")
        revision = document.revision
        if (document.project_id, revision.document_id, revision.revision_id) != (
            ref.project_id, ref.document_id, ref.revision_id
        ):
            _fail("SNAPSHOT_HASH_MISMATCH", "snapshot identity differs")
        if canonical_sha256(document.to_dict()) != ref.snapshot_sha256:
            _fail("SNAPSHOT_HASH_MISMATCH", "snapshot payload digest differs")
        return document

    def load(self, revision_id: str, *, expected_file_sha256: str | None = None) -> Document:
        self._check_directory()
        target = self.path_for(revision_id)
        if target.resolve() != target:
            _fail("SOURCE_ACCESS_DENIED", "snapshot path contains a symlink")
        try:
            raw = target.read_bytes()
        except FileNotFoundError:
            _fail("SOURCE_REVISION_UNAVAILABLE", "snapshot is missing")
        except OSError as exc:
            _fail("SOURCE_REVISION_UNAVAILABLE", f"cannot read snapshot: {exc}")
        document = Document.from_snapshot(raw)
        if document.project_id != self.project_id or document.revision.revision_id != revision_id:
            _fail("SOURCE_ACCESS_DENIED", "snapshot belongs to another project or revision")
        ref = _ref_for(document, raw)
        if expected_file_sha256 is not None:
            require_hash(expected_file_sha256, "expected_file_sha256")
            if ref.file_sha256 != expected_file_sha256:
                _fail("SNAPSHOT_HASH_MISMATCH", "snapshot digest differs from expected")
        return document
