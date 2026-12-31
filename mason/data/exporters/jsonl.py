"""Exportador JSONL UTF-8 incremental, gzip reproducible y atómico."""
from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
import zlib

from mason.contracts import ContractError, parse_json_object, sha256_bytes
from mason.contracts.validation import (require_hash, require_id, require_language_tag,
                                        require_token)
from mason.data.document import Document
from mason.data.exporters.document import (MARKDOWN_VIEW_FORMAT, MARKDOWN_VIEW_VERSION,
                                           TXT_VIEW_FORMAT, TXT_VIEW_VERSION)
from mason.data.sources import SnapshotRef

TEXT_RECORD_SCHEMA_VERSION = "1.1"
MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION = "1.2"
SUPPORTED_TEXT_RECORD_SCHEMA_VERSIONS = (TEXT_RECORD_SCHEMA_VERSION,
                                          MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION)
TEXT_FORMATS = ("plain", "markdown")
TEXT_VIEW_FORMATS = {
    "plain": TXT_VIEW_FORMAT,
    "markdown": MARKDOWN_VIEW_FORMAT,
}
TEXT_VIEW_VERSIONS = {
    TXT_VIEW_FORMAT: TXT_VIEW_VERSION,
    MARKDOWN_VIEW_FORMAT: MARKDOWN_VIEW_VERSION,
}
ALLOWED_SPLITS = ("train", "validation", "test")
SOURCE_REF_FIELDS = {
    "source_id", "source_revision", "document_id", "revision_id",
    "source_sha256", "derived_sha256", "snapshot_sha256",
}
TEXT_VIEW_FIELDS = {"format", "version", "sha256"}
METADATA_REQUIRED = {"source_format", "status"}
METADATA_ALLOWED = {"source_format", "status", "language"}


def _fail(code: str, message: str) -> None:
    raise ContractError(code, message)


def _validate_source_ref(value: object, record_id: str) -> dict:
    if type(value) is not dict or set(value) != SOURCE_REF_FIELDS:
        _fail("INVALID_RECORD", "source_refs entries have missing or unknown fields")
    for name in ("source_id", "source_revision", "document_id", "revision_id"):
        require_id(value[name], f"source_refs.{name}")
    if value["document_id"] != record_id:
        _fail("INVALID_RECORD", "source_ref document_id differs from record id")
    for name in ("source_sha256", "derived_sha256", "snapshot_sha256"):
        require_hash(value[name], f"source_refs.{name}")
    return {name: value[name] for name in (
        "source_id", "source_revision", "document_id", "revision_id",
        "source_sha256", "derived_sha256", "snapshot_sha256")}


def _validate_text_view(value: object, text_format: str) -> dict:
    if type(value) is not dict or set(value) != TEXT_VIEW_FIELDS:
        _fail("INVALID_RECORD", "text_view has missing or unknown fields")
    view_format = value["format"]
    if view_format not in (TXT_VIEW_FORMAT, MARKDOWN_VIEW_FORMAT):
        _fail("INVALID_RECORD", "unsupported text_view format")
    if view_format != TEXT_VIEW_FORMATS[text_format]:
        _fail("INVALID_RECORD", "text_view format does not match text_format")
    require_token(value["version"], "text_view.version")
    if value["version"] != TEXT_VIEW_VERSIONS[view_format]:
        _fail("INVALID_RECORD", "unsupported text_view version")
    require_hash(value["sha256"], "text_view.sha256")
    return {
        "format": view_format,
        "version": value["version"],
        "sha256": value["sha256"],
    }


