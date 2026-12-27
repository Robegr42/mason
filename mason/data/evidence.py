"""Resolución de un span dentro de una revisión explícita y autorizada."""
from mason.contracts import (EvidenceSpan, PermissionPurpose, PermissionStatus, SourceRecord,
                             SourceStatus, SpanCoverage, exact_text_sha256)
from .document import Document, fail


def resolve_span(project_id: str, source: SourceRecord, document: Document | None,
                 span: EvidenceSpan, purpose: PermissionPurpose) -> str:
    if not isinstance(source, SourceRecord) or not isinstance(span, EvidenceSpan) or not isinstance(purpose, PermissionPurpose):
        fail("INVALID_INPUT", "invalid source, span or purpose")
    if source.project_id != project_id or source.status in (SourceStatus.REJECTED, SourceStatus.UNAVAILABLE, SourceStatus.REVIEW_REQUIRED) or not any(p.purpose is purpose and p.status is PermissionStatus.ALLOWED for p in source.permissions):
        fail("SOURCE_ACCESS_DENIED", "source use is not authorized")
    if document is None:
        fail("SOURCE_REVISION_UNAVAILABLE", "document revision unavailable")
    rev = document.revision
    if (document.project_id != project_id or
        (source.source_id, source.source_revision, source.document_id, source.source_sha256) != (rev.source_id, rev.source_revision, rev.document_id, rev.source_sha256) or
        (span.source_id, span.source_revision, span.document_id, span.revision_id, span.derived_sha256) != (rev.source_id, rev.source_revision, rev.document_id, rev.revision_id, rev.derived_sha256) or
        (source.derived_sha256 is not None and source.derived_sha256 != rev.derived_sha256)):
        fail("SOURCE_SPAN_MISMATCH", "source, revision or digest differs")
    def provenance_matches(block):
        return (all((p.source_id, p.source_revision) == (source.source_id, source.source_revision) for p in block.provenance)
                and all(provenance_matches(child) for child in block.children))
    if not all(provenance_matches(block) for block in document.blocks):
        fail("SOURCE_ACCESS_DENIED", "additional source provenance requires authorization")
    if document.partial:
        fail("PARTIAL_SOURCE", "document is incomplete")
    blocks = [b for b in document.leaves() if b.block_id == span.block_id]
    if len(blocks) != 1 or blocks[0].partial or blocks[0].text is None:
        fail("SOURCE_SPAN_MISMATCH", "block is unavailable or partial")
    b = blocks[0]
    if span.offset_end > len(b.text):
        fail("SOURCE_SPAN_MISMATCH", "offset exceeds block")
    excerpt = b.text[span.offset_start:span.offset_end]
    if (exact_text_sha256(excerpt) != span.excerpt_sha256 or
        (span.excerpt is not None and span.excerpt != excerpt) or
        (span.page is not None and span.page != b.page) or
        (span.section is not None and span.section != b.section) or
        (span.locator is not None and span.locator != b.locator) or
        (span.coverage is SpanCoverage.FULL_BLOCK and (span.offset_start != 0 or span.offset_end != len(b.text)))):
        fail("SOURCE_SPAN_MISMATCH", "excerpt or locator differs")
    return excerpt
