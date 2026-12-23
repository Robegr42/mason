from __future__ import annotations

from mason.contracts import (
    DocumentRevision,
    EvidenceSpan,
    PermissionPurpose,
    PermissionStatus,
    SourcePermission,
    SourceRecord,
    SourceStatus,
    SpanCoverage,
    exact_text_sha256,
)

PROJECT_ID = "proj-mason-demo"
SOURCE_ID = "src-demo-1"
SOURCE_REVISION = "src-rev-1"
DOCUMENT_ID = "doc-demo-1"
DOC_REVISION_ID = "doc-rev-1"
EXCERPT = "La evidencia debe reconocerse."
SOURCE_SHA = exact_text_sha256("original synthetic document")
DERIVED_SHA = exact_text_sha256("derived synthetic DocumentIR")
CONFIG_SHA = exact_text_sha256("extractor config v1")


def make_source_permission(
    *,
    purpose: PermissionPurpose = PermissionPurpose.CONSTITUTIONAL_SOURCES,
    status: PermissionStatus = PermissionStatus.ALLOWED,
    allow_remote_processing: bool = False,
) -> SourcePermission:
    return SourcePermission(
        purpose=purpose,
        status=status,
        scope="project:demo",
        decided_at="2026-12-22T10:00:00Z",
        decided_by="actor-maintainer",
        allow_remote_processing=allow_remote_processing,
    )


def make_source_record() -> SourceRecord:
    return SourceRecord(
        project_id=PROJECT_ID,
        source_id=SOURCE_ID,
        source_revision=SOURCE_REVISION,
        source_type="text/markdown",
        source_sha256=SOURCE_SHA,
        document_id=DOCUMENT_ID,
        title="Documento sintético de demostración",
        author_or_entity="Equipo sintético",
        document_date="2026-01-15",
        sanitized_uri="https://example.invalid/demo.md",
        derived_sha256=DERIVED_SHA,
        language="es",
        scope="project:demo",
        license="CC0-1.0",
        permissions=(
            make_source_permission(),
            make_source_permission(
                purpose=PermissionPurpose.TRAINING,
                status=PermissionStatus.REVIEW_REQUIRED,
            ),
        ),
        status=SourceStatus.ACCEPTED,
        diagnostic_codes=("EXTRACTION_CLEAN",),
    )


def make_document_revision() -> DocumentRevision:
    return DocumentRevision(
        document_id=DOCUMENT_ID,
        revision_id=DOC_REVISION_ID,
        source_id=SOURCE_ID,
        source_revision=SOURCE_REVISION,
        source_sha256=SOURCE_SHA,
        derived_sha256=DERIVED_SHA,
        extractor_name="mason.text",
        extractor_version="1.0",
        ir_schema_version="1.0",
        config_sha256=CONFIG_SHA,
        run_id="run-001",
        parent_revision_id=None,
        storage_ref="cas://demo/doc-rev-1",
    )


def make_evidence_span(*, with_excerpt: bool = True) -> EvidenceSpan:
    if with_excerpt:
        return EvidenceSpan(
            span_id="span-honesty-1",
            source_id=SOURCE_ID,
            source_revision=SOURCE_REVISION,
            document_id=DOCUMENT_ID,
            revision_id=DOC_REVISION_ID,
            derived_sha256=DERIVED_SHA,
            block_id="block-001",
            offset_start=0,
            offset_end=len(EXCERPT),
            excerpt_sha256=exact_text_sha256(EXCERPT),
            excerpt=EXCERPT,
            coverage=SpanCoverage.FULL_BLOCK,
            page=2,
            section="Principios",
            locator="sec-2",
        )
    return EvidenceSpan(
        span_id="span-privacy-1",
        source_id=SOURCE_ID,
        source_revision=SOURCE_REVISION,
        document_id=DOCUMENT_ID,
        revision_id=DOC_REVISION_ID,
        derived_sha256=DERIVED_SHA,
        block_id="block-002",
        offset_start=12,
        offset_end=30,
        excerpt_sha256=exact_text_sha256("texto no incluido"),
        excerpt=None,
        coverage=SpanCoverage.UNKNOWN,
        page=None,
        section="Privacidad",
        locator=None,
    )