def validate_text_record(value: object) -> dict:
    """Valida y devuelve un registro textual con orden de campos estable."""
    if type(value) is not dict:
        _fail("INVALID_RECORD", "record must be a JSON object")
    schema_version = value.get("schema_version")
    if schema_version not in SUPPORTED_TEXT_RECORD_SCHEMA_VERSIONS:
        _fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported text record schema")
    required = {"schema_version", "id", "text", "text_format", "source_refs",
                "split_group_id", "split"}
    if schema_version == MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION:
        required = required | {"text_view"}
    missing = required - value.keys()
    extra = value.keys() - required - {"metadata"}
    if missing or extra:
        _fail("INVALID_RECORD", "record has missing or unknown fields")
    record_id = require_id(value["id"], "id")
    text = value["text"]
    if type(text) is not str or not text.strip():
        _fail("INVALID_RECORD", "text must be nonempty")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        _fail("INVALID_UNICODE", f"text is not valid UTF-8: {exc}")
    text_format = value["text_format"]
    if text_format not in TEXT_FORMATS:
        _fail("INVALID_RECORD", "unsupported text_format")
    if schema_version == TEXT_RECORD_SCHEMA_VERSION and text_format != "plain":
        _fail("INVALID_RECORD", "schema 1.1 only supports plain text_format")
    refs = value["source_refs"]
    if type(refs) is not list or not refs:
        _fail("INVALID_RECORD", "source_refs must be a nonempty list")
    checked_refs = [_validate_source_ref(item, record_id) for item in refs]
    group = value["split_group_id"]
    if group is not None:
        require_id(group, "split_group_id")
    split = value["split"]
    if split is not None and split not in ALLOWED_SPLITS:
        _fail("INVALID_RECORD", "invalid split value")
    ordered = {
        "schema_version": schema_version,
        "id": record_id,
        "text": text,
        "text_format": text_format,
    }
    if schema_version == MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION:
        ordered["text_view"] = _validate_text_view(value["text_view"], text_format)
    ordered.update({
        "source_refs": checked_refs,
        "split_group_id": group,
        "split": split,
    })
    if "metadata" in value:
        metadata = value["metadata"]
        if type(metadata) is not dict:
            _fail("INVALID_RECORD", "metadata must be an object")
        if not METADATA_REQUIRED <= metadata.keys() or metadata.keys() - METADATA_ALLOWED:
            _fail("INVALID_RECORD", "metadata has missing or unknown fields")
        if metadata["status"] != "accepted":
            _fail("INVALID_RECORD", "metadata status must be accepted")
        require_token(metadata["source_format"], "metadata.source_format")
        clean = {"source_format": metadata["source_format"], "status": "accepted"}
        if "language" in metadata:
            require_language_tag(metadata["language"], "metadata.language")
            clean["language"] = metadata["language"]
        ordered["metadata"] = clean
    return ordered


def document_plain_text(document: Document) -> str:
    """Devuelve el único texto plano del documento TXT sin reconstruirlo."""
    if not isinstance(document, Document):
        _fail("INVALID_DOCUMENT", "expected Document")
    leaves = [leaf for leaf in document.leaves() if leaf.text is not None]
    if len(leaves) != 1:
        _fail("TEXT_VIEW_UNAVAILABLE", "plain text view requires exactly one text leaf")
    text = leaves[0].text
    if type(text) is not str or not text.strip():
        _fail("EMPTY_TEXT", "document text is empty or whitespace")
    return text


def source_ref_from_snapshot(ref: SnapshotRef) -> dict[str, str]:
    if not isinstance(ref, SnapshotRef):
        _fail("INVALID_REFERENCE", "expected SnapshotRef")
    return {
        "source_id": ref.source_id,
        "source_revision": ref.source_revision,
        "document_id": ref.document_id,
        "revision_id": ref.revision_id,
        "source_sha256": ref.source_sha256,
        "derived_sha256": ref.derived_sha256,
        "snapshot_sha256": ref.snapshot_sha256,
    }


def build_text_record(*, document_id: str, text: str, source_refs: list[dict],
                      split: str | None = None, split_group_id: str | None = None,
                      metadata: dict | None = None, text_format: str = "plain",
                      schema_version: str = TEXT_RECORD_SCHEMA_VERSION,
                      text_view: dict | None = None) -> dict:
    record = {
        "schema_version": schema_version,
        "id": document_id,
        "text": text,
        "text_format": text_format,
    }
    if schema_version == MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION:
        record["text_view"] = text_view
    record["source_refs"] = source_refs
    record["split_group_id"] = split_group_id
    record["split"] = split
    if metadata is not None:
        record["metadata"] = metadata
    return validate_text_record(record)


def encode_text_record(record: object) -> bytes:
    return _encode_validated(validate_text_record(record))


