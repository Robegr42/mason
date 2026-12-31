"""Reporte por documento, diagnósticos y resumen de ejecución verificable."""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
from pathlib import Path

from mason.contracts import ContractError, parse_json_object, sha256_bytes
from mason.contracts.validation import (require_diagnostic_code, require_hash,
                                        require_id, require_token)
from mason.data.document import Diagnostic
from mason.data.privacy import validate_decisions
from mason.data.exporters import ALLOWED_SPLITS
from mason.data.reports.io import (fail, read_json_object, require_artifact_ref,
                                   require_counts, require_mapping,
                                   require_pipeline_identity, require_project_run,
                                   require_rel_path, write_bytes_atomic,
                                   write_json_atomic)
from mason.data.splits import SCHEMA as GROUP_SCHEMA
from mason.data import similarity as near
from .view_manifests import REPORT_SCHEMA as VIEW_SCHEMA, validate_links, verify_views
from mason.data.reports.manifests import (DOCUMENT_EXTRACTORS,
                                          DOCUMENT_PIPELINE_NAME,
                                          DOCUMENT_PIPELINE_VERSION,
                                          EXTRACTOR_NAME, EXTRACTOR_VERSION,
                                          MULTIFORMAT_MANIFEST_SCHEMA_VERSION,
                                          PIPELINE_NAME, PIPELINE_VERSION,
                                          _verify_document_ir,
                                          _verify_training)

REPORT_SCHEMA_VERSION = "1.0"
MULTIFORMAT_REPORT_SCHEMA_VERSION = "1.1"
RUN_REPORT_REL = "reports/run.json"
DOCUMENTS_REPORT_REL = "reports/documents.jsonl"
DIAGNOSTICS_REPORT_REL = "reports/diagnostics.jsonl"
DOCUMENT_IR_MANIFEST_REL = "artifacts/document_ir/manifest.json"
TRAINING_CORPUS_MANIFEST_REL = "artifacts/training_corpus/manifest.json"
STATUS_VALUES = ("accepted", "not_assigned", "rejected", "error", "omitted", "alias")
COUNTER_KEYS = {"discovered", "accepted", "not_assigned", "rejected", "error",
                "omitted", "alias"}
SPLIT_KEYS = {"train", "validation", "test", "unassigned"}
ENTRY_FIELDS = {
    "schema_version", "path", "status", "reason_code", "inventory_state",
    "format", "source_id", "source_revision", "document_id", "revision_id",
    "snapshot_sha256", "split", "split_group_id", "diagnostics",
}
SNAPSHOT_FIELDS = ("source_id", "source_revision", "document_id", "revision_id",
                   "snapshot_sha256")


def validate_report_entry(value: object) -> dict:
    data = require_mapping(value, "report entry", ENTRY_FIELDS)
    if data["schema_version"] != REPORT_SCHEMA_VERSION:
        fail("INVALID_MANIFEST", "unsupported report entry schema")
    path = require_rel_path(data["path"], "path")
    status = data["status"]
    if status not in STATUS_VALUES:
        fail("INVALID_MANIFEST", "unknown document status")
    inventory_state = data["inventory_state"]
    if inventory_state not in {"admissible", "repair_pending", "alias",
                               "rejected", "omitted"}:
        fail("INVALID_MANIFEST", "unknown inventory state")
    if inventory_state == "omitted" and status != "omitted":
        fail("INVALID_MANIFEST", "omitted entry has inconsistent status")
    if inventory_state == "alias" and status != "alias":
        fail("INVALID_MANIFEST", "alias entry has inconsistent status")
    if inventory_state == "rejected" and status != "rejected":
        fail("INVALID_MANIFEST", "rejected inventory entry has inconsistent status")
    if inventory_state in {"admissible", "repair_pending"} and status not in {
            "accepted", "not_assigned", "rejected", "error"}:
        fail("INVALID_MANIFEST", "admissible entry has inconsistent status")
    reason = data["reason_code"]
    if reason is not None:
        require_diagnostic_code(reason, "reason_code")
    fmt = data["format"]
    if fmt is not None:
        require_token(fmt, "format")
    for name in SNAPSHOT_FIELDS[:4]:
        if data[name] is not None:
            require_id(data[name], name)
    if data["snapshot_sha256"] is not None:
        require_hash(data["snapshot_sha256"], "snapshot_sha256")
    split = data["split"]
    if split is not None and split not in ALLOWED_SPLITS:
        fail("INVALID_MANIFEST", "invalid split in report entry")
    group = data["split_group_id"]
    if group is not None:
        require_id(group, "split_group_id")
    if type(data["diagnostics"]) is not list:
        fail("INVALID_MANIFEST", "diagnostics must be a list")
    diagnostics = [Diagnostic.from_dict(item).to_dict() for item in data["diagnostics"]]
    validate_decisions(diagnostics, status, reason)
    if status == "accepted":
        if reason is not None:
            fail("INVALID_MANIFEST", "accepted entry cannot have reason_code")
        if fmt is None or any(data[name] is None for name in SNAPSHOT_FIELDS):
            fail("INVALID_MANIFEST", "accepted entry lacks snapshot identity")
    else:
        if reason is None:
            fail("INVALID_MANIFEST", "non-accepted entry requires reason_code")
        if not any(diag["code"] == reason for diag in diagnostics):
            fail("INVALID_MANIFEST", "reason_code is missing from diagnostics")
        if split is not None or group is not None:
            fail("INVALID_MANIFEST", "non-accepted entry cannot have split metadata")
        if status == "not_assigned":
            if fmt is None or any(data[name] is None for name in SNAPSHOT_FIELDS):
                fail("INVALID_MANIFEST", "not_assigned snapshot entry lacks identity")
        else:
            if any(data[name] is not None for name in SNAPSHOT_FIELDS):
                fail("INVALID_MANIFEST", "entry without snapshot has identity fields")
    ordered = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "path": path,
        "status": status,
        "reason_code": reason,
        "inventory_state": inventory_state,
        "format": fmt,
        "source_id": data["source_id"],
        "source_revision": data["source_revision"],
        "document_id": data["document_id"],
        "revision_id": data["revision_id"],
        "snapshot_sha256": data["snapshot_sha256"],
        "split": split,
        "split_group_id": group,
        "diagnostics": diagnostics,
    }
    return ordered


