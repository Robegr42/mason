"""Read one exact, explicitly authorized Mason data snapshot."""
from dataclasses import dataclass

from mason.contracts import ContractError, SourceRecord, SourceStatus
from mason.data.sources import SnapshotRef, SnapshotStore
from .bridge import Block, CuratedDocument, SourceError, _allowed, inventory


@dataclass(frozen=True, slots=True)
class SnapshotReader:
    store: SnapshotStore
    source: SourceRecord
    snapshot: SnapshotRef

    def get_document(self, project_id, document_id, revision_id):
        source, ref = self.source, self.snapshot
        if (project_id, document_id, revision_id) != (
                ref.project_id, ref.document_id, ref.revision_id):
            return None
        if (not _allowed(source) or source.status is not SourceStatus.ACCEPTED
                or source.project_id != project_id or self.store.project_id != project_id):
            raise SourceError("SOURCE_ACCESS_DENIED", "Explicit constitutional permission required")
        if ((source.source_id, source.source_revision, source.document_id, source.source_sha256)
                != (ref.source_id, ref.source_revision, ref.document_id, ref.source_sha256)
                or source.derived_sha256 not in (None, ref.derived_sha256)):
            raise SourceError("SOURCE_SPAN_MISMATCH", "Snapshot differs from registered source")
        try:
            document = self.store.read(ref)
        except ContractError as exc:
            raise SourceError(exc.code, "Snapshot verification failed") from exc

        def project(block):
            if any((p.source_id, p.source_revision) != (source.source_id, source.source_revision)
                   for p in block.provenance):
                raise SourceError("SOURCE_ACCESS_DENIED", "Additional provenance requires review")
            return Block(block.block_id, block.text, block.page, block.section,
                         block.locator, block.kind, tuple(map(project, block.children)),
                         block.partial)

        result = CuratedDocument(project_id, document.revision,
                                 tuple(map(project, document.blocks)), document.partial)
        if inventory(source, result).state != "complete":
            raise SourceError("PARTIAL_SOURCE", "Incomplete snapshot")
        return result


class ManifestReader:
    """Read complete revisions from one verified constitutional source view."""

    def __init__(self, run_dir, storage_root, report, project_id, resolve_source):
        from mason.data.views import _ViewAccess
        try:
            self._access = _ViewAccess(run_dir, storage_root, report, project_id,
                                       resolve_source, "constitutional_sources")
        except ContractError:
            raise SourceError("SOURCE_ACCESS_DENIED", "Constitutional view unavailable") from None

    def get_document(self, project_id, document_id, revision_id):
        try:
            source, ref, _, _ = self._access.lookup(project_id, document_id, revision_id)
        except ContractError:
            raise SourceError("SOURCE_ACCESS_DENIED", "Constitutional view unavailable") from None
        return SnapshotReader(self._access.store, source, ref).get_document(
            project_id, document_id, revision_id)
