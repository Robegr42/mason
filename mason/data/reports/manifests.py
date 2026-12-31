"""Manifiestos tipados y verificados de document_ir y training_corpus."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from mason.contracts import ContractError
from mason.contracts.validation import require_hash, require_id, require_token
from mason.data.exporters import (DocumentView, MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION,
                                  ShardArtifact, document_plain_text,
                                  iter_jsonl_records, render_document_markdown,
                                  render_document_txt)
from mason.data.reports.io import (fail, read_json_object, require_artifact_ref,
                                   require_counts, require_mapping,
                                   require_pipeline_identity, require_project_run,
                                   require_rel_path, write_json_atomic)
from mason.data.splits import SCHEMA as GROUP_SCHEMA, replay
from mason.data.selection import Partitions, content_key
from mason.data.sources import SnapshotRef, SnapshotStore

MANIFEST_SCHEMA_VERSION = "1.0"
MULTIFORMAT_MANIFEST_SCHEMA_VERSION = "1.1"
SNAPSHOT_STORE_LAYOUT = "sources/projects/<project_id>/revisions"
LEGACY_SNAPSHOT_STORE_LAYOUT = "sources/revisions"
PIPELINE_NAME = "txt-to-corpus"
PIPELINE_VERSION = "1.0"
DOCUMENT_PIPELINE_NAME = "document-corpus"
DOCUMENT_PIPELINE_VERSION = "1.1"
EXTRACTOR_NAME = "plaintext"
EXTRACTOR_VERSION = "1.0"
DOCUMENT_EXTRACTORS = {
    ("plaintext", "1.0"),
    ("markdown", "1.0"),
    ("html", "1.0"),
    ("xhtml", "1.0"),
    ("epub", "1.0"),
    ("docx", "1.0"),
    ("odt", "1.0"),
    ("pdf", "1.0"),
    ("fb2", "1.0"),
    ("xml", "1.0"),
    ("json", "1.0"),
    ("jsonl", "1.0"),
    ("csv", "1.0"),
    ("tsv", "1.0"),
    ("mixed", "1.0"),
}


def _pipeline() -> dict[str, str]:
    return {"name": PIPELINE_NAME, "version": PIPELINE_VERSION}


def _extractor() -> dict[str, str]:
    return {"name": EXTRACTOR_NAME, "version": EXTRACTOR_VERSION}


def _validate_identities(schema_version: str, pipeline: dict[str, str],
                         extractor: dict[str, str]) -> None:
    if schema_version == MANIFEST_SCHEMA_VERSION:
        if pipeline != _pipeline():
            fail("INVALID_MANIFEST", "unexpected pipeline identity")
        if extractor != _extractor():
            fail("INVALID_MANIFEST", "unexpected extractor identity")
    elif schema_version in (MULTIFORMAT_MANIFEST_SCHEMA_VERSION, GROUP_SCHEMA):
        if pipeline != {"name": DOCUMENT_PIPELINE_NAME,
                        "version": DOCUMENT_PIPELINE_VERSION}:
            fail("INVALID_MANIFEST", "unexpected pipeline identity")
        if (extractor.get("name"), extractor.get("version")) not in DOCUMENT_EXTRACTORS:
            fail("INVALID_MANIFEST", "unexpected extractor identity")
    else:
        fail("ARTIFACT_TYPE_MISMATCH", "unsupported manifest schema")


@dataclass(frozen=True, slots=True)
class DocumentIRManifestEntry:
    path: str
    snapshot: SnapshotRef

    def __post_init__(self) -> None:
        require_rel_path(self.path, "path")
        if not isinstance(self.snapshot, SnapshotRef):
            fail("INVALID_MANIFEST", "expected SnapshotRef")

    def to_dict(self) -> dict:
        return {"path": self.path, "snapshot": self.snapshot.to_dict()}

    @classmethod
    def from_dict(cls, value: object) -> "DocumentIRManifestEntry":
        data = require_mapping(value, "documents[]", {"path", "snapshot"})
        path = require_rel_path(data["path"], "documents[].path")
        return cls(path=path, snapshot=SnapshotRef.from_dict(data["snapshot"]))


@dataclass(frozen=True, slots=True)
class DocumentIRManifest:
    project_id: str
    run_id: str
    config_schema_version: str
    config_sha256: str
    complete: bool
    documents: tuple[DocumentIRManifestEntry, ...]
    schema_version: str = MANIFEST_SCHEMA_VERSION
    pipeline_name: str = PIPELINE_NAME
    pipeline_version: str = PIPELINE_VERSION
    extractor_name: str = EXTRACTOR_NAME
    extractor_version: str = EXTRACTOR_VERSION
    partition_sha256: str | None = None

    def __post_init__(self) -> None:
        if self.schema_version == GROUP_SCHEMA:
            require_hash(self.partition_sha256, "partition_sha256")
        elif self.partition_sha256 is not None:
            fail("INVALID_MANIFEST", "Unexpected partition digest")
        require_id(self.project_id, "project_id")
        require_id(self.run_id, "run_id")
        require_token(self.config_schema_version, "config_schema_version")
        require_hash(self.config_sha256, "config_sha256")
        if self.schema_version not in (MANIFEST_SCHEMA_VERSION,
                                       MULTIFORMAT_MANIFEST_SCHEMA_VERSION, GROUP_SCHEMA):
            fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported document_ir manifest schema")
        _validate_identities(
            self.schema_version,
            {"name": self.pipeline_name, "version": self.pipeline_version},
            {"name": self.extractor_name, "version": self.extractor_version},
        )
        if type(self.complete) is not bool:
            fail("INVALID_MANIFEST", "complete must be bool")
        if type(self.documents) is not tuple or any(
                not isinstance(item, DocumentIRManifestEntry) for item in self.documents):
            fail("INVALID_MANIFEST", "documents must be a tuple of entries")
        paths = [item.path for item in self.documents]
        revisions = [item.snapshot.revision_id for item in self.documents]
        if len(paths) != len(set(paths)) or len(revisions) != len(set(revisions)):
            fail("INVALID_MANIFEST", "documents paths and revisions must be unique")
        if any(item.snapshot.project_id != self.project_id for item in self.documents):
            fail("INVALID_MANIFEST", "snapshot project differs from manifest")
        if self.complete and any(item.snapshot.partial for item in self.documents):
            fail("INVALID_MANIFEST", "complete document_ir manifest cannot include partial snapshots")

    def to_dict(self) -> dict:
        complete_docs = sum(not item.snapshot.partial for item in self.documents)
        return {
            "artifact_type": "document_ir",
            **({"partition_sha256": self.partition_sha256} if self.partition_sha256 else {}),
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "run_id": self.run_id,
            "config_schema_version": self.config_schema_version,
            "config_sha256": self.config_sha256,
            "pipeline": {"name": self.pipeline_name, "version": self.pipeline_version},
            "extractor": {"name": self.extractor_name, "version": self.extractor_version},
            "complete": self.complete,
            "snapshot_store": SNAPSHOT_STORE_LAYOUT,
            "documents": [item.to_dict() for item in self.documents],
            "counts": {
                "snapshots": len(self.documents),
                "complete": complete_docs,
                "partial": len(self.documents) - complete_docs,
            },
        }

    @classmethod
    def from_dict(cls, value: object) -> "DocumentIRManifest":
        grouped = isinstance(value, dict) and value.get("schema_version") == GROUP_SCHEMA
        data = require_mapping(value, "document_ir manifest", {
            *(("partition_sha256",) if grouped else ()),
            "artifact_type", "schema_version", "project_id", "run_id",
            "config_schema_version", "config_sha256", "pipeline", "extractor",
            "complete", "snapshot_store", "documents", "counts",
        })
        if data["artifact_type"] != "document_ir" or data["schema_version"] not in (
                MANIFEST_SCHEMA_VERSION, MULTIFORMAT_MANIFEST_SCHEMA_VERSION, GROUP_SCHEMA):
            fail("ARTIFACT_TYPE_MISMATCH", "expected document_ir manifest schema 1.0/1.1/1.2")
        schema_version = data["schema_version"]
        project_id, run_id = require_project_run(data, "document_ir")
        config_schema = require_token(data["config_schema_version"], "config_schema_version")
        config_sha = require_hash(data["config_sha256"], "config_sha256")
        pipeline = require_pipeline_identity(data["pipeline"], "pipeline")
        extractor = require_pipeline_identity(data["extractor"], "extractor")
        _validate_identities(schema_version, pipeline, extractor)
        if type(data["complete"]) is not bool:
            fail("INVALID_MANIFEST", "complete must be bool")
        if data["snapshot_store"] not in (SNAPSHOT_STORE_LAYOUT, LEGACY_SNAPSHOT_STORE_LAYOUT):
            fail("INVALID_MANIFEST", "unexpected snapshot store layout")
        if type(data["documents"]) is not list:
            fail("INVALID_MANIFEST", "documents must be a list")
        entries = tuple(DocumentIRManifestEntry.from_dict(item) for item in data["documents"])
        paths = [item.path for item in entries]
        revisions = [item.snapshot.revision_id for item in entries]
        if len(paths) != len(set(paths)) or len(revisions) != len(set(revisions)):
            fail("INVALID_MANIFEST", "documents paths and revisions must be unique")
        if any(item.snapshot.project_id != project_id for item in entries):
            fail("INVALID_MANIFEST", "snapshot project differs from manifest")
        counts = require_counts(data["counts"], "counts", {"snapshots", "complete", "partial"})
        complete_docs = sum(not item.snapshot.partial for item in entries)
        if counts != {"snapshots": len(entries), "complete": complete_docs,
                      "partial": len(entries) - complete_docs}:
            fail("INVALID_MANIFEST", "document_ir counts do not match documents")
        return cls(project_id, run_id, config_schema, config_sha, data["complete"], entries,
                   schema_version, pipeline["name"], pipeline["version"],
                   extractor["name"], extractor["version"], data.get("partition_sha256"))


@dataclass(frozen=True, slots=True)
class TrainingCorpusManifest:
    project_id: str
    run_id: str
    config_schema_version: str
    config_sha256: str
    complete: bool
    document_ir_manifest_path: str
    document_ir_manifest_sha256: str
    shards: tuple[ShardArtifact, ...]
    splits: dict[str, int]
    schema_version: str = MANIFEST_SCHEMA_VERSION
    pipeline_name: str = PIPELINE_NAME
    pipeline_version: str = PIPELINE_VERSION
    extractor_name: str = EXTRACTOR_NAME
    extractor_version: str = EXTRACTOR_VERSION

    partition: dict | None = None

    def __post_init__(self) -> None:
        if (self.schema_version == GROUP_SCHEMA) != (self.partition is not None):
            fail("INVALID_MANIFEST", "Partition evidence requires schema 1.2")
        require_id(self.project_id, "project_id")
        require_id(self.run_id, "run_id")
        require_token(self.config_schema_version, "config_schema_version")
        require_hash(self.config_sha256, "config_sha256")
        if self.schema_version not in (MANIFEST_SCHEMA_VERSION,
                                       MULTIFORMAT_MANIFEST_SCHEMA_VERSION, GROUP_SCHEMA):
            fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported training manifest schema")
        _validate_identities(
            self.schema_version,
            {"name": self.pipeline_name, "version": self.pipeline_version},
            {"name": self.extractor_name, "version": self.extractor_version},
        )
        if type(self.complete) is not bool:
            fail("INVALID_MANIFEST", "complete must be bool")
        require_rel_path(self.document_ir_manifest_path, "document_ir_manifest_path",
                         allow_parent=True)
        require_hash(self.document_ir_manifest_sha256, "document_ir_manifest_sha256")
        if type(self.shards) is not tuple or any(
                not isinstance(item, ShardArtifact) for item in self.shards):
            fail("INVALID_MANIFEST", "shards must be a tuple of ShardArtifact")
        if len({item.path for item in self.shards}) != len(self.shards):
            fail("INVALID_MANIFEST", "duplicate shard paths")
        # Mason segments carry zero-based sequence numbers. Custom filenames
        # in historical third-party manifests retain their declared order.
        if len(self.shards) > 1 and all(
                re.fullmatch(r"corpus-[0-9]{5,}\.jsonl(?:\.gz)?", shard.path)
                for shard in self.shards):
            for index, shard in enumerate(self.shards):
                if not shard.path.startswith(f"corpus-{index:05d}.") or not shard.record_count:
                    fail("INVALID_MANIFEST", "missing, empty or unordered corpus segment")
        splits = require_counts(self.splits, "splits",
                                {"train", "validation", "test", "unassigned"})
        if sum(splits.values()) != sum(item.record_count for item in self.shards):
            fail("INVALID_MANIFEST", "split counts do not match records")
        object.__setattr__(self, "splits", splits)

    def to_dict(self) -> dict:
        records = sum(shard.record_count for shard in self.shards)
        text_bytes = sum(shard.text_bytes for shard in self.shards)
        size_bytes = sum(shard.size_bytes for shard in self.shards)
        return {
            "artifact_type": "training_corpus",
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "run_id": self.run_id,
            "config_schema_version": self.config_schema_version,
            "config_sha256": self.config_sha256,
            "pipeline": {"name": self.pipeline_name, "version": self.pipeline_version},
            "extractor": {"name": self.extractor_name, "version": self.extractor_version},
            "purpose": "training",
            "authorization": {
                "required_permission": "training",
                "required_status": "allowed",
                "source_status": "accepted",
            },
            "split_policy": self.partition if self.partition is not None else {
                "assignment": "explicit",
                "unassigned": "null",
                "null_is_train": False,
                "automatic_splitting": False,
            },
            "complete": self.complete,
            "document_ir_manifest": {
                "path": self.document_ir_manifest_path,
                "file_sha256": self.document_ir_manifest_sha256,
            },
            "shards": [shard.to_dict() for shard in self.shards],
            "counts": {
                "records": records,
                "text_bytes": text_bytes,
                "shards": len(self.shards),
                "size_bytes": size_bytes,
            },
            "splits": {
                "train": self.splits["train"],
                "validation": self.splits["validation"],
                "test": self.splits["test"],
                "unassigned": self.splits["unassigned"],
            },
        }

    @classmethod
    def from_dict(cls, value: object) -> "TrainingCorpusManifest":
        return _parse_training(value)


def _parse_training(data: object) -> TrainingCorpusManifest:
    data = require_mapping(data, "training_corpus manifest", {
        "artifact_type", "schema_version", "project_id", "run_id",
        "config_schema_version", "config_sha256", "pipeline", "extractor",
        "purpose", "authorization", "split_policy", "complete",
        "document_ir_manifest", "shards", "counts", "splits",
    })
    if data["artifact_type"] != "training_corpus" or data["schema_version"] not in (
            MANIFEST_SCHEMA_VERSION, MULTIFORMAT_MANIFEST_SCHEMA_VERSION, GROUP_SCHEMA):
        fail("ARTIFACT_TYPE_MISMATCH", "expected training_corpus manifest schema 1.0/1.1/1.2")
    schema_version = data["schema_version"]
    project_id, run_id = require_project_run(data, "training_corpus")
    config_schema = require_token(data["config_schema_version"], "config_schema_version")
    config_sha = require_hash(data["config_sha256"], "config_sha256")
    pipeline = require_pipeline_identity(data["pipeline"], "pipeline")
    extractor = require_pipeline_identity(data["extractor"], "extractor")
    _validate_identities(schema_version, pipeline, extractor)
    if data["purpose"] != "training":
        fail("ARTIFACT_TYPE_MISMATCH", "training manifest purpose differs")
    authorization = require_mapping(data["authorization"], "authorization",
                                    {"required_permission", "required_status", "source_status"})
    if authorization != {"required_permission": "training", "required_status": "allowed",
                         "source_status": "accepted"}:
        fail("INVALID_MANIFEST", "unexpected authorization policy")
    partition = None
    if schema_version == GROUP_SCHEMA:
        partition = require_mapping(data["split_policy"], "split_policy",
                                    {"assignment", "null_is_train", "evidence", "sha256"})
        from mason.contracts import canonical_sha256
        if (partition["assignment"] not in ("groups-1", "groups-2")
                or partition["null_is_train"] is not False
                or partition["sha256"] != canonical_sha256(partition["evidence"])):
            fail("INVALID_MANIFEST", "Partition evidence mismatch")
    else:
        split_policy = require_mapping(data["split_policy"], "split_policy",
                                       {"assignment", "unassigned", "null_is_train", "automatic_splitting"})
        if split_policy != {"assignment": "explicit", "unassigned": "null",
                            "null_is_train": False, "automatic_splitting": False}:
            fail("INVALID_MANIFEST", "unexpected split policy")
    if type(data["complete"]) is not bool:
        fail("INVALID_MANIFEST", "complete must be bool")
    di = require_artifact_ref(data["document_ir_manifest"], "document_ir_manifest", allow_parent=True)
    if type(data["shards"]) is not list:
        fail("INVALID_MANIFEST", "shards must be a list")
    shards = tuple(ShardArtifact.from_dict(item) for item in data["shards"])
    if len({shard.path for shard in shards}) != len(shards):
        fail("INVALID_MANIFEST", "duplicate shard paths")
    counts = require_counts(data["counts"], "counts", {"records", "text_bytes", "shards", "size_bytes"})
    expected_counts = {
        "records": sum(s.record_count for s in shards),
        "text_bytes": sum(s.text_bytes for s in shards),
        "shards": len(shards),
        "size_bytes": sum(s.size_bytes for s in shards),
    }
    if counts != expected_counts:
        fail("INVALID_MANIFEST", "training counts do not match shards")
    splits = require_counts(data["splits"], "splits", {"train", "validation", "test", "unassigned"})
    if sum(splits.values()) != counts["records"]:
        fail("INVALID_MANIFEST", "split counts do not match records")
    return TrainingCorpusManifest(project_id, run_id, config_schema, config_sha,
                                  data["complete"], di["path"], di["file_sha256"],
                                  shards, splits, schema_version,
                                  pipeline["name"], pipeline["version"],
                                  extractor["name"], extractor["version"], partition)


def load_document_ir_manifest(path: str | Path) -> DocumentIRManifest:
    return DocumentIRManifest.from_dict(read_json_object(path))


def write_document_ir_manifest(path: str | Path, manifest: DocumentIRManifest) -> str:
    return write_json_atomic(path, manifest.to_dict())


def _write(path: str | Path, value: dict) -> str:
    return write_json_atomic(path, value)


def load_training_corpus_manifest(path: str | Path) -> TrainingCorpusManifest:
    return TrainingCorpusManifest.from_dict(read_json_object(path))


def write_training_corpus_manifest(path: str | Path, manifest: TrainingCorpusManifest) -> str:
    return _write(path, manifest.to_dict())


def verify_document_ir_manifest(path: str | Path, storage_root: str | Path) -> DocumentIRManifest:
    return _verify_document_ir(path, storage_root)


def _verify_document_ir(path, storage_root, *, inspect=None):
    manifest = load_document_ir_manifest(path)
    store = SnapshotStore(storage_root, project_id=manifest.project_id)
    for entry in manifest.documents:
        document = store.read(entry.snapshot)
        if cannot_verify(entry.snapshot, document):
            fail("SNAPSHOT_HASH_MISMATCH", "snapshot does not match manifest reference")
        from mason.data.extractors.pdf_repair import validate_document_repair
        validate_document_repair(document)
        if inspect is not None:
            inspect(entry.path, document)
    partial = sum(1 for entry in manifest.documents if entry.snapshot.partial)
    if manifest.complete and partial:
        fail("INVALID_MANIFEST", "complete document_ir manifest cannot include partial snapshots")
    return manifest


def cannot_verify(ref: SnapshotRef, document) -> bool:
    revision = document.revision
    return (
        document.project_id != ref.project_id
        or revision.document_id != ref.document_id
        or revision.revision_id != ref.revision_id
        or revision.source_id != ref.source_id
        or revision.source_revision != ref.source_revision
        or revision.source_sha256 != ref.source_sha256
        or revision.derived_sha256 != ref.derived_sha256
        or revision.extractor_name != ref.extractor_name
        or revision.extractor_version != ref.extractor_version
        or revision.ir_schema_version != ref.ir_schema_version
        or document.partial != ref.partial
    )


def _file_hash_size(path: Path) -> tuple[str, int]:
    import hashlib
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as stream:
            while chunk := stream.read(64 * 1024):
                digest.update(chunk)
                size += len(chunk)
    except OSError as exc:
        fail("INVALID_SHARD", f"cannot read shard: {exc}")
    return digest.hexdigest(), size


def _resolution_map(manifest: DocumentIRManifest) -> dict[str, SnapshotRef]:
    return {entry.snapshot.revision_id: entry.snapshot for entry in manifest.documents}


def _check_record_refs(record: dict, refs: dict[str, SnapshotRef], documents: dict[str, object]) -> None:
    record_refs = record["source_refs"]
    if len(record_refs) != 1:
        fail("INVALID_RECORD", "text records must reference one exact snapshot")
    for ref in record_refs:
        target = refs.get(ref["revision_id"])
        if target is None:
            fail("SOURCE_REVISION_UNAVAILABLE", "record references an unknown revision")
        expected = {
            "source_id": target.source_id,
            "source_revision": target.source_revision,
            "document_id": target.document_id,
            "revision_id": target.revision_id,
            "source_sha256": target.source_sha256,
            "derived_sha256": target.derived_sha256,
            "snapshot_sha256": target.snapshot_sha256,
        }
        if ref != expected:
            fail("SOURCE_SPAN_MISMATCH", "record source_ref differs from snapshot reference")
        if record["id"] != ref["document_id"]:
            fail("SOURCE_SPAN_MISMATCH", "record id differs from source_ref document_id")
        if target.partial:
            fail("INVALID_RECORD", "partial document cannot belong to training corpus")
        document = documents[target.revision_id]
        if record["schema_version"] == "1.1":
            try:
                expected_text = document_plain_text(document)
            except ContractError as exc:
                fail("INVALID_RECORD", f"snapshot text is unavailable: {exc.message}")
            if record["text_format"] != "plain":
                fail("INVALID_RECORD", "schema 1.1 record must use plain text_format")
        elif record["schema_version"] == MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION:
            try:
                if record["text_format"] == "markdown":
                    view = render_document_markdown(document)
                else:
                    view = render_document_txt(document)
            except ContractError as exc:
                fail("INVALID_RECORD", f"snapshot text is unavailable: {exc.message}")
            expected_view = view.record_ref()
            if record.get("text_view") != expected_view:
                fail("SOURCE_SPAN_MISMATCH", "record text_view differs from snapshot view")
            expected_text = view.text
        else:
            fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported record schema")
        if record["text"] != expected_text:
            fail("SOURCE_SPAN_MISMATCH", "record text differs from snapshot document")


def _contained(start: Path, root: Path, relative: str, field: str) -> Path:
    resolved_root = root.resolve()
    resolved = (start.resolve() / relative).resolve()
    if not resolved.is_relative_to(resolved_root):
        fail("INVALID_MANIFEST", f"{field} escapes its artifact directory")
    return resolved


def verify_training_corpus_manifest(path: str | Path, storage_root: str | Path) -> TrainingCorpusManifest:
    return _verify_training(path, storage_root)


def _verify_training(path, storage_root, *, verified_document=None, accepted=None):
    """Reuse only the linked manifest checked within this verify_run call."""
    manifest_path = Path(path).resolve()
    manifest = load_training_corpus_manifest(manifest_path)
    manifest_dir = manifest_path.parent
    artifact_root = manifest_dir.parent
    doc_path = _contained(manifest_dir, artifact_root, manifest.document_ir_manifest_path, "document_ir_manifest.path")
    if not doc_path.is_file():
        fail("INVALID_MANIFEST", "linked document_ir manifest is missing")
    actual_doc_sha, _ = _file_hash_size(doc_path)
    if actual_doc_sha != manifest.document_ir_manifest_sha256:
        fail("INVALID_MANIFEST", "linked document_ir manifest digest differs")
    if verified_document is None:
        doc_manifest = verify_document_ir_manifest(doc_path, storage_root)
    else:
        checked_path, checked_sha, doc_manifest = verified_document
        if doc_path != checked_path or actual_doc_sha != checked_sha:
            fail("INVALID_MANIFEST", "training manifest links a different document_ir manifest")
    if doc_manifest.project_id != manifest.project_id or doc_manifest.run_id != manifest.run_id:
        fail("ARTIFACT_TYPE_MISMATCH", "linked document_ir belongs to another run")
    if (doc_manifest.schema_version, doc_manifest.pipeline_name,
            doc_manifest.pipeline_version, doc_manifest.extractor_name,
            doc_manifest.extractor_version) != (
            manifest.schema_version, manifest.pipeline_name,
            manifest.pipeline_version, manifest.extractor_name,
            manifest.extractor_version):
        fail("INVALID_MANIFEST", "linked manifests have different identities")
    if doc_manifest.config_sha256 != manifest.config_sha256:
        fail("INVALID_MANIFEST", "linked manifests have different configuration digests")
    if doc_manifest.config_schema_version != manifest.config_schema_version:
        fail("INVALID_MANIFEST", "linked manifests have different configuration schemas")
    if manifest.complete and not doc_manifest.complete:
        fail("INVALID_MANIFEST", "complete training manifest requires a complete document_ir run")
    if manifest.partition and manifest.partition["sha256"] != doc_manifest.partition_sha256:
        fail("INVALID_MANIFEST", "Linked partition evidence differs")
    refs = _resolution_map(doc_manifest)
    store = SnapshotStore(storage_root, project_id=manifest.project_id)
    selected = (replay(manifest.partition, refs, store, storage_root, manifest.project_id)
                if manifest.partition else None)
    counts = {"train": 0, "validation": 0, "test": 0, "unassigned": 0}
    total_records = 0
    total_text_bytes = 0
    seen_ids: set[str] = set()
    seen_revisions: set[str] = set()
    partitions = Partitions()
    for shard in manifest.shards:
        shard_path = _contained(manifest_dir, manifest_dir, shard.path, "shards.path")
        if not shard_path.is_file():
            fail("INVALID_SHARD", "shard file is missing")
        actual_sha, actual_size = _file_hash_size(shard_path)
        if actual_size != shard.size_bytes or actual_sha != shard.file_sha256:
            fail("SHARD_HASH_MISMATCH", "shard digest or size differs")
        shard_records = 0
        shard_text_bytes = 0
        try:
            for record in iter_jsonl_records(shard_path, compression=shard.compression):
                revision = record["source_refs"][0]["revision_id"]
                documents = {revision: store.read(refs[revision])} if revision in refs else {}
                _check_record_refs(record, refs, documents)
                if accepted is not None:
                    entry = accepted.get(revision)
                    if entry is None:
                        fail("INVALID_MANIFEST", "training record does not match accepted entry")
                    if (record["split"], record["split_group_id"]) != (entry["split"], entry["split_group_id"]):
                        fail("INVALID_MANIFEST", "training record split differs from report entry")
                if selected is not None:
                    decision = selected.get(revision)
                    if (not decision or decision["split"] != record["split"]
                            or decision["group"] != record["split_group_id"]):
                        fail("INVALID_MANIFEST", "Record differs from group decision")
                if record["text_format"] != shard.text_format:
                    fail("INVALID_RECORD", "record text_format differs from shard")
                if record["schema_version"] != shard.schema_version:
                    fail("INVALID_RECORD", "record schema differs from shard")
                record_id = record["id"]
                revision_id = record["source_refs"][0]["revision_id"]
                if record_id in seen_ids or revision_id in seen_revisions:
                    fail("INVALID_RECORD", "duplicate record id or revision in corpus")
                partitions.check(record["split"], group=record["split_group_id"],
                                 binary=record["source_refs"][0]["source_sha256"],
                                 content=content_key(documents[revision_id]))
                seen_ids.add(record_id)
                seen_revisions.add(revision_id)
                shard_records += 1
                shard_text_bytes += len(record["text"].encode("utf-8"))
                split_key = "unassigned" if record["split"] is None else record["split"]
                counts[split_key] += 1
        except FileNotFoundError:
            fail("INVALID_SHARD", "shard file is missing")
        if shard_records != shard.record_count or shard_text_bytes != shard.text_bytes:
            fail("INVALID_SHARD", "shard counters differ from contents")
        total_records += shard_records
        total_text_bytes += shard_text_bytes
    if total_records != manifest.to_dict()["counts"]["records"]:
        fail("INVALID_MANIFEST", "manifest record counter differs from shards")
    if total_text_bytes != manifest.to_dict()["counts"]["text_bytes"]:
        fail("INVALID_MANIFEST", "manifest text byte counter differs from shards")
    if accepted is not None and seen_revisions != accepted.keys():
        fail("INVALID_MANIFEST", "training shards and accepted entries differ")
    if selected is not None and seen_revisions != set(selected):
        fail("INVALID_MANIFEST", "Partition selection differs from published revisions")
    if counts != manifest.splits:
        fail("INVALID_MANIFEST", "manifest split counts differ from records")
    return manifest