def _encode_line(value: dict) -> bytes:
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return (text + "\n").encode("utf-8")


def serialize_entries(entries: list[dict]) -> bytes:
    lines = []
    previous = None
    for raw in entries:
        entry = validate_report_entry(raw)
        if previous is not None and entry["path"] <= previous:
            fail("INVALID_MANIFEST", "document report paths must be sorted and unique")
        previous = entry["path"]
        lines.append(_encode_line(entry))
    return b"".join(lines)


def load_report_entries(path: str | Path) -> list[dict]:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        fail("INVALID_MANIFEST", f"cannot read document report: {exc}")
    if raw and not raw.endswith(b"\n"):
        fail("INVALID_MANIFEST", "document report is not newline terminated")
    entries = []
    previous = None
    for number, line in enumerate(raw.splitlines(keepends=True), start=1):
        try:
            text = line.decode("utf-8")
            value = parse_json_object(text[:-1])
        except (UnicodeDecodeError, ContractError) as exc:
            fail("INVALID_MANIFEST", f"invalid report line {number}: {exc}")
        entry = validate_report_entry(value)
        if line != _encode_line(entry):
            fail("INVALID_MANIFEST", f"report line {number} is not canonical")
        if previous is not None and entry["path"] <= previous:
            fail("INVALID_MANIFEST", "report paths must be sorted and unique")
        previous = entry["path"]
        entries.append(entry)
    return entries


def diagnostic_rows(entries: list[dict]) -> list[dict]:
    rows = []
    for raw in entries:
        entry = validate_report_entry(raw)
        for diag in entry["diagnostics"]:
            rows.append({"schema_version": REPORT_SCHEMA_VERSION,
                         "path": entry["path"], "diagnostic": diag})
    return rows


def serialize_diagnostic_rows(rows: list[dict]) -> bytes:
    lines = []
    for row in rows:
        data = require_mapping(row, "diagnostic row", {"schema_version", "path", "diagnostic"})
        if data["schema_version"] != REPORT_SCHEMA_VERSION:
            fail("INVALID_MANIFEST", "unsupported diagnostic row schema")
        path = require_rel_path(data["path"], "path")
        diag = Diagnostic.from_dict(data["diagnostic"]).to_dict()
        clean = {"schema_version": REPORT_SCHEMA_VERSION, "path": path, "diagnostic": diag}
        lines.append(_encode_line(clean))
    return b"".join(lines)


