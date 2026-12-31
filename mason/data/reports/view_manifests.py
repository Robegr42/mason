"""Reference-only purpose views. Publication evidence never grants live access."""
from collections import Counter
from pathlib import Path

from mason.contracts import (PermissionPurpose, PermissionStatus, SourceRecord,
                             SourceStatus, canonical_sha256)
from mason.contracts.validation import require_hash
from mason.data.document import Diagnostic
from mason.data.privacy import withheld_purposes
from mason.data.sources import SnapshotRef, SnapshotStore
from mason.data.splits import replay
from .io import (fail, read_json_object, require_counts, require_mapping,
                 write_json_atomic)

REPORT_SCHEMA = "1.3"
PURPOSES = ("knowledge", "constitutional_sources")
POLICY = "local-complete-1"


def relative_path(purpose):
    if purpose not in PURPOSES:
        fail("ARTIFACT_TYPE_MISMATCH", "Expected a local document view")
    return f"artifacts/{purpose}/manifest.json"


def permitted(source, ref, purpose):
    return (isinstance(source, SourceRecord) and source.status is SourceStatus.ACCEPTED
            and (source.project_id, source.source_id, source.source_revision,
                 source.document_id, source.source_sha256) == (
                     ref.project_id, ref.source_id, ref.source_revision,
                     ref.document_id, ref.source_sha256)
            and source.derived_sha256 in (None, ref.derived_sha256)
            and any(p.purpose is PermissionPurpose(purpose) and p.status is PermissionStatus.ALLOWED
                    for p in source.permissions))


def complete(document):
    def valid(block):
        return (not block.partial
                and all((p.source_id, p.source_revision) ==
                        (document.revision.source_id, document.revision.source_revision)
                        for p in block.provenance)
                and (all(map(valid, block.children)) if block.children
                     else bool(block.text and block.text.strip())))
    return not document.partial and bool(document.blocks) and all(map(valid, document.blocks))


def _reason(row, purpose, allowed, usable, ambiguous, decision):
    if ambiguous:
        return "VIEW_AMBIGUOUS_SOURCE"
    if not allowed:
        return "VIEW_PERMISSION_DENIED"
    if purpose in withheld_purposes(row):
        return "VIEW_PRIVACY_WITHHELD"
    if not usable or not any(d["code"] == "QUALITY_ACCEPTED" for d in row["diagnostics"]):
        return "VIEW_REVIEW_REQUIRED"
    if purpose == "knowledge" and decision["exclusion"]:
        return decision["exclusion"]
    return None


def _ambiguous(refs):
    return {key for key, n in Counter((r.source_id, r.source_revision) for r in refs).items()
            if n > 1}


def assess(rows, entries, sources, purposes, store, partition):
    refs = {e.path: e.snapshot for e in entries}
    ambiguous = _ambiguous(refs.values())
    for row in rows:
        ref = refs.get(row["path"])
        if ref is None:
            continue
        source = sources[row["path"]]
        usable = complete(store.read(ref))
        allowed = sorted(p for p in purposes if permitted(source, ref, p))
        decision = partition["evidence"]["decisions"][ref.revision_id]
        reasons = {p: _reason(row, p, p in allowed, usable,
                              (ref.source_id, ref.source_revision) in ambiguous, decision)
                   for p in purposes}
        row["diagnostics"].append(Diagnostic(
            "VIEW_ELIGIBILITY", "Local purpose decisions", stage="selection",
            details={"source_record_sha256": canonical_sha256(source.to_dict()),
                     "allowed": allowed, "complete": usable, "reasons": reasons}).to_dict())


def _project(purpose, document, doc_hash, rows, partition, purposes, store=None):
    decisions = partition["evidence"]["decisions"]
    refs = {e.path: e.snapshot for e in document.documents}
    ambiguous = _ambiguous(refs.values())
    items = []
    for row in rows:
        ref = refs.get(row["path"])
        receipts = [d.get("details") for d in row["diagnostics"] if d["code"] == "VIEW_ELIGIBILITY"]
        if len(receipts) != int(ref is not None):
            fail("INVALID_MANIFEST", "Missing or unexpected purpose receipt")
        if not ref:
            continue
        receipt = require_mapping(receipts[0], "receipt", {
            "source_record_sha256", "allowed", "complete", "reasons"})
        digest = require_hash(receipt["source_record_sha256"], "source_record_sha256")
        allowed = receipt["allowed"]
        if (type(allowed) is not list or any(type(p) is not str or p not in purposes for p in allowed)
                or sorted(set(allowed)) != allowed or type(receipt["complete"]) is not bool
                or (store and complete(store.read(ref)) != receipt["complete"])):
            fail("INVALID_MANIFEST", "Invalid view coverage or permission evidence")
        reasons = require_mapping(receipt["reasons"], "reasons", set(purposes))
        decision = decisions[ref.revision_id]
        reason = _reason(row, purpose, purpose in allowed, receipt["complete"],
                         (ref.source_id, ref.source_revision) in ambiguous, decision)
        if reason != reasons[purpose]:
            fail("INVALID_MANIFEST", "Purpose decision differs from evidence")
        if reason is None:
            items.append({"snapshot": ref.to_dict(), "source_record_sha256": digest,
                          "split_group_id": decision["group"], "split": decision["split"],
                          "training_exclusion": decision["exclusion"]})
    items.sort(key=lambda item: item["snapshot"]["revision_id"])
    return {"artifact_type": purpose, "purpose": purpose, "schema_version": "1.0",
            "project_id": document.project_id, "run_id": document.run_id,
            "config_sha256": document.config_sha256, "policy": POLICY,
            "document_ir_manifest_sha256": doc_hash, "partition_sha256": partition["sha256"],
            "coverage": "complete_revisions", "local_only": True,
            "counts": {"included": len(items), "excluded": len(rows) - len(items)},
            "documents": items}


