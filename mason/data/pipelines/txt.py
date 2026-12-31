"""Recorrido local TXT/Markdown -> DocumentIR -> corpus JSONL, sin OCR ni red."""
from __future__ import annotations

from dataclasses import dataclass, replace
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
from typing import Mapping

from mason.contracts import (ContractError, PermissionPurpose, PermissionStatus,
                             SourceRecord, SourceStatus, sha256_bytes)
from mason.contracts.validation import require_id
from mason.data.config import PipelineConfig, load_config_yaml
from mason.data.document import Diagnostic, ExtractionState, Severity, Source
from mason.data.exporters import (ALLOWED_SPLITS, JsonlExporter,
                                  MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION,
                                  ShardArtifact, TEXT_RECORD_SCHEMA_VERSION,
                                  build_text_record, document_plain_text,
                                  render_document_markdown,
                                  render_document_txt,
                                  source_ref_from_snapshot)
from mason.data.extractors import (DocxExtractor, EpubExtractor, Fb2Extractor,
                                   HtmlExtractor, MarkdownExtractor,
                                   OdtExtractor, PdfExtractor,
                                   PlaintextExtractor, RecordsExtractor,
                                   XhtmlExtractor, XmlExtractor)
from mason.data.extractors.archive import ArchiveLimits
from mason.data.extractors.pdf_repair import (DerivedSource, repair_diagnostic_details,
                                              repair_limits_for, repair_pdf)
from mason.data.ingestion import InventoryEntry, InventoryRequest, dispatch, inventory
from mason.data.normalization import normalize_document
from mason.data.quality import evaluate_quality
from mason.data import similarity, splits as grouping
from . import checkpoints, execution, filters, progress
from mason.data.registry import ExtractorRegistry
from mason.data.reports import (DIAGNOSTICS_REPORT_REL, DOCUMENTS_REPORT_REL,
                                DOCUMENT_IR_MANIFEST_REL, RUN_REPORT_REL,
                                TRAINING_CORPUS_MANIFEST_REL,
                                DocumentIRManifest, DocumentIRManifestEntry,
                                RunReport, TrainingCorpusManifest,
                                serialize_diagnostic_rows, serialize_entries,
                                verify_run, write_document_ir_manifest,
                                write_run_report, write_training_corpus_manifest)
from mason.data.reports import view_manifests
from mason.data.reports.io import write_bytes_atomic, write_json_atomic
from mason.data.reports.manifests import (DOCUMENT_PIPELINE_NAME,
                                          DOCUMENT_PIPELINE_VERSION,
                                          EXTRACTOR_NAME, EXTRACTOR_VERSION,
                                          MANIFEST_SCHEMA_VERSION,
                                          MULTIFORMAT_MANIFEST_SCHEMA_VERSION,
                                          PIPELINE_NAME, PIPELINE_VERSION)
from mason.data.reports.run_report import (MULTIFORMAT_REPORT_SCHEMA_VERSION,
                                           REPORT_SCHEMA_VERSION,
                                           diagnostic_rows)
from mason.data.selection import Partitions, canonical_text, content_key
from mason.data.sources import SnapshotRef, SnapshotStore

_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SHARD_NAME = "corpus-00000"


def _fail(code: str, message: str) -> None:
    raise ContractError(code, message)


def _diag(code: str, message: str, severity: Severity = Severity.ERROR,
          stage: str = "pipeline", details: dict | None = None) -> Diagnostic:
    return Diagnostic(code, message, severity, stage, details=details or {})


@dataclass(frozen=True, slots=True)
class SplitAssignment:
    split: str | None = None
    split_group_id: str | None = None
    parents: tuple[str, ...] = ()
    reserved: bool = False

    def __post_init__(self) -> None:
        if type(self.reserved) is not bool or (self.reserved and self.split is not None):
            _fail("INVALID_SPLIT", "Reserved entries must have null split")
        if type(self.parents) is not tuple:
            _fail("INVALID_SPLIT", "Expected a tuple of parent document IDs")
        for parent in self.parents:
            require_id(parent, "parent")
        if self.split is not None and self.split not in ALLOWED_SPLITS:
            _fail("INVALID_SPLIT", "split must be train, validation, test or null")
        if self.split_group_id is not None:
            require_id(self.split_group_id, "split_group_id")


@dataclass(frozen=True, slots=True)
class PipelineResult:
    run_id: str
    run_dir: Path
    report: RunReport
    document_ir_manifest: DocumentIRManifest
    training_corpus_manifest: TrainingCorpusManifest | None
    identity_hits: int = 0
    similarity_hits: int = 0