def load_diagnostic_rows(path: str | Path) -> list[dict]:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        fail("INVALID_MANIFEST", f"cannot read diagnostics report: {exc}")
    if raw and not raw.endswith(b"\n"):
        fail("INVALID_MANIFEST", "diagnostics report is not newline terminated")
    rows = []
    previous = None
    for number, line in enumerate(raw.splitlines(keepends=True), start=1):
        try:
            value = parse_json_object(line.decode("utf-8")[:-1])
        except (UnicodeDecodeError, ContractError) as exc:
            fail("INVALID_MANIFEST", f"invalid diagnostics line {number}: {exc}")
        data = require_mapping(value, "diagnostic row", {"schema_version", "path", "diagnostic"})
        if data["schema_version"] != REPORT_SCHEMA_VERSION:
            fail("INVALID_MANIFEST", "unsupported diagnostic row schema")
        clean = {"schema_version": REPORT_SCHEMA_VERSION,
                 "path": require_rel_path(data["path"], "path"),
                 "diagnostic": Diagnostic.from_dict(data["diagnostic"]).to_dict()}
        if line != _encode_line(clean):
            fail("INVALID_MANIFEST", f"diagnostics line {number} is not canonical")
        if previous is not None and clean["path"] < previous:
            fail("INVALID_MANIFEST", "diagnostics paths must be sorted")
        previous = clean["path"]
        rows.append(clean)
    return rows


def _validate_artifacts(value: object, training_enabled: bool) -> dict:
    data = require_mapping(value, "artifacts", {
        "document_ir_manifest", "documents_report", "diagnostics_report",
        "training_corpus_manifest",
    })
    doc = require_artifact_ref(data["document_ir_manifest"], "document_ir_manifest")
    if doc["path"] != DOCUMENT_IR_MANIFEST_REL:
        fail("INVALID_MANIFEST", "unexpected document_ir manifest path")
    documents = require_artifact_ref(data["documents_report"], "documents_report")
    if documents["path"] != DOCUMENTS_REPORT_REL:
        fail("INVALID_MANIFEST", "unexpected documents report path")
    diagnostics = require_artifact_ref(data["diagnostics_report"], "diagnostics_report")
    if diagnostics["path"] != DIAGNOSTICS_REPORT_REL:
        fail("INVALID_MANIFEST", "unexpected diagnostics report path")
    if training_enabled:
        training = require_artifact_ref(data["training_corpus_manifest"],
                                        "training_corpus_manifest")
        if training["path"] != TRAINING_CORPUS_MANIFEST_REL:
            fail("INVALID_MANIFEST", "unexpected training_corpus manifest path")
    else:
        if data["training_corpus_manifest"] is not None:
            fail("INVALID_MANIFEST", "training manifest must be null when view is disabled")
        training = None
    return {
        "document_ir_manifest": doc,
        "documents_report": documents,
        "diagnostics_report": diagnostics,
        "training_corpus_manifest": training,
    }


def _similarity_link(value):
    link = require_mapping(value, "similarity", {"base_schema", "path", "file_sha256", "summary"})
    if (link["path"] != near.REPORT_PATH or link["base_schema"] not in (
            REPORT_SCHEMA_VERSION, MULTIFORMAT_REPORT_SCHEMA_VERSION, GROUP_SCHEMA, VIEW_SCHEMA)):
        fail("INVALID_MANIFEST", "Unexpected similarity link")
    require_hash(link["file_sha256"], "file_sha256")
    summary = require_mapping(link["summary"], "similarity summary", {
        "documents", "possible_pairs", "examined", "saturated_buckets", "truncated_documents",
        "abstentions", "relations", "catalog_matches"})
    if type(summary["relations"]) is not dict:
        fail("INVALID_MANIFEST", "Invalid similarity counts")
    require_counts(summary["relations"], "relations", set(summary["relations"]))
    counts = {k: v for k, v in summary.items() if k != "relations"}
    require_counts(counts, "similarity counts", set(counts))
    return link