def _encode_validated(clean: dict) -> bytes:
    try:
        text = json.dumps(clean, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        return (text + "\n").encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        _fail("INVALID_RECORD", f"cannot serialize record: {exc}")


@dataclass(frozen=True, slots=True)
class ShardArtifact:
    path: str
    format: str
    compression: str
    schema_version: str
    text_format: str
    record_count: int
    text_bytes: int
    size_bytes: int
    file_sha256: str

    def __post_init__(self) -> None:
        if (type(self.path) is not str or not self.path
                or "/" in self.path or "\\" in self.path or "\x00" in self.path
                or self.path in {".", ".."}
                or any(ord(ch) < 32 for ch in self.path)):
            _fail("INVALID_SHARD", "shard path must be a plain filename")
        if self.format != "jsonl" or self.compression not in {"gzip", "none"}:
            _fail("INVALID_SHARD", "unsupported shard format")
        suffix = ".jsonl.gz" if self.compression == "gzip" else ".jsonl"
        if not self.path.endswith(suffix):
            _fail("INVALID_SHARD", "shard filename does not match compression")
        if self.schema_version not in SUPPORTED_TEXT_RECORD_SCHEMA_VERSIONS or self.text_format not in TEXT_FORMATS:
            _fail("INVALID_SHARD", "unsupported shard schema or text format")
        if self.schema_version == TEXT_RECORD_SCHEMA_VERSION and self.text_format != "plain":
            _fail("INVALID_SHARD", "schema 1.1 shard only supports plain text_format")
        for name in ("record_count", "text_bytes", "size_bytes"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 0:
                _fail("INVALID_SHARD", f"{name} must be a non-negative integer")
        if self.size_bytes < 1:
            _fail("INVALID_SHARD", "shard must not be empty bytes")
        require_hash(self.file_sha256, "file_sha256")

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "format": self.format,
            "compression": self.compression,
            "schema_version": self.schema_version,
            "text_format": self.text_format,
            "record_count": self.record_count,
            "text_bytes": self.text_bytes,
            "size_bytes": self.size_bytes,
            "file_sha256": self.file_sha256,
        }

    @classmethod
    def from_dict(cls, value: object) -> "ShardArtifact":
        keys = {"path", "format", "compression", "schema_version", "text_format",
                "record_count", "text_bytes", "size_bytes", "file_sha256"}
        if type(value) is not dict or set(value) != keys:
            _fail("INVALID_SHARD", "shard reference has missing or unknown fields")
        for name in ("path", "format", "compression", "schema_version",
                     "text_format", "file_sha256"):
            if type(value[name]) is not str:
                _fail("INVALID_SHARD", f"{name} must be a string")
        for name in ("record_count", "text_bytes", "size_bytes"):
            if type(value[name]) is not int:
                _fail("INVALID_SHARD", f"{name} must be an integer")
        return cls(**value)


class JsonlExporter:
    """Escribe un shard JSONL/gzip en temporal y lo publica con `os.replace`."""

    def __init__(self, output_dir: str | Path, *, compression: str = "gzip",
                 max_record_bytes: int = 32 * 1024 * 1024,
                 name: str = "corpus-00000",
                 text_format: str = "plain",
                 schema_version: str = TEXT_RECORD_SCHEMA_VERSION):
        if compression not in {"gzip", "none"}:
            raise ValueError("compression must be gzip or none")
        if type(max_record_bytes) is not int or max_record_bytes < 1:
            raise ValueError("max_record_bytes must be positive")
        if schema_version not in SUPPORTED_TEXT_RECORD_SCHEMA_VERSIONS:
            raise ValueError("unsupported text record schema")
        if text_format not in TEXT_FORMATS:
            raise ValueError("unsupported text_format")
        if schema_version == TEXT_RECORD_SCHEMA_VERSION and text_format != "plain":
            raise ValueError("schema 1.1 only supports plain text_format")
        if (not name or "/" in name or "\\" in name or "\x00" in name
                or name in {".", ".."} or any(ord(ch) < 32 for ch in name)):
            raise ValueError("invalid shard name")
        self.output_dir = Path(output_dir)
        self.compression = compression
        self.max_record_bytes = max_record_bytes
        self.name = name
        self.text_format = text_format
        self.schema_version = schema_version
        self.filename = name + (".jsonl.gz" if compression == "gzip" else ".jsonl")
        self.record_count = 0
        self.text_bytes = 0
        self._temp_path: Path | None = None
        self._raw = None
        self._stream = None
        self._finished = False

    def __enter__(self) -> "JsonlExporter":
        self._open()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None or not self._finished:
            self.abort()
        return False

    def _open(self) -> None:
        if self._raw is not None or self._finished:
            raise RuntimeError("exporter is not reusable")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.filename}.", suffix=".tmp", dir=self.output_dir
        )
        self._temp_path = Path(temp_name)
        self._raw = os.fdopen(fd, "wb")
        if self.compression == "gzip":
            self._stream = gzip.GzipFile(
                filename="", mode="wb", fileobj=self._raw, mtime=0, compresslevel=9
            )
        else:
            self._stream = self._raw

    def write_record(self, record: object) -> None:
        if self._raw is None or self._stream is None or self._finished:
            raise RuntimeError("exporter is not open")
        clean = validate_text_record(record)
        self._write_validated(clean, _encode_validated(clean))

    def _write_validated(self, clean: dict, line: bytes) -> None:
        if clean["schema_version"] != self.schema_version or clean["text_format"] != self.text_format:
            _fail("INVALID_RECORD", "record schema or text_format differs from shard")
        if len(line) > self.max_record_bytes:
            _fail("RECORD_TOO_LARGE", "record exceeds configured byte limit")
        self._stream.write(line)
        self.record_count += 1
        self.text_bytes += len(clean["text"].encode("utf-8"))

    def finalize(self, *, publish_empty: bool = True) -> ShardArtifact | None:
        if self._finished:
            raise RuntimeError("exporter already finalized")
        if self._raw is None or self._stream is None or self._temp_path is None:
            raise RuntimeError("exporter is not open")
        if self.record_count == 0 and not publish_empty:
            self.abort()
            return None
        temp_path = self._temp_path
        try:
            if self.compression == "gzip":
                self._stream.close()
            else:
                self._stream.flush()
            if not self._raw.closed:
                self._raw.flush()
                os.fsync(self._raw.fileno())
                self._raw.close()
            digest = hashlib.sha256()
            size = 0
            with temp_path.open("rb") as check:
                while chunk := check.read(64 * 1024):
                    digest.update(chunk)
                    size += len(chunk)
            target = self.output_dir / self.filename
            os.replace(temp_path, target)
            self._sync_directory()
            self._finished = True
            self._temp_path = None
            return ShardArtifact(
                path=self.filename,
                format="jsonl",
                compression=self.compression,
                schema_version=self.schema_version,
                text_format=self.text_format,
                record_count=self.record_count,
                text_bytes=self.text_bytes,
                size_bytes=size,
                file_sha256=digest.hexdigest(),
            )
        except BaseException:
            self.abort()
            raise

    def abort(self) -> None:
        for stream in (self._stream, self._raw):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        if self._temp_path is not None:
            try:
                self._temp_path.unlink()
            except FileNotFoundError:
                pass
        self._temp_path = None
        self._stream = None
        self._raw = None
        self._finished = True

    def _sync_directory(self) -> None:
        try:
            fd = os.open(self.output_dir, os.O_RDONLY | os.O_DIRECTORY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)