def publish(base, purposes, document, doc_hash, rows, partition, training_enabled):
    artifacts = {}
    for purpose in purposes:
        value = _project(purpose, document, doc_hash, rows, partition, purposes)
        path = relative_path(purpose)
        artifacts[purpose] = {"path": path, "file_sha256": write_json_atomic(base / path, value),
                              "counts": value["counts"]}
    return {"manifests": artifacts, "partition": None if training_enabled else partition}


def validate_links(value, training, total):
    value = require_mapping(value, "purpose_views", {"manifests", "partition"})
    links = value["manifests"]
    partition = value["partition"]
    if (type(links) is not dict or not links or set(links) - set(PURPOSES)
            or (training and partition is not None) or (not training and type(partition) is not dict)):
        fail("INVALID_MANIFEST", "Invalid purpose links")
    for purpose, item in links.items():
        require_mapping(item, "purpose link", {"path", "file_sha256", "counts"})
        require_hash(item["file_sha256"], "file_sha256")
        counts = require_counts(item["counts"], "view counts", {"included", "excluded"})
        if item["path"] != relative_path(purpose) or sum(counts.values()) != total:
            fail("INVALID_MANIFEST", "Invalid purpose path or counts")
    return value


def verify_views(base, report, document, rows, storage_root, training):
    from .run_report import _check_artifact

    links = report.purpose_views["manifests"]
    partition = training.partition if training else report.purpose_views["partition"]
    store = SnapshotStore(storage_root, project_id=report.project_id)
    if not training:
        refs = {e.snapshot.revision_id: e.snapshot for e in document.documents}
        if replay(partition, refs, store, storage_root, report.project_id):
            fail("INVALID_MANIFEST", "Training selection on a disabled view")
    if partition["sha256"] != document.partition_sha256:
        fail("INVALID_MANIFEST", "Invalid partition identity")
    for purpose, link in links.items():
        expected = _project(purpose, document, report.artifacts["document_ir_manifest"]["file_sha256"],
                            rows, partition, links, store)
        actual = load_view_manifest(_check_artifact(base, link, purpose),
                                    project_id=report.project_id, purpose=purpose)
        if canonical_sha256(actual) != canonical_sha256(expected) or link["counts"] != expected["counts"]:
            fail("INVALID_MANIFEST", "Purpose manifest differs from verified selection")


def load_view_manifest(path, *, project_id, purpose):
    """Parse references only. Use a reader for live authorization."""
    from mason.contracts.validation import require_id
    relative_path(purpose)
    data = read_json_object(Path(path))
    if data.get("project_id") != project_id or data.get("purpose") != purpose or data.get("artifact_type") != purpose:
        fail("ARTIFACT_TYPE_MISMATCH", "Wrong project or document purpose")
    require_mapping(data, "purpose manifest", {
        "artifact_type", "purpose", "schema_version", "project_id", "run_id",
        "config_sha256", "policy", "document_ir_manifest_sha256", "partition_sha256",
        "coverage", "local_only", "counts", "documents"})
    require_id(project_id, "project_id")
    require_id(data["run_id"], "run_id")
    for name in ("config_sha256", "document_ir_manifest_sha256", "partition_sha256"):
        require_hash(data[name], name)
    counts = require_counts(data["counts"], "view counts", {"included", "excluded"})
    if (data["schema_version"] != "1.0" or data["policy"] != POLICY or data["local_only"] is not True
            or data["coverage"] != "complete_revisions" or type(data["documents"]) is not list
            or len(data["documents"]) != counts["included"]):
        fail("INVALID_MANIFEST", "Invalid purpose policy or coverage")
    revisions, documents, sources = set(), set(), set()
    for item in data["documents"]:
        require_mapping(item, "view entry", {"snapshot", "source_record_sha256", "split",
                                             "split_group_id", "training_exclusion"})
        ref = SnapshotRef.from_dict(item["snapshot"])
        require_hash(item["source_record_sha256"], "source_record_sha256")
        require_hash(item["split_group_id"], "split_group_id")
        key = ref.source_id, ref.source_revision
        if (ref.project_id != project_id or ref.partial or ref.revision_id in revisions
                or ref.document_id in documents or key in sources
                or item["split"] not in ("train", "test", "validation", None)
                or item["training_exclusion"] not in (None, "PROTECTED_CONTENT",
                                                       "SPLIT_RESERVED", "SPLIT_COVERAGE_INCOMPLETE")
                or (purpose == "knowledge" and item["training_exclusion"])):
            fail("INVALID_MANIFEST", "Ambiguous or ineligible view reference")
        revisions.add(ref.revision_id)
        documents.add(ref.document_id)
        sources.add(key)
    return data