@dataclass(frozen=True, slots=True)
class RunReport:
    project_id: str
    run_id: str
    config_schema_version: str
    config_sha256: str
    complete: bool
    training_enabled: bool
    counts: dict[str, int]
    splits: dict[str, int]
    reasons: dict[str, int]
    artifacts: dict
    schema_version: str = REPORT_SCHEMA_VERSION
    pipeline_name: str = PIPELINE_NAME
    pipeline_version: str = PIPELINE_VERSION
    extractor_name: str = EXTRACTOR_NAME
    extractor_version: str = EXTRACTOR_VERSION

    purpose_views: dict | None = None
    similarity: dict | None = None

    @property
    def base_schema(self):
        return self.similarity["base_schema"] if self.similarity else self.schema_version

    @property
    def manifest_schema(self):
        return GROUP_SCHEMA if self.base_schema == VIEW_SCHEMA else self.base_schema

    def _validate_identity(self) -> None:
        if self.schema_version == VIEW_SCHEMA:
            validate_links(self.purpose_views, self.training_enabled, self.counts["discovered"])
        elif self.purpose_views is not None:
            fail("INVALID_MANIFEST", "Purpose views require run report 1.3")
        if self.schema_version == REPORT_SCHEMA_VERSION:
            if (self.pipeline_name, self.pipeline_version) != (
                    PIPELINE_NAME, PIPELINE_VERSION):
                fail("INVALID_MANIFEST", "unexpected pipeline identity")
            if (self.extractor_name, self.extractor_version) != (
                    EXTRACTOR_NAME, EXTRACTOR_VERSION):
                fail("INVALID_MANIFEST", "unexpected extractor identity")
        elif self.schema_version in (MULTIFORMAT_REPORT_SCHEMA_VERSION, GROUP_SCHEMA, VIEW_SCHEMA):
            if (self.pipeline_name, self.pipeline_version) != (
                    DOCUMENT_PIPELINE_NAME, DOCUMENT_PIPELINE_VERSION):
                fail("INVALID_MANIFEST", "unexpected pipeline identity")
            if (self.extractor_name, self.extractor_version) not in DOCUMENT_EXTRACTORS:
                fail("INVALID_MANIFEST", "unexpected extractor identity")
        else:
            fail("ARTIFACT_TYPE_MISMATCH", "unsupported run report schema")

    def to_dict(self) -> dict:
        if self.schema_version == near.REPORT_SCHEMA:
            link = _similarity_link(self.similarity)
            base = replace(self, schema_version=link["base_schema"], similarity=None)
            return {**base.to_dict(), "schema_version": self.schema_version, "similarity": link}
        if self.similarity is not None:
            fail("INVALID_MANIFEST", "Similarity requires run report 1.4")
        self._validate_identity()
        return {
            "artifact_type": "run_report",
            **({"purpose_views": self.purpose_views} if self.purpose_views else {}),
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "run_id": self.run_id,
            "config_schema_version": self.config_schema_version,
            "config_sha256": self.config_sha256,
            "pipeline": {"name": self.pipeline_name, "version": self.pipeline_version},
            "extractor": {"name": self.extractor_name,
                          "version": self.extractor_version},
            "complete": self.complete,
            "views": {"document_ir": True, "training_corpus": self.training_enabled},
            "counts": {
                "discovered": self.counts["discovered"],
                "accepted": self.counts["accepted"],
                "not_assigned": self.counts["not_assigned"],
                "rejected": self.counts["rejected"],
                "error": self.counts["error"],
                "omitted": self.counts["omitted"],
                "alias": self.counts["alias"],
            },
            "splits": {
                "train": self.splits["train"],
                "validation": self.splits["validation"],
                "test": self.splits["test"],
                "unassigned": self.splits["unassigned"],
            },
            "reasons": dict(sorted(self.reasons.items())),
            "artifacts": {
                "document_ir_manifest": self.artifacts["document_ir_manifest"],
                "documents_report": self.artifacts["documents_report"],
                "diagnostics_report": self.artifacts["diagnostics_report"],
                "training_corpus_manifest": self.artifacts["training_corpus_manifest"],
            },
        }

    @classmethod
    def from_dict(cls, value: object) -> "RunReport":
        if type(value) is dict and value.get("schema_version") == near.REPORT_SCHEMA:
            data = dict(value)
            link = _similarity_link(data.pop("similarity", None))
            data["schema_version"] = link["base_schema"]
            return replace(cls.from_dict(data), schema_version=near.REPORT_SCHEMA, similarity=link)
        extended = isinstance(value, dict) and value.get("schema_version") == VIEW_SCHEMA
        data = require_mapping(value, "run report", {
            *(("purpose_views",) if extended else ()),
            "artifact_type", "schema_version", "project_id", "run_id",
            "config_schema_version", "config_sha256", "pipeline", "extractor",
            "complete", "views", "counts", "splits", "reasons", "artifacts",
        })
        if data["artifact_type"] != "run_report" or data["schema_version"] not in (
                REPORT_SCHEMA_VERSION, MULTIFORMAT_REPORT_SCHEMA_VERSION, GROUP_SCHEMA, VIEW_SCHEMA):
            fail("ARTIFACT_TYPE_MISMATCH", "unsupported run_report schema")
        schema_version = data["schema_version"]
        project_id, run_id = require_project_run(data, "run_report")
        config_schema = require_token(data["config_schema_version"], "config_schema_version")
        config_sha = require_hash(data["config_sha256"], "config_sha256")
        pipeline = require_pipeline_identity(data["pipeline"], "pipeline")
        extractor = require_pipeline_identity(data["extractor"], "extractor")
        if schema_version == REPORT_SCHEMA_VERSION:
            if pipeline != {"name": PIPELINE_NAME, "version": PIPELINE_VERSION}:
                fail("INVALID_MANIFEST", "unexpected pipeline identity")
            if extractor != {"name": EXTRACTOR_NAME, "version": EXTRACTOR_VERSION}:
                fail("INVALID_MANIFEST", "unexpected extractor identity")
        else:
            if pipeline != {"name": DOCUMENT_PIPELINE_NAME,
                            "version": DOCUMENT_PIPELINE_VERSION}:
                fail("INVALID_MANIFEST", "unexpected pipeline identity")
            if (extractor["name"], extractor["version"]) not in DOCUMENT_EXTRACTORS:
                fail("INVALID_MANIFEST", "unexpected extractor identity")
        if type(data["complete"]) is not bool:
            fail("INVALID_MANIFEST", "complete must be bool")
        views = require_mapping(data["views"], "views", {"document_ir", "training_corpus"})
        if views["document_ir"] is not True or type(views["training_corpus"]) is not bool:
            fail("INVALID_MANIFEST", "invalid views in run report")
        training_enabled = views["training_corpus"]
        counts = require_counts(data["counts"], "counts", COUNTER_KEYS)
        if counts["discovered"] != sum(counts[key] for key in STATUS_VALUES):
            fail("INVALID_MANIFEST", "report counts do not reconcile")
        splits = require_counts(data["splits"], "splits", SPLIT_KEYS)
        if sum(splits.values()) != counts["accepted"]:
            fail("INVALID_MANIFEST", "report splits do not match accepted records")
        if not training_enabled and (counts["accepted"] != 0 or any(splits.values())):
            fail("INVALID_MANIFEST", "disabled training view cannot contain accepted records")
        if type(data["reasons"]) is not dict:
            fail("INVALID_MANIFEST", "reasons must be an object")
        reasons = {}
        for key, item in data["reasons"].items():
            require_diagnostic_code(key, "reasons")
            if type(item) is not int or item < 1:
                fail("INVALID_MANIFEST", "reason counters must be positive")
            reasons[key] = item
        artifacts = _validate_artifacts(data["artifacts"], training_enabled)
        extra = (validate_links(data["purpose_views"], training_enabled, counts["discovered"])
                 if extended else None)
        return cls(project_id, run_id, config_schema, config_sha, data["complete"],
                   training_enabled, counts, splits, reasons, artifacts,
                   schema_version, pipeline["name"], pipeline["version"],
                   extractor["name"], extractor["version"], extra)


