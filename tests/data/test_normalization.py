from dataclasses import replace
import json
import unittest

from mason.contracts import (ContractError, DocumentRevision, EvidenceSpan,
                             PermissionPurpose, PermissionStatus,
                             SourcePermission, SourceRecord, SpanCoverage,
                             canonical_sha256, exact_text_sha256, sha256_bytes)
from mason.data import (Block, Diagnostic, Document, PlaintextExtractor,
                        Provenance, Severity, Source, normalize_document,
                        profile_for_kind, resolve_span, stable_block_id)
from mason.data.document import derived_digest


def _document(text, *, kind, document_id="doc", diagnostics=()):
    locator = "text:0"
    block_id = stable_block_id(document_id, locator)
    provenance = Provenance("s1", "v1", locator, extractor="test",
                            extractor_version="1.0")
    block = Block(block_id, kind, text, (provenance,), locator=locator)
    blocks = (block,)
    digest = derived_digest(blocks)
    revision_id = "r-" + canonical_sha256({
        "document_id": document_id, "derived": digest, "kind": kind,
    })
    revision = DocumentRevision(
        document_id=document_id,
        revision_id=revision_id,
        source_id="s1",
        source_revision="v1",
        source_sha256="a" * 64,
        derived_sha256=digest,
        extractor_name="test",
        extractor_version="1.0",
        ir_schema_version="1.1",
    )
    return Document("p", revision, blocks, tuple(diagnostics))


