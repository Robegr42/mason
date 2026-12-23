"""Lectura documental explícita y verificación exacta de evidencias."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from mason.contracts import (DocumentRevision, EvidenceSpan, PermissionPurpose,
    PermissionStatus, SourceRecord, SourceStatus, SpanCoverage, canonical_sha256,
    exact_text_sha256, sha256_bytes)
from mason.constitution.persistence.ports import ConstitutionRepository, EntityBatch, RepositoryState


class SourceError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True, slots=True)
class Block:
    block_id: str
    text: str | None
    page: int | None = None
    section: str | None = None
    locator: str | None = None
    kind: str = "paragraph"
    children: tuple[Block, ...] = ()
    partial: bool = False

    def leaves(self) -> tuple[Block, ...]:
        if not self.children:
            return (self,)
        return tuple(leaf for child in self.children for leaf in child.leaves())


@dataclass(frozen=True, slots=True)
class CuratedDocument:
    project_id: str
    revision: DocumentRevision
    blocks: tuple[Block, ...]
    partial: bool = False

    def leaves(self) -> tuple[Block, ...]:
        return tuple(leaf for block in self.blocks for leaf in block.leaves())


class DocumentReader(Protocol):
    def get_document(self, project_id: str, document_id: str, revision_id: str) -> CuratedDocument | None: ...


@dataclass(frozen=True, slots=True)
class Inventory:
    state: str
    blocks: tuple[tuple[str, str, int | None, str | None], ...]
    diagnostics: tuple[str, ...]


def _allowed(source: SourceRecord) -> bool:
    return source.status not in (SourceStatus.REJECTED, SourceStatus.UNAVAILABLE, SourceStatus.REVIEW_REQUIRED) and any(
        p.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES and p.status is PermissionStatus.ALLOWED
        for p in source.permissions)


def inventory(source: SourceRecord, document: CuratedDocument) -> Inventory:
    leaves = document.leaves()
    def has_partial(block: Block) -> bool:
        return block.partial or any(has_partial(child) for child in block.children)
    authorized = _allowed(source)
    rows = tuple((b.block_id, "unauthorized" if not authorized else "no_text" if not b.text or not b.text.strip() else "partial" if b.partial else "complete", b.page, b.locator) for b in leaves)
    if not authorized:
        return Inventory("unauthorized", rows, ("SOURCE_ACCESS_DENIED",))
    if document.partial or any(has_partial(block) for block in document.blocks) or not rows or any(row[1] != "complete" for row in rows):
        return Inventory("partial", rows, ("PARTIAL_SOURCE",))
    return Inventory("complete", rows, ())


def ingest_text(source: SourceRecord, path: str | Path) -> CuratedDocument:
    if not _allowed(source):
        raise SourceError("SOURCE_ACCESS_DENIED", "constitutional use requires explicit permission")
    path = Path(path)
    if path.suffix.lower() not in (".txt", ".md", ".markdown"):
        raise SourceError("CURATION_ADAPTER_REQUIRED", "format requires a curation adapter")
    raw = path.read_bytes()
    if sha256_bytes(raw) != source.source_sha256:
        raise SourceError("SOURCE_SPAN_MISMATCH", "source bytes do not match recorded hash")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SourceError("INVALID_UTF8", "source is not UTF-8") from exc
    if source.document_id is None:
        raise SourceError("SOURCE_REVISION_UNAVAILABLE", "source has no document id")
    digest = exact_text_sha256(text)
    if source.derived_sha256 is not None and source.derived_sha256 != digest:
        raise SourceError("SOURCE_SPAN_MISMATCH", "derived hash differs")
    revision_id = "rev-" + canonical_sha256({"source_id": source.source_id, "source_revision": source.source_revision, "document_id": source.document_id, "digest": digest, "extractor": "utf8-v1"})
    rev = DocumentRevision(document_id=source.document_id, revision_id=revision_id, source_id=source.source_id, source_revision=source.source_revision, source_sha256=source.source_sha256, derived_sha256=digest, extractor_name="utf8", extractor_version="1.0")
    return CuratedDocument(source.project_id, rev, (Block("text", text or None, locator="utf8:0"),))


def register(repo: ConstitutionRepository, source: SourceRecord, document: CuratedDocument, *, expected_revision: int) -> RepositoryState:
    rev = document.revision
    if source.project_id != document.project_id or (source.source_id, source.source_revision, source.document_id, source.source_sha256) != (rev.source_id, rev.source_revision, rev.document_id, rev.source_sha256) or (source.derived_sha256 is not None and source.derived_sha256 != rev.derived_sha256):
        raise SourceError("SOURCE_SPAN_MISMATCH", "source and document revision differ")
    if not _allowed(source):
        raise SourceError("SOURCE_ACCESS_DENIED", "constitutional use requires explicit permission")
    return repo.commit(source.project_id, EntityBatch(sources=(source,), document_revisions=(rev,)), expected_revision=expected_revision)


def verify_span(repo: ConstitutionRepository, reader: DocumentReader, project_id: str, span: EvidenceSpan) -> str:
    # Repository lookup enforces project isolation and binds evidence to persisted metadata.
    try:
        source = repo.get_source(project_id, span.source_id, span.source_revision)
        revision = repo.get_document_revision(project_id, span.document_id, span.revision_id)
    except Exception as exc:
        from mason.constitution.persistence.errors import PersistenceError, PersistenceErrorCode
        if isinstance(exc, PersistenceError) and exc.code in (PersistenceErrorCode.ENTITY_NOT_FOUND, PersistenceErrorCode.PROJECT_NOT_FOUND):
            raise SourceError("SOURCE_REVISION_UNAVAILABLE", "source or revision is unavailable") from exc
        raise
    if not _allowed(source):
        raise SourceError("SOURCE_ACCESS_DENIED", "constitutional use is not authorized")
    # Any later change to permissions makes old evidence ineligible for new use.
    versions = repo.list_sources(project_id, source_id=source.source_id)
    if any(s.permissions != source.permissions for s in versions):
        raise SourceError("SOURCE_ACCESS_DENIED", "source permission history requires review")
    doc = reader.get_document(project_id, span.document_id, span.revision_id)
    if doc is None:
        raise SourceError("SOURCE_REVISION_UNAVAILABLE", "document text is unavailable")
    if doc.project_id != project_id or doc.revision != revision or (revision.source_id, revision.source_revision, revision.source_sha256, revision.document_id, revision.revision_id, revision.derived_sha256) != (source.source_id, source.source_revision, source.source_sha256, span.document_id, span.revision_id, span.derived_sha256) or (source.derived_sha256 is not None and source.derived_sha256 != revision.derived_sha256):
        raise SourceError("SOURCE_SPAN_MISMATCH", "revision identity or hash differs")
    if inventory(source, doc).state != "complete":
        raise SourceError("PARTIAL_SOURCE", "document is incomplete")
    if revision.extractor_name == "utf8" and (len(doc.blocks) != 1 or doc.blocks[0].children or doc.blocks[0].text is None or exact_text_sha256(doc.blocks[0].text) != revision.derived_sha256 or exact_text_sha256(doc.blocks[0].text) != revision.source_sha256):
        raise SourceError("SOURCE_SPAN_MISMATCH", "local text differs from the recorded bytes")
    blocks = [b for b in doc.leaves() if b.block_id == span.block_id]
    if len(blocks) != 1:
        raise SourceError("SOURCE_SPAN_MISMATCH", "block is missing or ambiguous")
    block = blocks[0]
    assert block.text is not None
    if span.offset_end > len(block.text):
        raise SourceError("SOURCE_SPAN_MISMATCH", "offset exceeds block")
    excerpt = block.text[span.offset_start:span.offset_end]
    if exact_text_sha256(excerpt) != span.excerpt_sha256 or (span.excerpt is not None and excerpt != span.excerpt) or (span.page is not None and span.page != block.page) or (span.section is not None and span.section != block.section) or (span.locator is not None and span.locator != block.locator) or (span.coverage is SpanCoverage.FULL_BLOCK and (span.offset_start != 0 or span.offset_end != len(block.text))):
        raise SourceError("SOURCE_SPAN_MISMATCH", "excerpt or location differs")
    return excerpt


def commit_span(repo: ConstitutionRepository, reader: DocumentReader, project_id: str, span: EvidenceSpan, *, expected_revision: int) -> RepositoryState:
    """Verify and persist with CAS so permission changes cannot race the write."""
    verify_span(repo, reader, project_id, span)
    return repo.commit(project_id, EntityBatch(evidence_spans=(span,)), expected_revision=expected_revision)
