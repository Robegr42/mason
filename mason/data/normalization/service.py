"""Normalización conservadora de DocumentIR con revisión derivada trazable."""
from __future__ import annotations

from dataclasses import replace

from mason.contracts import (ContractError, DocumentRevision,
                             canonical_sha256)
from mason.data.document import (Block, Diagnostic, Document, Severity,
                                 derived_digest)
from mason.data.normalization.report import (
    NORMALIZATION_REPORT_SCHEMA_VERSION,
    NormalizationBlockProfile,
    NormalizationChange,
    NormalizationReport,
    NormalizationResult,
)
from mason.data.normalization.rules import (
    CONSERVATIVE_PROFILE,
    NORMALIZATION_VERSION,
    apply_prose_rules,
    profile_for_kind,
    rules_digest,
    validate_profile,
)


def _fail(code: str, message: str) -> None:
    raise ContractError(code, message)


def _block_profiles_for_partial(document: Document) -> tuple[NormalizationBlockProfile, ...]:
    return tuple(
        NormalizationBlockProfile(
            block_id=leaf.block_id,
            block_kind=leaf.kind,
            profile="abstained",
            reason="document-partial",
        )
        for leaf in document.leaves()
    )


def normalize_document(
    document: Document,
    *,
    profile: str = CONSERVATIVE_PROFILE,
) -> NormalizationResult:
    """Aplica reglas por bloque y devuelve el documento y su reporte.

    No escribe snapshots ni modifica el documento de entrada. Un documento
    parcial o un bloque protegido se abstiene sin crear revisión. Si no hay
    cambios de texto no se fabrica una revisión derivada.
    """
    if not isinstance(document, Document):
        _fail("INVALID_DOCUMENT", "expected Document")
    validate_profile(profile)
    digest = rules_digest(profile)
    parent_revision = document.revision

    if document.partial:
        report = NormalizationReport(
            schema_version=NORMALIZATION_REPORT_SCHEMA_VERSION,
            profile=profile,
            rules_sha256=digest,
            changed=False,
            document_partial=True,
            input_revision_id=parent_revision.revision_id,
            output_revision_id=parent_revision.revision_id,
            parent_revision_id=None,
            changes=(),
            block_profiles=_block_profiles_for_partial(document),
        )
        return NormalizationResult(document, report)

    changes: list[NormalizationChange] = []
    profiles: list[NormalizationBlockProfile] = []

    def transform(block: Block) -> Block:
        if block.children:
            new_children = tuple(transform(child) for child in block.children)
            if any(new is not old for new, old in zip(new_children, block.children)):
                return replace(block, children=new_children)
            return block
        if block.text is None:
            profiles.append(NormalizationBlockProfile(
                block.block_id, block.kind, "abstained", "missing-text"))
            return block
        kind_profile, reason = profile_for_kind(block.kind)
        profiles.append(NormalizationBlockProfile(
            block.block_id, block.kind, kind_profile, reason))
        if kind_profile != "prose":
            return block
        new_text, block_changes = apply_prose_rules(
            block.text, block_id=block.block_id, block_kind=block.kind)
        changes.extend(block_changes)
        if new_text == block.text:
            return block
        return replace(block, text=new_text)

    new_blocks = tuple(transform(block) for block in document.blocks)
    if not changes:
        report = NormalizationReport(
            schema_version=NORMALIZATION_REPORT_SCHEMA_VERSION,
            profile=profile,
            rules_sha256=digest,
            changed=False,
            document_partial=False,
            input_revision_id=parent_revision.revision_id,
            output_revision_id=parent_revision.revision_id,
            parent_revision_id=None,
            changes=(),
            block_profiles=tuple(profiles),
        )
        return NormalizationResult(document, report)

    new_derived = derived_digest(new_blocks)
    normalization_config = {
        "profile": profile,
        "rules_sha256": digest,
        "parent_config_sha256": parent_revision.config_sha256,
        "parent_revision_id": parent_revision.revision_id,
    }
    config_sha256 = canonical_sha256(normalization_config)
    revision_id = "r-" + canonical_sha256({
        "project_id": document.project_id,
        "document_id": parent_revision.document_id,
        "parent_revision_id": parent_revision.revision_id,
        "source_id": parent_revision.source_id,
        "source_revision": parent_revision.source_revision,
        "source_sha256": parent_revision.source_sha256,
        "derived_sha256": new_derived,
        "extractor_name": "normalization",
        "extractor_version": NORMALIZATION_VERSION,
        "config_sha256": config_sha256,
    })
    new_revision = DocumentRevision(
        document_id=parent_revision.document_id,
        revision_id=revision_id,
        source_id=parent_revision.source_id,
        source_revision=parent_revision.source_revision,
        source_sha256=parent_revision.source_sha256,
        derived_sha256=new_derived,
        extractor_name="normalization",
        extractor_version=NORMALIZATION_VERSION,
        ir_schema_version="1.1",
        config_sha256=config_sha256,
        run_id=parent_revision.run_id,
        parent_revision_id=parent_revision.revision_id,
    )
    diagnostic = Diagnostic(
        "NORMALIZATION_APPLIED",
        "Conservative block normalization produced a derived revision",
        Severity.INFO,
        "normalize",
        details={
            "profile": profile,
            "rules_sha256": digest,
            "parent_revision_id": parent_revision.revision_id,
            "derived_revision_id": revision_id,
            "changes": [change.to_dict() for change in changes],
        },
    )
    derived = Document(
        document.project_id,
        new_revision,
        new_blocks,
        document.diagnostics + (diagnostic,),
        partial=False,
    )
    report = NormalizationReport(
        schema_version=NORMALIZATION_REPORT_SCHEMA_VERSION,
        profile=profile,
        rules_sha256=digest,
        changed=True,
        document_partial=False,
        input_revision_id=parent_revision.revision_id,
        output_revision_id=revision_id,
        parent_revision_id=parent_revision.revision_id,
        changes=tuple(changes),
        block_profiles=tuple(profiles),
    )
    return NormalizationResult(derived, report)