class _ReadError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _read_source_bytes(root: Path, relative_path: str, max_bytes: int) -> bytes:
    """Lee un archivo relativo con O_NOFOLLOW y devuelve bytes verificables."""
    parts = relative_path.split("/")
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise _ReadError("FILE_UNREADABLE", "invalid relative path")
    opened: list[int] = []
    try:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        opened.append(root_fd)
        current = root_fd
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=current)
            opened.append(child)
            current = child
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(parts[-1], flags, dir_fd=current)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                raise _ReadError("FILE_UNREADABLE", "source is not a regular file")
            if before.st_size > max_bytes:
                raise _ReadError("FILE_TOO_LARGE", "source exceeds configured byte limit")
            data = bytearray()
            with os.fdopen(fd, "rb", closefd=False) as stream:
                while True:
                    chunk = stream.read(min(65536, max_bytes + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > max_bytes:
                        raise _ReadError("FILE_TOO_LARGE", "source changed beyond byte limit")
            after = os.fstat(fd)
            if ((before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                    != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                    or len(data) != after.st_size):
                raise _ReadError("FILE_CHANGED", "source changed while reading")
        finally:
            os.close(fd)
        return bytes(data)
    except _ReadError:
        raise
    except FileNotFoundError as exc:
        raise _ReadError("FILE_DISAPPEARED", "source disappeared before reading") from exc
    except OSError as exc:
        raise _ReadError("FILE_UNREADABLE", f"cannot safely read source: {exc}") from exc
    finally:
        for descriptor in reversed(opened):
            try:
                os.close(descriptor)
            except OSError:
                pass


def _validate_inputs(config: PipelineConfig, run_id: str,
                     sources: Mapping[str, SourceRecord],
                     splits: Mapping[str, SplitAssignment] | None) -> tuple[dict, dict]:
    if not isinstance(config, PipelineConfig):
        _fail("CONFIG_INVALID", "expected PipelineConfig")
    require_id(run_id, "run_id")
    if not isinstance(sources, Mapping):
        _fail("INVALID_SOURCES", "sources must be a mapping of path to SourceRecord")
    checked_sources = {}
    for path, record in sources.items():
        if type(path) is not str or not path:
            _fail("INVALID_SOURCES", "source paths must be nonempty strings")
        if not isinstance(record, SourceRecord):
            _fail("INVALID_SOURCES", "source mapping values must be SourceRecord")
        checked_sources[path] = record
    checked_splits = {}
    if splits is not None:
        if not isinstance(splits, Mapping):
            _fail("INVALID_SPLIT", "splits must be a mapping of path to SplitAssignment")
        for path, assignment in splits.items():
            if type(path) is not str or not path:
                _fail("INVALID_SPLIT", "split paths must be nonempty strings")
            if not isinstance(assignment, SplitAssignment):
                _fail("INVALID_SPLIT", "split mapping values must be SplitAssignment")
            if (assignment.parents or assignment.reserved) and not config.group_policy:
                _fail("INVALID_SPLIT", "Parent links and reservations require split_policy")
            checked_splits[path] = assignment
    return checked_sources, checked_splits


def _source_format(path: str, fmt: str | None) -> str:
    suffix = PurePosixPath(path).suffix.lower().lstrip(".")
    if suffix in {"md", "markdown"}:
        return "markdown"
    if suffix in {"html", "htm"}:
        return "html"
    if suffix == "xhtml":
        return "xhtml"
    if suffix and _TOKEN_PATTERN.fullmatch(suffix):
        return suffix
    return fmt or "text"


def _requested_format(entry: InventoryEntry) -> str:
    suffix = PurePosixPath(entry.path).suffix.lower()
    if suffix in {".md", ".markdown"}:
        return "markdown"
    if suffix in {".html", ".htm"}:
        return "html"
    if suffix == ".xhtml":
        return "xhtml"
    if suffix in {".epub", ".docx", ".odt"}:
        return suffix[1:]
    if suffix == ".fb2":
        return "fb2"
    if suffix in {".xml", ".json", ".jsonl", ".csv", ".tsv"}:
        return suffix[1:]
    bare = suffix.lstrip(".")
    if bare and _TOKEN_PATTERN.fullmatch(bare):
        return bare
    return "txt"


@dataclass(frozen=True, slots=True)
class _RunMode:
    legacy_txt: bool
    manifest_schema: str
    report_schema: str
    record_schema: str
    text_format: str
    pipeline_name: str
    pipeline_version: str
    extractor_name: str
    extractor_version: str = "1.0"

    @property
    def new_manifest(self) -> bool:
        return not self.legacy_txt


def _run_mode(config: PipelineConfig) -> _RunMode:
    formats = config.extraction.formats
    text_format = config.views.training_output.text_format
    legacy = formats == ("txt",) and text_format == "plain"
    if legacy and not config.group_policy:
        return _RunMode(
            True, MANIFEST_SCHEMA_VERSION, REPORT_SCHEMA_VERSION,
            TEXT_RECORD_SCHEMA_VERSION, "plain",
            PIPELINE_NAME, PIPELINE_VERSION, EXTRACTOR_NAME,
            EXTRACTOR_VERSION,
        )
    new_formats = [item for item in formats
                   if item in {"markdown", "html", "xhtml", "epub", "docx",
                               "odt", "pdf", "fb2", "xml", "json", "jsonl",
                               "csv", "tsv"}]
    if not new_formats:
        extractor_name = "plaintext"
    elif len(formats) > 1:
        extractor_name = "mixed"
    else:
        extractor_name = new_formats[0]
    return _RunMode(
        False, grouping.SCHEMA if config.group_policy else MULTIFORMAT_MANIFEST_SCHEMA_VERSION,
        (view_manifests.REPORT_SCHEMA if config.views.purposes else
         grouping.SCHEMA if config.group_policy else MULTIFORMAT_REPORT_SCHEMA_VERSION),
        MULTIBLOCK_TEXT_RECORD_SCHEMA_VERSION, text_format,
        DOCUMENT_PIPELINE_NAME, DOCUMENT_PIPELINE_VERSION,
        extractor_name, "1.0",
    )


def _document_view(document, mode: _RunMode):
    if mode.legacy_txt:
        return None
    if mode.text_format == "markdown":
        return render_document_markdown(document)
    return render_document_txt(document)


def _permission_allows_training(record: SourceRecord) -> bool:
    for permission in record.permissions:
        if (permission.purpose is PermissionPurpose.TRAINING
                and permission.status is PermissionStatus.ALLOWED):
            return True
    return False


def _entry_diagnostic_dicts(diagnostics: tuple[Diagnostic, ...] | list[Diagnostic]) -> list[dict]:
    return [diag.to_dict() for diag in diagnostics]


def _report_entry(path: str, status: str, reason_code: str | None,
                  inventory_state: str, fmt: str | None,
                  diagnostics: tuple[Diagnostic, ...] | list[Diagnostic],
                  snapshot: SnapshotRef | None = None, *,
                  split: str | None = None, split_group_id: str | None = None) -> dict:
    data = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "path": path,
        "status": status,
        "reason_code": reason_code,
        "inventory_state": inventory_state,
        "format": fmt,
        "source_id": None,
        "source_revision": None,
        "document_id": None,
        "revision_id": None,
        "snapshot_sha256": None,
        "split": split if status == "accepted" else None,
        "split_group_id": split_group_id if status == "accepted" else None,
        "diagnostics": _entry_diagnostic_dicts(diagnostics),
    }
    if snapshot is not None:
        data.update({
            "source_id": snapshot.source_id,
            "source_revision": snapshot.source_revision,
            "document_id": snapshot.document_id,
            "revision_id": snapshot.revision_id,
            "snapshot_sha256": snapshot.snapshot_sha256,
        })
    return data


def _representatives(entries, sources, splits, config, partitions):
    """Choose among binary copies only after considering source eligibility."""
    candidates = {}
    for entry in entries:
        if entry.state not in {"admissible", "alias"}:
            continue
        record = sources.get(entry.path)
        assignment = splits.get(entry.path, SplitAssignment())
        valid = (record is not None and record.project_id == config.project.id
                 and record.source_sha256 == entry.sha256
                 and record.status is SourceStatus.ACCEPTED and record.document_id
                 and _requested_format(entry) in config.extraction.formats)
        if valid:
            partitions.check(assignment.split, group=assignment.split_group_id,
                             binary=entry.sha256)
        valid = valid and (config.privacy is None or config.privacy.permits_license(record.license))
        allowed = valid and _permission_allows_training(record)
        rank = (not valid, config.views.training_corpus_enabled and not allowed,
                assignment.split is None, entry.path)
        if entry.sha256 not in candidates or rank < candidates[entry.sha256]:
            candidates[entry.sha256] = rank
    for entry in entries:
        if entry.state in {"admissible", "alias"}:
            # An indexed occurrence must be bound to its own source record.
            # Reusing a different source's snapshot would invalidate its spans.
            path = entry.path if config.identity_index or config.group_policy else candidates[entry.sha256][-1]
            entry = replace(entry, representative=path,
                            state="admissible" if entry.path == path else "alias")
        yield entry


def _process_entry(
    entry: InventoryEntry,
    *,
    config: PipelineConfig,
    mode: _RunMode,
    sources: dict[str, SourceRecord],
    splits: dict[str, SplitAssignment],
    registry: ExtractorRegistry,
    store: SnapshotStore,
    seen_document_ids: set[str],
    hits: list,
) -> tuple[dict, SnapshotRef | None]:
    if entry.state == "omitted":
        diagnostics = list(entry.diagnostics)
        reason = diagnostics[0].code if diagnostics else "EXCLUDED"
        if not diagnostics:
            diagnostics = [_diag(reason, "Path omitted by policy", Severity.INFO, "ingestion")]
        return _report_entry(entry.path, "omitted", reason, entry.state,
                             entry.format, diagnostics), None
    if entry.state == "alias":
        diag = _diag("SOURCE_ALIAS", "Binary duplicate of an earlier path",
                     Severity.INFO, "ingestion",
                     {"representative": entry.representative or ""})
        return _report_entry(entry.path, "alias", "SOURCE_ALIAS", entry.state,
                             entry.format, [diag]), None
    if entry.state == "rejected":
        diagnostics = list(entry.diagnostics)
        reason = diagnostics[0].code if diagnostics else "REJECTED"
        if not diagnostics:
            diagnostics = [_diag(reason, "Rejected during inventory")]
        return _report_entry(entry.path, "rejected", reason, entry.state,
                             entry.format, diagnostics), None

    record = sources.get(entry.path)
    if record is None:
        diag = _diag("SOURCE_RECORD_MISSING", "No explicit SourceRecord for this path",
                     Severity.ERROR, "source")
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    if record.project_id != config.project.id:
        diag = _diag("SOURCE_PROJECT_MISMATCH", "SourceRecord belongs to another project",
                     Severity.ERROR, "source")
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    if entry.sha256 is None or record.source_sha256 != entry.sha256:
        diag = _diag("SOURCE_HASH_MISMATCH", "SourceRecord digest differs from inventory",
                     Severity.ERROR, "source")
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    if record.document_id is None:
        diag = _diag("DOCUMENT_ID_REQUIRED", "SourceRecord requires document_id",
                     Severity.ERROR, "source")
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    if record.status is not SourceStatus.ACCEPTED:
        code = {SourceStatus.REJECTED: "SOURCE_REJECTED",
                SourceStatus.UNAVAILABLE: "SOURCE_UNAVAILABLE"}.get(
                    record.status, "SOURCE_NOT_ACCEPTED")
        diag = _diag(code, "SourceRecord is not accepted for processing",
                     Severity.ERROR, "source",
                     {"status": record.status.value})
        return _report_entry(entry.path, "rejected", code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    requested_format = _requested_format(entry)
    if config.privacy:
        metadata = (record.title, record.author_or_entity, record.sanitized_uri,
                    record.license, record.scope, record.document_date)
        decision, blocked = filters.assess(config, record, requested_format, "source", metadata)
        if blocked:
            return _report_entry(entry.path, "rejected", blocked.code, entry.state,
                                 entry.format, [decision, blocked]), None
        entry = replace(entry, diagnostics=(*entry.diagnostics, decision))
    expected_inventory_format = (
        "zip" if requested_format in {"epub", "docx", "odt"}
        else "pdf" if requested_format == "pdf"
        else "text"
    )
    if entry.format != expected_inventory_format:
        diag = _diag("UNSUPPORTED_FORMAT", "Pipeline source format is unsupported",
                     Severity.ERROR, "extraction", {"format": entry.format or "unknown"})
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    if requested_format not in config.extraction.formats:
        diag = _diag(
            "UNSUPPORTED_FORMAT",
            "Requested extraction format is not explicitly enabled",
            Severity.ERROR, "extraction",
            {"format": requested_format,
             "enabled": list(config.extraction.formats)},
        )
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None

    try:
        content = _read_source_bytes(config.knowledge_source.path, entry.path,
                                     config.ingestion.max_file_bytes)
    except _ReadError as exc:
        diag = _diag(exc.code, exc.message, Severity.ERROR, "ingestion")
        return _report_entry(entry.path, "error", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    if sha256_bytes(content) != entry.sha256:
        diag = _diag("FILE_CHANGED", "Source bytes differ from inventory digest",
                     Severity.ERROR, "ingestion")
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    try:
        source = Source(record, content)
    except ContractError as exc:
        diag = _diag("SOURCE_HASH_MISMATCH", f"Cannot bind source bytes: {exc.message}",
                     Severity.ERROR, "source")
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    dispatch_source = source
    if entry.state == "repair_pending":
        if requested_format != "pdf" or not config.extraction.pdf.repair:
            diag = _diag("PDF_REPAIR_ERROR",
                         "Repair is not enabled for this entry",
                         Severity.ERROR, "repair",
                         {"reason": "not_enabled"})
            return _report_entry(entry.path, "rejected", "DOCUMENT_CORRUPTED",
                                 entry.state, entry.format,
                                 list(entry.diagnostics) + [diag]), None
        try:
            outcome = repair_pdf(
                content, initial_code="DOCUMENT_CORRUPTED",
                limits=repair_limits_for(
                    max_bytes=config.extraction.max_bytes,
                    max_file_bytes=config.ingestion.max_file_bytes,
                    max_pages=config.extraction.pdf.max_pages,
                    max_stream_bytes=config.extraction.pdf.max_stream_bytes,
                ),
            )
        except Exception:
            diag = _diag("PDF_REPAIR_ERROR",
                         "PDF structural repair failed unexpectedly",
                         Severity.ERROR, "repair",
                         {"reason": "internal_error"})
            return _report_entry(entry.path, "rejected", "DOCUMENT_CORRUPTED",
                                 entry.state, entry.format,
                                 list(entry.diagnostics) + [diag]), None
        details = repair_diagnostic_details(outcome.receipt,
                                            outcome.receipt_sha256)
        repair_diag = _diag(
            "PDF_STRUCTURAL_REPAIR",
            ("PDF structural repair produced a verified derived copy"
             if outcome.repaired else
             "PDF structural repair abstained without changing the source"),
            Severity.INFO if outcome.repaired else Severity.WARNING,
            "repair", details=details,
        )
        if not outcome.repaired or outcome.content is None:
            diagnostics = list(entry.diagnostics) + [repair_diag]
            return _report_entry(entry.path, "rejected", "DOCUMENT_CORRUPTED",
                                 entry.state, entry.format, diagnostics), None
        dispatch_source = DerivedSource(
            source, outcome.content,
            {"kind": "pdf_repair", "receipt": outcome.receipt,
             "receipt_sha256": outcome.receipt_sha256},
        )

    checkpoint = (checkpoints.checkpoint_path(store, config, record, entry)
                  if config.checkpoints or config.execution else None)
    cached = checkpoints.restore(checkpoint, store, record)
    try:
        if cached is not None:
            hits.append(entry.path)
            extraction = cached
        elif requested_format in {"markdown", "html", "xhtml", "epub", "docx",
                                "odt", "pdf", "fb2", "xml", "json", "jsonl",
                                "csv", "tsv"}:
            extraction = dispatch(entry, registry, requested_format,
                                  dispatch_source,
                                  fmt=requested_format).result
        else:
            extraction = dispatch(entry, registry, "plaintext",
                                  dispatch_source).result
    except (ContractError, ValueError) as exc:
        message = getattr(exc, "message", str(exc))
        diag = _diag("EXTRACTION_ERROR", f"Cannot dispatch extraction: {message}",
                     Severity.ERROR, "extraction")
        return _report_entry(entry.path, "error", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    except Exception as exc:
        diag = _diag("EXTRACTION_ERROR", "Extractor raised an unexpected error",
                     Severity.ERROR, "extraction",
                     {"error_type": type(exc).__name__})
        return _report_entry(entry.path, "error", diag.code, entry.state,
                             entry.format, list(entry.diagnostics) + [diag]), None
    diagnostics = list(entry.diagnostics) + list(extraction.diagnostics)
    if extraction.state is ExtractionState.FAILED:
        if extraction.diagnostics:
            failure = extraction.diagnostics[0]
        else:
            failure = _diag("EXTRACTION_FAILED", "Extraction failed")
            diagnostics.append(failure)
        reason = failure.code
        technical = reason in {"EXTRACTOR_UNAVAILABLE", "DEPENDENCY_MISSING",
                               "INVALID_RESULT", "EXTRACTION_ERROR"}
        status = "error" if technical else "rejected"
        return _report_entry(entry.path, status, reason, entry.state,
                             entry.format, diagnostics), None
    extracted_document = extraction.document
    assert extracted_document is not None
    if extracted_document.partial and not config.extraction.allow_partial_documents:
        diag = _diag("PARTIAL_DOCUMENT", "Partial extraction is disabled by configuration",
                     Severity.ERROR, "extraction")
        diagnostics.append(diag)
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, diagnostics), None
    normalized = normalize_document(extracted_document)
    document = normalized.document
    if any(diag.code == "PDF_ELEMENTS" for diag in document.diagnostics):
        from mason.data.extractors.pdf_elements import validate_document_elements
        try:
            validate_document_elements(document)
        except ContractError:
            diag = _diag("INVALID_PDF_ELEMENTS", "Invalid PDF element links",
                         Severity.ERROR, "extraction")
            return _report_entry(entry.path, "rejected", diag.code, entry.state,
                                 entry.format, diagnostics + [diag]), None
    quality_report = evaluate_quality(
        document,
        normalization_report=normalized.report,
        require_content_quality=False,
        policy=config.quality,
        source_language=record.language if config.quality is not None else None,
    )
    quality_diagnostic = quality_report.diagnostic()
    diagnostics.append(quality_diagnostic)
    view = None
    if mode.legacy_txt:
        try:
            text = document_plain_text(document)
        except ContractError as exc:
            code = exc.code if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", exc.code) else "INVALID_TEXT"
            diag = _diag(code, exc.message, Severity.ERROR, "selection")
            diagnostics.append(diag)
            return _report_entry(entry.path, "rejected", code, entry.state,
                                 entry.format, diagnostics), None
    else:
        try:
            view = _document_view(document, mode)
            text = view.text
        except ContractError as exc:
            code = exc.code if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", exc.code) else "INVALID_TEXT"
            diag = _diag(code, exc.message, Severity.ERROR, "selection")
            diagnostics.append(diag)
            return _report_entry(entry.path, "rejected", code, entry.state,
                                 entry.format, diagnostics), None
    if config.privacy:
        decision, blocked = filters.assess(
            config, record, requested_format, "content",
            filters.document_values(extracted_document, document, text),
            document.revision.revision_id)
        if blocked:
            receipts = [d for d in diagnostics if d.code == "PRIVACY_DECISION"]
            return _report_entry(entry.path, "rejected", blocked.code, entry.state,
                                 entry.format, receipts + [decision, blocked]), None
        diagnostics.append(decision)
    document_id = document.revision.document_id
    if document_id in seen_document_ids:
        diag = _diag("DUPLICATE_DOCUMENT_ID",
                     "document_id already produced a snapshot in this run",
                     Severity.ERROR, "source")
        diagnostics.append(diag)
        return _report_entry(entry.path, "rejected", diag.code, entry.state,
                             entry.format, diagnostics), None
    if not document.partial and quality_report.decision == "reject":
        return _report_entry(entry.path, "rejected", quality_diagnostic.code,
                             entry.state, entry.format, diagnostics), None
    try:
        original = store.write(extracted_document) if normalized.report.changed else None
        snapshot = store.write(document)
        if cached is None:
            checkpoints.save(checkpoint, original or snapshot, extraction.diagnostics)
    except ContractError as exc:
        if config.execution:
            raise
        code = exc.code if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", exc.code) else "SNAPSHOT_WRITE_FAILED"
        diag = _diag(code, exc.message, Severity.ERROR, "snapshot")
        diagnostics.append(diag)
        return _report_entry(entry.path, "error", code, entry.state,
                             entry.format, diagnostics), None
    seen_document_ids.add(document_id)

    if document.partial:
        diag = _diag("PARTIAL_DOCUMENT", "Partial document is excluded from training",
                     Severity.WARNING, "selection")
        diagnostics.append(diag)
        return _report_entry(entry.path, "not_assigned", diag.code, entry.state,
                             entry.format, diagnostics, snapshot), snapshot
    if quality_report.decision in {"review", "abstain"}:
        return _report_entry(entry.path, "not_assigned",
                             quality_diagnostic.code, entry.state,
                             entry.format, diagnostics, snapshot), snapshot
    if not config.views.training_corpus_enabled:
        diag = _diag("TRAINING_VIEW_DISABLED", "TXT training corpus view was not enabled",
                     Severity.INFO, "selection")
        diagnostics.append(diag)
        return _report_entry(entry.path, "not_assigned", diag.code, entry.state,
                             entry.format, diagnostics, snapshot), snapshot
    if any(d.code == "PRIVACY_DECISION" and "training" in d.details["withheld"]
           for d in diagnostics):
        diag = _diag("PRIVACY_VIEW_WITHHELD", "Privacy policy excludes training",
                     Severity.WARNING, "privacy")
        return _report_entry(entry.path, "not_assigned", diag.code, entry.state,
                             entry.format, diagnostics + [diag], snapshot), snapshot
    if not _permission_allows_training(record):
        diag = _diag("TRAINING_NOT_AUTHORIZED",
                     "training purpose permission is not explicitly allowed",
                     Severity.WARNING, "permission")
        diagnostics.append(diag)
        return _report_entry(entry.path, "not_assigned", diag.code, entry.state,
                             entry.format, diagnostics, snapshot), snapshot

    assignment = splits.get(entry.path, SplitAssignment())
    return _report_entry(entry.path, "accepted", None, entry.state, entry.format,
                         diagnostics, snapshot, split=assignment.split,
                         split_group_id=assignment.split_group_id), snapshot


def _publish(report_entries, manifest_entries, store, exporter, mode, config,
             sources, splits, partitions, index, formats, catalog, near):
    """Preflight the full inventory, then stream selected snapshots in path order."""
    snapshots = {item.path: item.snapshot for item in manifest_entries}
    cached = index.lookup(snapshots) if index else {}
    all_keys = {}
    first = {}
    keys = {}
    representatives = {}

    def rank(path):
        assignment = splits.get(path, SplitAssignment())
        if index:
            ref = snapshots[path]
            return (assignment.split is None, ref.source_id, ref.source_revision,
                    ref.document_id, path)
        return (assignment.split is None, path)

    policy = config.group_policy
    receipt = None
    if policy:
        inputs = grouping.inputs_for(report_entries, sources, splits, snapshots, config.project.id)
        decisions = grouping.resolve(policy, inputs, {r.revision_id: r for r in snapshots.values()},
                                     store, config.project.id, catalog, near)
        for row in report_entries:
            if row["status"] != "accepted":
                continue
            decision = decisions[row["revision_id"]]
            reason = decision["exclusion"]
            if reason:
                row.update(status="not_assigned", reason_code=reason, split=None, split_group_id=None)
                row["diagnostics"].append(_diag(reason, "Group withheld from corpus",
                                                Severity.WARNING, "selection").to_dict())
            else:
                row.update(split=decision["split"], split_group_id=decision["group"])

    for row in report_entries:
        path = row["path"]
        if path not in snapshots:
            continue
        key = cached.get(path) or content_key(store.read(snapshots[path]))
        previous = first.setdefault(key, path)
        if previous != path and (canonical_text(store.read(snapshots[previous])) !=
                                 canonical_text(store.read(snapshots[path]))):
            _fail("IDENTITY_COLLISION", "Exact comparison failed for a content group")
        all_keys[path] = key
        assignment = splits.get(path, SplitAssignment())
        partitions.check(assignment.split, group=assignment.split_group_id,
                         binary=snapshots[path].source_sha256, content=key)
        if row["status"] == "accepted":
            keys[path] = key
            if key not in representatives or rank(path) < representatives[key]:
                representatives[key] = rank(path)

    # Keep the report in path order. A size-limited representative may fail,
    # so try the other eligible candidates before recording duplicate links.
    chosen = {}
    candidates = [row for row in report_entries if row["path"] in keys]
    candidates.sort(key=lambda row: (representatives[keys[row["path"]]][-1],
                                     rank(row["path"])))
    for row in candidates:
        path = row["path"]
        key = keys[path]
        representative = chosen.get(key)
        if representative is not None:
            diag = _diag("DUPLICATE_CONTENT", "Duplicate normalized text",
                         Severity.INFO, "selection",
                         {"representative": representative, "content_sha256": key,
                          "policy": "plain-nfc-1"})
        else:
            try:
                snapshot = snapshots[path]
                _write_candidate(store.read(snapshot), snapshot, sources[path],
                                 row, exporter, mode, config)
                chosen[key] = path
                row["diagnostics"].append(_diag(
                    "CONTENT_IDENTITY", "Selected normalized text", Severity.INFO,
                    "selection", {"policy": "plain-nfc-1", "content_sha256": key}
                ).to_dict())
                continue
            except ContractError as exc:
                if config.execution and exc.code != "RECORD_TOO_LARGE":
                    raise
                code = exc.code if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", exc.code) else "INVALID_RECORD"
                diag = _diag(code, exc.message, Severity.ERROR, "export")
        row.update(status="not_assigned", reason_code=diag.code,
                   split=None, split_group_id=None)
        row["diagnostics"].append(diag.to_dict())
    if index:
        from mason.data.identity_index import record_occurrences
        record_occurrences(report_entries, snapshots, sources, all_keys, formats)
    if policy:
        selected = [r["revision_id"] for r in report_entries if r["status"] == "accepted"]
        receipt = grouping.receipt(policy, inputs, decisions, selected, near)
    return len(cached), receipt


def _write_candidate(document, snapshot, record, row, exporter, mode, config):
    view = _document_view(document, mode)
    text = document_plain_text(document) if mode.legacy_txt else view.text
    document_id = snapshot.document_id
    output = config.views.training_output
    metadata = None
    if output.include_metadata:
        metadata = {"source_format": _source_format(row["path"], row["format"]), "status": "accepted"}
        if record.language is not None:
            metadata["language"] = record.language
    record_kwargs = {
        "document_id": document_id,
        "text": text,
        "source_refs": [source_ref_from_snapshot(snapshot)],
        "split": row["split"],
        "split_group_id": row["split_group_id"],
        "metadata": metadata,
    }
    if not mode.legacy_txt:
        record_kwargs.update({
            "text_format": mode.text_format,
            "schema_version": mode.record_schema,
            "text_view": view.record_ref(),
        })
    text_record = build_text_record(**record_kwargs)
    assert exporter is not None
    exporter.write_record(text_record)


def _run_id_check(run_id: object) -> str:
    if type(run_id) is not str:
        _fail("INVALID_RUN_ID", "run_id must be a string")
    return require_id(run_id, "run_id")


def run_pipeline(
    config: PipelineConfig,
    *,
    run_id: str,
    sources: Mapping[str, SourceRecord],
    splits: Mapping[str, SplitAssignment] | None = None,
    resume: bool = False,
    cancel=None,
) -> PipelineResult:
    """Ejecuta TXT/Markdown -> snapshots DocumentIR -> manifiestos/reportes -> JSONL.

    La vista ``document_ir`` es siempre obligatoria en esta versión. La vista
    ``training_corpus`` solo se publica si la configuración la habilita y cada
    documento tiene ``PermissionPurpose.TRAINING`` con estado ``ALLOWED``.
    Sin Markdown ni ``text_format: markdown`` se conserva el formato TXT
    histórico (manifiestos 1.0, registros 1.1); en caso contrario se usan
    manifiestos/reportes 1.1 y registros multibloque 1.2 con ``text_view``.
    """
    checked_sources, checked_splits = _validate_inputs(config, run_id, sources, splits)
    _run_id_check(run_id)
    if type(resume) is not bool or (cancel is not None and not callable(cancel)):
        _fail("CONFIG_INVALID", "Invalid execution controls")
    catalog = None
    if config.group_policy:
        if not config.views.training_corpus_enabled and not config.views.purposes:
            _fail("INVALID_SPLIT_POLICY", "Partition decisions require training corpus")
        catalog = config.group_policy.catalog(config.project.storage_root, config.project.id)
    protected = similarity.protected_index(config.similarity, config.group_policy,
                                           config.project.storage_root, config.project.id)
    unknown_splits = sorted(set(checked_splits) - set(checked_sources))
    if unknown_splits:
        _fail("INVALID_SPLIT", "split assignment has no matching SourceRecord")
    try:
        entries = inventory(InventoryRequest(
            root=config.knowledge_source.path,
            include=config.knowledge_source.include,
            exclude=config.knowledge_source.exclude,
            max_file_bytes=config.ingestion.max_file_bytes,
            max_total_bytes=config.ingestion.max_total_bytes,
            max_zip_entries=config.ingestion.max_zip_entries,
            max_zip_compressed=config.ingestion.max_zip_compressed,
            max_zip_uncompressed=config.ingestion.max_zip_uncompressed,
            max_zip_ratio=config.ingestion.max_zip_ratio,
            max_xml_bytes=config.ingestion.max_xml_bytes,
            max_xml_depth=config.ingestion.max_xml_depth,
            max_pdf_pages=config.extraction.pdf.max_pages,
            max_pdf_stream_bytes=config.extraction.pdf.max_stream_bytes,
            pdf_repair=config.extraction.pdf.repair,
            symlinks="reject",
        ))
    except OSError as exc:
        _fail("INVENTORY_FAILED", f"cannot inventory knowledge source: {exc}")

    partitions = Partitions()
    for assignment in checked_splits.values():
        partitions.check(assignment.split, group=assignment.split_group_id)
    entries = list(_representatives(entries, checked_sources, checked_splits,
                                    config, partitions))
    with progress.coordinate(config, run_id, entries, checked_sources, checked_splits,
                             resume, cancel) as journal:
        return _execute(config, run_id, entries, checked_sources, checked_splits,
                        partitions, catalog, protected, journal)


def _registry(config):
    registry = ExtractorRegistry()
    registry.register(PlaintextExtractor(
        regional_codec=config.extraction.regional_codec,
        max_bytes=config.extraction.max_bytes,
        repair_mojibake=config.extraction.repair_mojibake,
        repair_expected_sha256=config.extraction.repair_expected_sha256,
    ))
    md = config.extraction.markdown
    registry.register(MarkdownExtractor(
        max_bytes=config.extraction.max_bytes,
        max_nodes=md.max_nodes,
        max_depth=md.max_depth,
        max_output_chars=md.max_output_chars,
        max_frontmatter_bytes=md.max_frontmatter_bytes,
        max_link_chars=md.max_link_chars,
        frontmatter=md.frontmatter,
        table_profile=md.table_profile,
    ))
    hp = config.extraction.html
    html_kwargs = {
        "max_bytes": config.extraction.max_bytes,
        "max_nodes": hp.max_nodes,
        "max_depth": hp.max_depth,
        "max_attributes": hp.max_attributes,
        "max_attribute_chars": hp.max_attribute_chars,
        "max_entities": hp.max_entities,
        "max_output_chars": hp.max_output_chars,
        "max_link_chars": hp.max_link_chars,
        "profile": hp.profile,
    }
    registry.register(HtmlExtractor(**html_kwargs))
    registry.register(XhtmlExtractor(**html_kwargs))
    archive_limits = ArchiveLimits(
        max_bytes=config.ingestion.max_file_bytes,
        max_entries=config.ingestion.max_zip_entries,
        max_compressed=config.ingestion.max_zip_compressed,
        max_uncompressed=config.ingestion.max_zip_uncompressed,
        max_ratio=config.ingestion.max_zip_ratio,
        max_xml_bytes=config.ingestion.max_xml_bytes,
        max_xml_depth=config.ingestion.max_xml_depth,
    )
    registry.register(EpubExtractor(archive_limits, XhtmlExtractor(**html_kwargs)))
    registry.register(DocxExtractor(archive_limits))
    xml_cfg = config.extraction.xml
    xml_limits = replace(archive_limits, max_xml_depth=xml_cfg.max_depth)
    registry.register(OdtExtractor(archive_limits))
    pdf_cfg = config.extraction.pdf
    registry.register(PdfExtractor(
        max_bytes=config.extraction.max_bytes,
        max_pages=pdf_cfg.max_pages,
        max_stream_bytes=pdf_cfg.max_stream_bytes,
        max_output_chars=pdf_cfg.max_output_chars,
        fallback_backends=pdf_cfg.fallback_backends,
        compare_pages=pdf_cfg.compare_pages,
        max_fallback_pages=pdf_cfg.max_fallback_pages,
        character_diagnostics=pdf_cfg.character_diagnostics,
        character_recovery=pdf_cfg.character_recovery,
        layout=pdf_cfg.layout,
        structure=pdf_cfg.structure,
        elements=pdf_cfg.elements,
    ))
    registry.register(Fb2Extractor(
        xml_limits, max_nodes=xml_cfg.max_nodes,
        max_output_chars=xml_cfg.max_output_chars))
    if xml_cfg.fields:
        registry.register(XmlExtractor(
            fields=tuple((item.name, item.path, item.include_descendants)
                         for item in xml_cfg.fields),
            root=xml_cfg.root, profile=xml_cfg.profile,
            namespaces=xml_cfg.namespaces, limits=xml_limits,
            max_nodes=xml_cfg.max_nodes,
            max_output_chars=xml_cfg.max_output_chars))
    records_cfg = config.extraction.records
    if records_cfg.fields:
        for record_format in ("json", "jsonl", "csv", "tsv"):
            registry.register(RecordsExtractor(
                format=record_format, fields=records_cfg.fields,
                encoding=records_cfg.encoding,
                null_values=records_cfg.null_values,
                delimiter=records_cfg.delimiter,
                header=records_cfg.header,
                max_records=records_cfg.max_records,
                max_output_chars=records_cfg.max_output_chars,
                max_field_chars=records_cfg.max_field_chars,
                max_bytes=config.extraction.max_bytes))
    return registry


def _execute(config, run_id, entries, checked_sources, checked_splits, partitions, catalog, protected, journal):
    run_dir = journal.delivery if journal else config.output_root / run_id
    mode = _run_mode(config)
    store = SnapshotStore(config.project.storage_root, project_id=config.project.id)
    registry = _registry(config)
    if not journal:
        try:
            run_dir.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            _fail("RUN_DIRECTORY_FAILED", f"cannot create run directory: {exc}")

    exporter = None
    try:
        if config.views.training_corpus_enabled:
            exporter_kwargs = {
                "compression": config.views.training_output.compression,
                "max_record_bytes": config.views.training_output.max_record_bytes,
            }
            if not mode.legacy_txt:
                exporter_kwargs["text_format"] = mode.text_format
                exporter_kwargs["schema_version"] = mode.record_schema
            output = run_dir / "artifacts" / "training_corpus"
            if journal:
                exporter = progress.Segments(journal, config.execution.segment_records,
                                             output, exporter_kwargs,
                                             byte_limit=config.execution.segment_bytes)
            else:
                exporter = JsonlExporter(output, **exporter_kwargs).__enter__()
        report_entries: list[dict] = []
        manifest_entries: list[DocumentIRManifestEntry] = []
        for entry, report_entry, snapshot, hit in execution.process(
                entries, config, mode, checked_sources, checked_splits, registry, store, journal):
            if journal:
                journal.entry(entry, report_entry, snapshot, hit)
            report_entries.append(report_entry)
            if snapshot is not None:
                manifest_entries.append(DocumentIRManifestEntry(entry.path, snapshot))
        report_entries.sort(key=lambda item: item["path"])
        manifest_entries.sort(key=lambda item: item.path)

        if journal:
            journal.check()
            journal.stage("selecting")
        shards = ()
        index = None
        identity_hits = 0
        partition = None
        if config.identity_index:
            from mason.data.identity_index import IdentityIndex
            index = IdentityIndex(config.project.storage_root, config.project.id)
        analysis = signature_cache = near = None
        similarity_hits = 0
        if config.similarity:
            refs = {item.snapshot.revision_id: item.snapshot for item in manifest_entries}
            cached = index.lookup_signatures(refs, config.similarity) if index else None
            analysis, signatures, similarity_hits = similarity.analyze(
                refs, store, config.similarity, cached=cached, protected=protected)
            signature_cache = (config.similarity, signatures)
            if config.similarity.mode == "group":
                near = analysis
        if exporter is not None or index or config.views.purposes:
            formats = {entry.path: _requested_format(entry) for entry in entries}
            identity_hits, partition = _publish(report_entries, manifest_entries, store, exporter, mode,
                                     config, checked_sources, checked_splits, partitions,
                                     index, formats, catalog, near)
        if exporter is not None:
            if journal:
                shards = exporter.finalize()
            else:
                shard = exporter.finalize(publish_empty=False)
                shards = (shard,) if shard is not None else ()
            exporter = None

        if journal:
            journal.check()
            journal.stage("reporting")

        if config.views.purposes:
            view_manifests.assess(report_entries, manifest_entries, checked_sources,
                                  config.views.purposes, store, partition)
        if config.privacy:
            paths = filters.safe_paths(report_entries, config.project.id)
            manifest_entries = sorted(
                (replace(item, path=paths[item.path]) if item.path in paths else item
                 for item in manifest_entries), key=lambda item: item.path)

        counts = {"discovered": len(report_entries), "accepted": 0, "not_assigned": 0,
                  "rejected": 0, "error": 0, "omitted": 0, "alias": 0}
        split_counts = {"train": 0, "validation": 0, "test": 0, "unassigned": 0}
        reasons: dict[str, int] = {}
        for entry_report in report_entries:
            counts[entry_report["status"]] += 1
            if entry_report["reason_code"] is not None:
                code = entry_report["reason_code"]
                reasons[code] = reasons.get(code, 0) + 1
            if entry_report["status"] == "accepted":
                split_key = "unassigned" if entry_report["split"] is None else entry_report["split"]
                split_counts[split_key] += 1
        partial_snapshots = sum(1 for item in manifest_entries if item.snapshot.partial)
        complete = counts["error"] == 0 and partial_snapshots == 0

        document_manifest = DocumentIRManifest(
            project_id=config.project.id,
            run_id=run_id,
            config_schema_version=config.schema_version,
            config_sha256=config.effective_sha256,
            complete=complete,
            documents=tuple(manifest_entries),
            partition_sha256=partition["sha256"] if partition else None,
            schema_version=mode.manifest_schema,
            pipeline_name=mode.pipeline_name,
            pipeline_version=mode.pipeline_version,
            extractor_name=mode.extractor_name,
            extractor_version=mode.extractor_version,
        )
        doc_manifest_sha = write_document_ir_manifest(
            run_dir / DOCUMENT_IR_MANIFEST_REL, document_manifest
        )
        training_manifest: TrainingCorpusManifest | None = None
        training_ref = None
        if config.views.training_corpus_enabled:
            training_manifest = TrainingCorpusManifest(
                project_id=config.project.id,
                run_id=run_id,
                config_schema_version=config.schema_version,
                config_sha256=config.effective_sha256,
                complete=complete,
                document_ir_manifest_path="../document_ir/manifest.json",
                document_ir_manifest_sha256=doc_manifest_sha,
                shards=shards,
                partition=partition,
                splits=split_counts,
                schema_version=mode.manifest_schema,
                pipeline_name=mode.pipeline_name,
                pipeline_version=mode.pipeline_version,
                extractor_name=mode.extractor_name,
                extractor_version=mode.extractor_version,
            )
            training_sha = write_training_corpus_manifest(
                run_dir / TRAINING_CORPUS_MANIFEST_REL, training_manifest
            )
            training_ref = {"path": TRAINING_CORPUS_MANIFEST_REL,
                            "file_sha256": training_sha}
        similarity_ref = None
        if analysis is not None:
            digest = write_json_atomic(run_dir / similarity.REPORT_PATH, analysis)
            similarity_ref = {"path": similarity.REPORT_PATH, "file_sha256": digest,
                              "summary": analysis["summary"], "base_schema": mode.report_schema}
        extra = None
        if config.views.purposes:
            extra = view_manifests.publish(run_dir, config.views.purposes, document_manifest,
                                           doc_manifest_sha, report_entries, partition,
                                           config.views.training_corpus_enabled)
        documents_bytes = serialize_entries(report_entries)
        documents_sha = write_bytes_atomic(run_dir / DOCUMENTS_REPORT_REL, documents_bytes)
        diagnostics_bytes = serialize_diagnostic_rows(diagnostic_rows(report_entries))
        diagnostics_sha = write_bytes_atomic(run_dir / DIAGNOSTICS_REPORT_REL, diagnostics_bytes)
        report = RunReport(
            project_id=config.project.id,
            run_id=run_id,
            config_schema_version=config.schema_version,
            config_sha256=config.effective_sha256,
            complete=complete,
            training_enabled=config.views.training_corpus_enabled,
            counts=counts,
            splits=split_counts,
            reasons=reasons,
            artifacts={
                "document_ir_manifest": {
                    "path": DOCUMENT_IR_MANIFEST_REL,
                    "file_sha256": doc_manifest_sha,
                },
                "documents_report": {
                    "path": DOCUMENTS_REPORT_REL,
                    "file_sha256": documents_sha,
                },
                "diagnostics_report": {
                    "path": DIAGNOSTICS_REPORT_REL,
                    "file_sha256": diagnostics_sha,
                },
                "training_corpus_manifest": training_ref,
            },
            purpose_views=extra,
            similarity=similarity_ref,
            schema_version=similarity.REPORT_SCHEMA if analysis else mode.report_schema,
            pipeline_name=mode.pipeline_name,
            pipeline_version=mode.pipeline_version,
            extractor_name=mode.extractor_name,
            extractor_version=mode.extractor_version,
        )
        write_run_report(run_dir / RUN_REPORT_REL, report)
        if journal:
            journal.check()
            journal.stage("verifying")
        verified = verify_run(run_dir, config.project.storage_root)
        if journal:
            journal.publish(training_manifest, config.views.purposes, similarity_ref)
            run_dir = journal.final
    except BaseException:
        if exporter is not None:
            exporter.abort()
        if not journal:
            shutil.rmtree(run_dir, ignore_errors=True)
        raise
    # The verified directory is the recovery source if the optional index fails.
    if index:
        index._commit_verified(verified, report_entries, document_manifest,
                               signature_cache=signature_cache)
    return PipelineResult(run_id, run_dir, verified, document_manifest,
                          training_manifest, identity_hits, similarity_hits)


def run_pipeline_yaml(
    config_path: str | Path,
    *,
    run_id: str,
    sources: Mapping[str, SourceRecord],
    splits: Mapping[str, SplitAssignment] | None = None,
    resume: bool = False,
    cancel=None,
    authorized_root: str | Path | None = None,
) -> PipelineResult:
    """Carga YAML seguro y ejecuta el recorrido documental completo."""
    config = load_config_yaml(config_path, authorized_root=authorized_root)
    return run_pipeline(config, run_id=run_id, sources=sources, splits=splits,
                        resume=resume, cancel=cancel)