def load_run_report(path: str | Path) -> RunReport:
    return RunReport.from_dict(read_json_object(path))


def write_run_report(path: str | Path, report: RunReport) -> str:
    return write_json_atomic(path, report.to_dict())


def _file_hash(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            while chunk := stream.read(64 * 1024):
                digest.update(chunk)
    except OSError as exc:
        fail("INVALID_MANIFEST", f"cannot read artifact: {exc}")
    return digest.hexdigest()


def _check_artifact(run_dir: Path, ref: dict, field: str) -> Path:
    path = (run_dir / ref["path"]).resolve()
    if not path.is_relative_to(run_dir):
        fail("INVALID_MANIFEST", f"{field}.path escapes run directory")
    if not path.is_file():
        fail("INVALID_MANIFEST", f"{field} is missing")
    if _file_hash(path) != ref["file_sha256"]:
        fail("INVALID_MANIFEST", f"{field} digest differs")
    return path


def _verify_selection(entries, refs, storage_root, project_id, *, checked_keys=None):
    """Rebuild the run-local exact index, allowing historical runs without one."""
    from mason.data.selection import content_key
    from mason.data.sources import SnapshotStore

    if checked_keys is None:
        store = SnapshotStore(storage_root, project_id=project_id)
    selected = {}
    duplicates = []
    for row in entries:
        receipts = [d for d in row["diagnostics"]
                    if d["code"] in {"CONTENT_IDENTITY", "DUPLICATE_CONTENT"}]
        if not receipts:
            continue
        path = row["path"]
        if len(receipts) != 1 or path not in refs:
            fail("INVALID_MANIFEST", "Invalid content receipt")
        details = receipts[0]["details"]
        key = content_key(store.read(refs[path])) if checked_keys is None else checked_keys[path]
        if details.get("policy") != "plain-nfc-1" or details.get("content_sha256") != key:
            fail("INVALID_MANIFEST", "Content identity differs from snapshot")
        if receipts[0]["code"] == "CONTENT_IDENTITY":
            if row["status"] != "accepted" or key in selected:
                fail("INVALID_MANIFEST", "Invalid content representative")
            selected[key] = path
        else:
            if row["reason_code"] != "DUPLICATE_CONTENT":
                fail("INVALID_MANIFEST", "Invalid duplicate decision")
            duplicates.append((key, details.get("representative")))
    if selected or duplicates:
        if len(selected) != sum(row["status"] == "accepted" for row in entries):
            fail("INVALID_MANIFEST", "Missing selection receipt")
        if any(key not in selected or selected[key] != path for key, path in duplicates):
            fail("INVALID_MANIFEST", "Duplicate references another content group")


def verify_run(run_dir: str | Path, storage_root: str | Path) -> RunReport:
    """Verifica informe, manifiestos, snapshots, reportes y shards de un run."""
    base = Path(run_dir).resolve()
    report_path = base / RUN_REPORT_REL
    report = load_run_report(report_path)
    artifacts = report.artifacts
    doc_manifest_path = _check_artifact(base, artifacts["document_ir_manifest"],
                                        "document_ir_manifest")
    documents_path = _check_artifact(base, artifacts["documents_report"], "documents_report")
    diagnostics_path = _check_artifact(base, artifacts["diagnostics_report"],
                                       "diagnostics_report")
    from mason.data.selection import content_key

    entries = load_report_entries(documents_path)
    indexed = any(d["code"] == "INDEX_OCCURRENCE" for row in entries for d in row["diagnostics"])
    needed = {row["path"] for row in entries if indexed or any(
        d["code"] in {"CONTENT_IDENTITY", "DUPLICATE_CONTENT"} for d in row["diagnostics"])}
    keys = {}

    def inspect(path, document):
        if path in needed:
            keys[path] = content_key(document)

    doc_manifest = _verify_document_ir(doc_manifest_path, storage_root, inspect=inspect)
    if (doc_manifest.project_id, doc_manifest.run_id) != (report.project_id, report.run_id):
        fail("ARTIFACT_TYPE_MISMATCH", "document_ir manifest belongs to another run")
    if (doc_manifest.schema_version, doc_manifest.pipeline_name,
            doc_manifest.pipeline_version, doc_manifest.extractor_name,
            doc_manifest.extractor_version) != (
            report.manifest_schema, report.pipeline_name, report.pipeline_version,
            report.extractor_name, report.extractor_version):
        fail("INVALID_MANIFEST", "document_ir manifest identity differs from run report")
    if doc_manifest.config_sha256 != report.config_sha256:
        fail("INVALID_MANIFEST", "document_ir config digest differs from run")
    if doc_manifest.config_schema_version != report.config_schema_version:
        fail("INVALID_MANIFEST", "document_ir config schema differs from run")
    if doc_manifest.complete != report.complete:
        fail("INVALID_MANIFEST", "document_ir completion differs from run")
    diagnostics_rows = load_diagnostic_rows(diagnostics_path)
    if diagnostics_rows != diagnostic_rows(entries):
        fail("INVALID_MANIFEST", "diagnostics report differs from document entries")
    counts = {key: 0 for key in ("discovered", *STATUS_VALUES)}
    splits = {key: 0 for key in SPLIT_KEYS}
    reasons: dict[str, int] = {}
    for entry in entries:
        counts["discovered"] += 1
        counts[entry["status"]] += 1
        if entry["reason_code"] is not None:
            code = entry["reason_code"]
            reasons[code] = reasons.get(code, 0) + 1
        if entry["status"] == "accepted":
            key = "unassigned" if entry["split"] is None else entry["split"]
            splits[key] += 1
    if counts != report.counts:
        fail("INVALID_MANIFEST", "run counts differ from document entries")
    if splits != report.splits:
        fail("INVALID_MANIFEST", "run splits differ from document entries")
    if reasons != report.reasons:
        fail("INVALID_MANIFEST", "run reasons differ from document entries")
    partial_snapshots = sum(1 for item in doc_manifest.documents if item.snapshot.partial)
    if report.complete and (counts["error"] or partial_snapshots):
        fail("INVALID_MANIFEST", "run with errors or partial snapshots cannot be complete")
    manifest_by_path = {item.path: item.snapshot for item in doc_manifest.documents}
    snapshot_entries = {entry["path"]: entry for entry in entries
                        if entry["revision_id"] is not None}
    if set(manifest_by_path) != set(snapshot_entries):
        fail("INVALID_MANIFEST", "document_ir manifest and report cover different paths")
    for path, snapshot in manifest_by_path.items():
        entry = snapshot_entries[path]
        expected = (snapshot.source_id, snapshot.source_revision, snapshot.document_id,
                    snapshot.revision_id, snapshot.snapshot_sha256)
        actual = tuple(entry[name] for name in SNAPSHOT_FIELDS)
        if actual != expected:
            fail("INVALID_MANIFEST", "report entry differs from document_ir snapshot")
    _verify_selection(entries, manifest_by_path, storage_root, report.project_id, checked_keys=keys)
    if indexed:
        from mason.data.identity_index import _verify_occurrences
        from mason.data.sources import SnapshotStore
        _verify_occurrences(entries, manifest_by_path,
                            SnapshotStore(storage_root, project_id=report.project_id), keys)
    profile_paths = [entry for entry in entries
                     if entry["path"] in manifest_by_path and any(
                         diag.get("code", "").startswith("QUALITY_") and
                         "policy" in diag.get("details", {}).get("quality", {}).get(
                             "extraction_quality", {})
                         for diag in entry["diagnostics"])]
    if profile_paths:
        from mason.data.quality.metrics import measure_units
        from mason.data.quality.profiles import POLICY_VERSION
        from mason.data.quality.service import QualityReport
        from mason.data.sources import SnapshotStore
        profile_store = SnapshotStore(storage_root,
                                      project_id=doc_manifest.project_id)
        for entry in profile_paths:
            quality_diags = [diag for diag in entry["diagnostics"]
                             if diag.get("code", "").startswith("QUALITY_")]
            if len(quality_diags) != 1:
                fail("INVALID_MANIFEST", "profile run must have one quality report")
            diagnostic = quality_diags[0]
            value = diagnostic["details"]["quality"]
            quality = QualityReport.from_dict(value)
            extraction = value["extraction_quality"]
            if (quality.diagnostic_code != diagnostic["code"] or
                    extraction["policy"]["version"] != POLICY_VERSION or
                    extraction["policy"]["profile"] != quality.profile):
                fail("INVALID_MANIFEST", "quality policy identity differs")
            document = profile_store.read(manifest_by_path[entry["path"]])
            units = measure_units(document)
            if extraction["units"] != units:
                fail("INVALID_MANIFEST", "quality units differ from snapshot")
            language = extraction["language"]
            ids = {leaf.block_id for leaf in document.leaves()}
            if (language["coverage"]["total_blocks"] != len(ids) or
                    any(block["block_id"] not in ids
                        for block in language["blocks"])):
                fail("INVALID_MANIFEST", "language evidence differs from snapshot")
    element_paths = [entry["path"] for entry in entries
                     if entry["path"] in manifest_by_path and
                     any(diag.get("code") == "PDF_ELEMENTS"
                         for diag in entry["diagnostics"])]
    if element_paths:
        from mason.data.extractors.pdf_elements import validate_document_elements
        from mason.data.sources import SnapshotStore
        element_store = SnapshotStore(storage_root,
                                      project_id=doc_manifest.project_id)
        for path in element_paths:
            validate_document_elements(element_store.read(manifest_by_path[path]))
    repair_paths = [entry["path"] for entry in entries
                    if any(diag.get("code") == "PDF_STRUCTURAL_REPAIR"
                           for diag in entry["diagnostics"])
                    or (entry["inventory_state"] == "repair_pending"
                        and entry["path"] in manifest_by_path)]
    if repair_paths:
        from mason.data.extractors.pdf_repair import (
            validate_document_repair, validate_report_repair_diagnostics)
        from mason.data.sources import SnapshotStore
        repair_store = SnapshotStore(storage_root,
                                     project_id=doc_manifest.project_id)
        for path in repair_paths:
            entry = next(item for item in entries if item["path"] == path)
            snapshot = manifest_by_path.get(path)
            receipts = validate_report_repair_diagnostics(
                entry["diagnostics"],
                source_sha256=snapshot.source_sha256 if snapshot else None,
                require_status="repaired" if snapshot else None)
            if snapshot is None:
                continue
            document = repair_store.read(snapshot)
            validate_document_repair(document)
            snapshot_diags = [diag for diag in document.diagnostics
                              if diag.code == "PDF_STRUCTURAL_REPAIR"]
            if len(snapshot_diags) != 1:
                fail("INVALID_MANIFEST",
                     "repaired snapshot lacks repair diagnostic")
            snapshot_receipt = snapshot_diags[0].details.get("receipt")
            entry_receipt = receipts[0][0] if len(receipts) == 1 else None
            if (entry_receipt is None
                    or snapshot_receipt != entry_receipt):
                fail("INVALID_MANIFEST",
                     "report and snapshot repair receipts differ")
    accepted = {entry["revision_id"]: entry for entry in entries
                if entry["status"] == "accepted"}
    if len(accepted) != counts["accepted"]:
        fail("INVALID_MANIFEST", "duplicate accepted revision in report")
    if report.base_schema == GROUP_SCHEMA and not report.training_enabled:
        fail("INVALID_MANIFEST", "Partition evidence requires a training manifest")
    training = None
    if report.training_enabled:
        training_path = _check_artifact(base, artifacts["training_corpus_manifest"],
                                        "training_corpus_manifest")
        training = _verify_training(
            training_path, storage_root, accepted=accepted,
            verified_document=(doc_manifest_path, artifacts["document_ir_manifest"]["file_sha256"],
                               doc_manifest))
        if (training.project_id, training.run_id) != (report.project_id, report.run_id):
            fail("ARTIFACT_TYPE_MISMATCH", "training manifest belongs to another run")
        if (training.schema_version, training.pipeline_name,
                training.pipeline_version, training.extractor_name,
                training.extractor_version) != (
                doc_manifest.schema_version, doc_manifest.pipeline_name,
                doc_manifest.pipeline_version, doc_manifest.extractor_name,
                doc_manifest.extractor_version):
            fail("INVALID_MANIFEST", "training manifest identity differs from document_ir manifest")
        if training.config_sha256 != report.config_sha256:
            fail("INVALID_MANIFEST", "training config digest differs from run")
        if training.config_schema_version != report.config_schema_version:
            fail("INVALID_MANIFEST", "training config schema differs from run")
        if training.complete != report.complete:
            fail("INVALID_MANIFEST", "training completion differs from run")
        if (training.schema_version, training.pipeline_name,
                training.pipeline_version, training.extractor_name,
                training.extractor_version) != (
                report.manifest_schema, report.pipeline_name, report.pipeline_version,
                report.extractor_name, report.extractor_version):
            fail("INVALID_MANIFEST", "training manifest identity differs from run report")
        linked_doc = (training_path.parent / training.document_ir_manifest_path).resolve()
        if linked_doc != doc_manifest_path:
            fail("INVALID_MANIFEST", "training manifest links a different document_ir manifest")
        if training.splits != report.splits:
            fail("INVALID_MANIFEST", "training splits differ from run report")
        if training.to_dict()["counts"]["records"] != counts["accepted"]:
            fail("INVALID_MANIFEST", "training record count differs from accepted entries")
    if report.purpose_views:
        verify_views(base, report, doc_manifest, entries, storage_root, training)
    elif any(d["code"] == "VIEW_ELIGIBILITY" for row in entries for d in row["diagnostics"]):
        fail("INVALID_MANIFEST", "Purpose receipts without purpose manifests")
    partition = training.partition if training else (
        report.purpose_views["partition"] if report.purpose_views else None)
    grouped = partition and partition["evidence"].get("similarity")
    if report.similarity:
        from mason.data.sources import SnapshotStore
        from mason.contracts import canonical_sha256
        value = read_json_object(_check_artifact(base, report.similarity, "similarity"))
        if grouped:
            # Partition replay already recomputed every score from uncached snapshots.
            expected_digest = grouped["sha256"]
        else:
            engine = near.SimilarityPolicy.parse(value.get("policy"))
            if engine.mode != "report":
                fail("INVALID_MANIFEST", "Missing similarity partition evidence")
            refs = {ref.revision_id: ref for ref in manifest_by_path.values()}
            store = SnapshotStore(storage_root, project_id=report.project_id)
            expected_digest = canonical_sha256(near.analyze(refs, store, engine)[0])
        if (canonical_sha256(value) != expected_digest or
                value.get("summary") != report.similarity["summary"]):
            fail("INVALID_MANIFEST", "Similarity report differs from verified inputs")
    elif grouped:
        fail("INVALID_MANIFEST", "Missing similarity report")
    return report


def query_outcomes(run_dir, storage_root, *, stage=None, path=None, reason=None):
    """Filter verified outcomes without returning diagnostic text or metadata."""
    verify_run(run_dir, storage_root)
    for row in load_report_entries(Path(run_dir) / DOCUMENTS_REPORT_REL):
        if path is not None and path != row["path"]:
            continue
        if reason is not None and reason != row["reason_code"]:
            continue
        stages = sorted({d.get("stage", "unknown") for d in row["diagnostics"]
                         if row["reason_code"] is None or d["code"] == row["reason_code"]})
        if stage is not None and stage not in stages:
            continue
        yield {"path": row["path"], "status": row["status"], "reason": row["reason_code"],
               "stages": stages, "format": row["format"]}
