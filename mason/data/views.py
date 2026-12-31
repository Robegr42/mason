"""Local readers for trusted run reports with per-request source authorization."""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from mason.contracts import (ContractError, EvidenceSpan, PermissionPurpose, SourceRecord, SpanCoverage,
                             canonical_sha256, exact_text_sha256)
from .evidence import resolve_span
from .reports import RUN_REPORT_REL, RunReport, load_run_report
from .reports.run_report import _check_artifact
from .reports.view_manifests import complete, load_view_manifest, permitted
from .sources import SnapshotRef, SnapshotStore
from .splits import training_groups

SourceResolver = Callable[[str, str, str], SourceRecord | None]
MAX_CONTEXT = 4096


def _deny():
    raise ContractError("SOURCE_ACCESS_DENIED", "Current document access is unavailable")


class _ViewAccess:
    """Pin the verified run, never cache permission decisions or content."""

    def __init__(self, run_dir, storage_root, report: RunReport, project_id: str,
                 resolve_source: SourceResolver, purpose: str):
        if (report.project_id != project_id or not report.purpose_views
                or purpose not in report.purpose_views["manifests"] or not callable(resolve_source)):
            _deny()
        self.base = Path(run_dir).resolve()
        self.store = SnapshotStore(storage_root, project_id=project_id)
        self.purpose = purpose
        self.digest = canonical_sha256(report.to_dict())
        self.training_link = (dict(report.artifacts["training_corpus_manifest"])
                              if report.training_enabled else None)
        self.resolve = resolve_source

    def _lookup(self, project_id, document_id, revision_id):
        if project_id != self.store.project_id:
            _deny()
        report = load_run_report(self.base / RUN_REPORT_REL)
        if canonical_sha256(report.to_dict()) != self.digest:
            _deny()
        link = report.purpose_views["manifests"][self.purpose]
        view = load_view_manifest(_check_artifact(self.base, link, self.purpose),
                                  project_id=project_id, purpose=self.purpose)
        doc_link = report.artifacts["document_ir_manifest"]
        if (view["run_id"] != report.run_id or view["config_sha256"] != report.config_sha256
                or view["document_ir_manifest_sha256"] != doc_link["file_sha256"]
                or view["counts"] != link["counts"]):
            _deny()
        _check_artifact(self.base, doc_link, "document_ir_manifest")
        item = next((row for row in view["documents"]
                     if row["snapshot"]["document_id"] == document_id
                     and row["snapshot"]["revision_id"] == revision_id), None)
        if item is None:
            _deny()
        ref = SnapshotRef.from_dict(item["snapshot"])
        source = self.resolve(project_id, ref.source_id, ref.source_revision)
        if (not permitted(source, ref, self.purpose)
                or canonical_sha256(source.to_dict()) != item["source_record_sha256"]):
            _deny()
        return source, ref, item, report.run_id

    def lookup(self, project_id, document_id, revision_id):
        try:
            return self._lookup(project_id, document_id, revision_id)
        except Exception:
            # Resolver failures and untrusted parse errors may contain private data.
            pass
        _deny()


@dataclass(frozen=True, slots=True)
class Context:
    project_id: str
    run_id: str
    split_group_id: str
    split: str | None
    span: EvidenceSpan
    text: str


@dataclass(frozen=True, slots=True)
class Lineage:
    groups: tuple[str, ...]
    splits: frozenset[str | None]


class KnowledgeReader:
    def __init__(self, run_dir, storage_root, report: RunReport, project_id: str,
                 resolve_source: SourceResolver):
        self._access = _ViewAccess(run_dir, storage_root, report, project_id,
                                   resolve_source, "knowledge")

    def _document(self, document_id, revision_id):
        access = self._access
        source, ref, item, run = access.lookup(access.store.project_id, document_id, revision_id)
        try:
            doc = access.store.read(ref)
        except ContractError:
            raise ContractError("SOURCE_REVISION_UNAVAILABLE", "Snapshot verification failed") from None
        if not complete(doc):
            _deny()
        return source, ref, item, run, doc

    def blocks(self, document_id, revision_id):
        """List exact leaf identifiers and lengths, without returning full text."""
        *_, doc = self._document(document_id, revision_id)
        return tuple((leaf.block_id, len(leaf.text)) for leaf in doc.leaves())

    def read(self, document_id, revision_id, block_id, start, end):
        if (type(start) is not int or type(end) is not int or start < 0
                or not 0 < end - start <= MAX_CONTEXT):
            raise ContractError("INVALID_OFFSET", "Invalid knowledge context interval")
        source, ref, item, run, doc = self._document(document_id, revision_id)
        block = next((b for b in doc.leaves() if b.block_id == block_id), None)
        if block is None or end > len(block.text):
            raise ContractError("SOURCE_SPAN_MISMATCH", "Context outside the selected leaf")
        digest = exact_text_sha256(block.text[start:end])
        full = start == 0 and end == len(block.text)
        span = EvidenceSpan(
            span_id="ctx-" + canonical_sha256([ref.snapshot_sha256, block_id, start, end]),
            source_id=ref.source_id, source_revision=ref.source_revision,
            document_id=document_id, revision_id=revision_id, derived_sha256=ref.derived_sha256,
            block_id=block_id, offset_start=start, offset_end=end, excerpt_sha256=digest,
            page=block.page, section=block.section, locator=block.locator,
            coverage=SpanCoverage.FULL_BLOCK if full else SpanCoverage.PARTIAL_BLOCK)
        excerpt = resolve_span(ref.project_id, source, doc, span, PermissionPurpose.KNOWLEDGE)
        return Context(ref.project_id, run, item["split_group_id"], item["split"], span, excerpt)

    def lineage(self, contexts, *, for_training=False):
        """Revalidate all supplied parents, preserving mixed and unassigned splits."""
        if type(for_training) is not bool:
            _deny()
        groups, splits, revisions = set(), set(), set()
        for context in contexts:
            if not isinstance(context, Context):
                _deny()
            s = context.span
            if context != self.read(s.document_id, s.revision_id, s.block_id,
                                    s.offset_start, s.offset_end):
                _deny()
            if for_training:
                source, ref, _, _ = self._access.lookup(context.project_id, s.document_id, s.revision_id)
                if context.split != "train" or not permitted(source, ref, "training"):
                    _deny()
            groups.add(context.split_group_id)
            splits.add(context.split)
            revisions.add(s.revision_id)
        if not groups:
            _deny()
        result = Lineage(tuple(sorted(groups)), frozenset(splits))
        if for_training:
            if self._access.training_link is None:
                _deny()
            _check_artifact(self._access.base, self._access.training_link, "training_corpus_manifest")
            verified = training_groups(self._access.base, self._access.store.storage_root, revisions)
            if result.groups != verified:
                _deny()
        return result