class NormalizationTests(unittest.TestCase):
    def test_prose_rules_preserve_content_and_are_idempotent(self):
        for prose_kind in ("paragraph", "heading", "title", "prose",
                           "list_item", "quote", "caption", "footnote"):
            self.assertEqual(profile_for_kind(prose_kind),
                             ("prose", "prose-rules"))
        text = ("Cafe\u0301  con\tcontrol\x00\x7f secreto  \n"
                "  l\u00ednea\n\U0001f642\u200d\U0001f469 y "
                "\u200fRTL\u200c\u200d \u0639\u0631\u0628\u064a\u0629 "
                "\u65e5\u672c\u8a9e\n")
        original = _document(text, kind="paragraph", diagnostics=(
            Diagnostic("EXISTING", "Existing diagnostic", Severity.INFO),
        ))
        result = normalize_document(original)
        self.assertTrue(result.report.changed)
        expected = ("Caf\u00e9 con\tcontrol secreto\n"
                    "  l\u00ednea\n\U0001f642\u200d\U0001f469 y "
                    "\u200fRTL\u200c\u200d \u0639\u0631\u0628\u064a\u0629 "
                    "\u65e5\u672c\u8a9e\n")
        derived = result.document
        self.assertEqual(derived.blocks[0].text, expected)
        self.assertEqual(original.blocks[0].text, text)
        self.assertEqual(derived.blocks[0].block_id, original.blocks[0].block_id)
        self.assertEqual(derived.blocks[0].provenance,
                         original.blocks[0].provenance)
        self.assertIn("\U0001f642\u200d\U0001f469", derived.blocks[0].text)
        self.assertIn("\u200fRTL\u200c\u200d", derived.blocks[0].text)
        self.assertIn("\u65e5\u672c\u8a9e", derived.blocks[0].text)

        rules = [(change.rule, change.rule_version, change.reason)
                 for change in result.report.changes]
        self.assertEqual([rule for rule, _, _ in rules], [
            "control-cleanup", "unicode-nfc", "collapse-space-runs",
            "trim-trailing-whitespace",
        ])
        self.assertTrue(all(version == "1.0" for _, version, _ in rules))
        self.assertEqual(result.report.input_revision_id,
                         original.revision.revision_id)
        self.assertEqual(result.report.parent_revision_id,
                         original.revision.revision_id)
        self.assertEqual(result.report.output_revision_id,
                         derived.revision.revision_id)
        self.assertEqual(derived.revision.parent_revision_id,
                         original.revision.revision_id)
        self.assertEqual(derived.revision.extractor_name, "normalization")
        self.assertEqual(derived.revision.derived_sha256,
                         derived_digest(derived.blocks))
        self.assertNotEqual(derived.revision.derived_sha256,
                            original.revision.derived_sha256)
        self.assertEqual(len(derived.revision.config_sha256), 64)
        self.assertIn("NORMALIZATION_APPLIED",
                      [item.code for item in derived.diagnostics])
        self.assertIn("EXISTING", [item.code for item in derived.diagnostics])
        self.assertEqual(Document.from_snapshot(derived.snapshot()), derived)
        self.assertEqual(Document.from_snapshot(original.snapshot()), original)

        report_text = json.dumps(result.report.to_dict(),
                                 ensure_ascii=False)
        self.assertNotIn("secreto", report_text)
        self.assertNotIn("Caf\u00e9", report_text)
        self.assertEqual(
            type(result.report).from_dict(result.report.to_dict()),
            result.report,
        )

        second = normalize_document(derived)
        self.assertFalse(second.report.changed)
        self.assertIs(second.document, derived)
        self.assertEqual(second.report.input_revision_id,
                         derived.revision.revision_id)
        self.assertEqual(second.report.output_revision_id,
                         derived.revision.revision_id)
        self.assertIsNone(second.report.parent_revision_id)
        self.assertEqual(second.report.changes, ())
        self.assertEqual(normalize_document(original).document.revision.revision_id,
                         derived.revision.revision_id)

    def test_identical_text_does_not_create_derived_revision(self):
        original = _document("Texto ya NFC \uf8ff\n", kind="paragraph")
        result = normalize_document(original)
        self.assertFalse(result.report.changed)
        self.assertIs(result.document, original)
        self.assertEqual(result.report.output_revision_id,
                         original.revision.revision_id)
        self.assertIsNone(result.report.parent_revision_id)
        self.assertEqual(result.report.changes, ())
        self.assertTrue(result.report.block_profiles)
        self.assertEqual(result.report.block_profiles[0].profile, "prose")

    def test_protected_and_unknown_kinds_are_not_rewritten(self):
        for kind in ("text", "code", "math", "equation", "table", "verse",
                     "unknown", "custom-kind"):
            with self.subTest(kind=kind):
                text = "Cafe\u0301  con\tcontrol\x00  \n    indent\n"
                original = _document(text, kind=kind)
                result = normalize_document(original)
                self.assertFalse(result.report.changed)
                self.assertIs(result.document, original)
                self.assertEqual(result.document.blocks[0].text, text)
                self.assertEqual(result.report.changes, ())
                self.assertEqual(result.report.block_profiles[0].profile,
                                 "protected")
                self.assertEqual(result.report.block_profiles[0].reason,
                                 "protected-block-kind")

    def test_txt_extractor_generic_block_preserves_code_and_verse(self):
        raw = "x =  1\npoema  con pausa\n".encode("utf-8")
        record = SourceRecord(
            project_id="p", source_id="s", source_revision="v1",
            source_type="text", source_sha256=sha256_bytes(raw),
            document_id="d",
        )
        document = PlaintextExtractor().extract(Source(record, raw)).document
        self.assertEqual(document.blocks[0].kind, "text")
        self.assertEqual(profile_for_kind("text"),
                         ("protected", "protected-block-kind"))
        result = normalize_document(document)
        self.assertFalse(result.report.changed)
        self.assertIs(result.document, document)
        self.assertEqual(result.document.blocks[0].text,
                         "x =  1\npoema  con pausa\n")
        self.assertEqual(result.report.block_profiles[0].profile, "protected")

    def test_partial_document_abstains_without_derived_revision(self):
        raw = "Roto \ufffd con Cafe\u0301\n".encode("utf-8")
        record = SourceRecord(
            project_id="p", source_id="s", source_revision="v1",
            source_type="text", source_sha256=sha256_bytes(raw),
            document_id="d",
        )
        document = PlaintextExtractor().extract(Source(record, raw)).document
        result = normalize_document(document)
        self.assertFalse(result.report.changed)
        self.assertTrue(result.report.document_partial)
        self.assertIs(result.document, document)
        self.assertEqual(result.report.changes, ())
        self.assertTrue(all(item.profile == "abstained"
                            for item in result.report.block_profiles))
        self.assertTrue(all(item.reason == "document-partial"
                            for item in result.report.block_profiles))

    def test_old_span_does_not_resolve_against_derived_revision(self):
        raw = "Cafe\u0301\n".encode("utf-8")
        record = SourceRecord(
            project_id="p", source_id="s", source_revision="v1",
            source_type="text", source_sha256=sha256_bytes(raw),
            document_id="d",
            permissions=(SourcePermission(
                purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                status=PermissionStatus.ALLOWED,
            ),),
        )
        document = PlaintextExtractor().extract(Source(record, raw)).document
        typed_block = replace(document.blocks[0], kind="paragraph")
        typed_blocks = (typed_block,)
        typed_digest = derived_digest(typed_blocks)
        typed_revision = replace(
            document.revision,
            revision_id="r-" + canonical_sha256({
                "document_id": record.document_id,
                "derived_sha256": typed_digest,
                "source_sha256": record.source_sha256,
            }),
            derived_sha256=typed_digest,
        )
        document = replace(document, revision=typed_revision,
                           blocks=typed_blocks)
        block = document.blocks[0]
        excerpt = "Cafe\u0301"
        span = EvidenceSpan(
            span_id="span", source_id="s", source_revision="v1",
            document_id="d", revision_id=document.revision.revision_id,
            derived_sha256=document.revision.derived_sha256,
            block_id=block.block_id, offset_start=0, offset_end=len(excerpt),
            excerpt_sha256=exact_text_sha256(excerpt), excerpt=excerpt,
            coverage=SpanCoverage.PARTIAL_BLOCK, locator=block.locator,
        )
        self.assertEqual(
            resolve_span("p", record, document, span,
                         PermissionPurpose.CONSTITUTIONAL_SOURCES),
            excerpt,
        )
        derived = normalize_document(document).document
        self.assertEqual(derived.blocks[0].text, "Caf\u00e9\n")
        with self.assertRaises(ContractError):
            resolve_span("p", record, derived, span,
                         PermissionPurpose.CONSTITUTIONAL_SOURCES)


if __name__ == "__main__":
    unittest.main()