def iter_jsonl_records(path: str | Path, *, compression: str | None = None):
    """Lee y valida registros línea a línea; una alteración falla."""
    shard_path = Path(path)
    if compression is None:
        compression = "gzip" if shard_path.name.endswith(".gz") else "none"
    if compression not in {"gzip", "none"}:
        _fail("INVALID_SHARD", "unsupported compression")
    raw_file = None
    try:
        if compression == "gzip":
            raw_file = gzip.open(shard_path, "rb")
            source = raw_file
        else:
            raw_file = shard_path.open("rb")
            source = raw_file
        with source:
            for line_number, line in enumerate(source, start=1):
                if not isinstance(line, bytes) or not line.endswith(b"\n"):
                    _fail("INVALID_SHARD", f"line {line_number} is not newline terminated")
                if line.endswith(b"\r\n"):
                    _fail("INVALID_SHARD", f"line {line_number} uses CRLF")
                try:
                    text = line[:-1].decode("utf-8")
                except UnicodeDecodeError as exc:
                    _fail("INVALID_UTF8", f"line {line_number} is not UTF-8: {exc}")
                if not text or text.strip() != text or "\r" in text:
                    _fail("INVALID_SHARD", f"line {line_number} is empty or padded")
                try:
                    record = parse_json_object(text)
                except ContractError as exc:
                    _fail("INVALID_RECORD", f"line {line_number}: {exc.message}")
                cleaned = validate_text_record(record)
                if _encode_validated(cleaned) != line:
                    _fail("INVALID_RECORD", f"line {line_number} is not canonically encoded")
                yield cleaned
    except FileNotFoundError:
        raise
    except (gzip.BadGzipFile, EOFError, OSError, zlib.error) as exc:
        _fail("INVALID_SHARD", f"cannot read shard: {exc}")
    finally:
        if raw_file is not None and not raw_file.closed:
            raw_file.close()
