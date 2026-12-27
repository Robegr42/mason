import unittest
from mason.contracts import SourceRecord, sha256_bytes, exact_text_sha256
from mason.data import PlaintextExtractor, Source, ExtractionState, Document


def source(raw):
    return Source(SourceRecord(project_id="p", source_id="s", source_revision="v1", source_type="text", source_sha256=sha256_bytes(raw), document_id="d"), raw)


class PlaintextTests(unittest.TestCase):
    def test_unicode_encodings_and_newlines(self):
        text = "Café 😀\r\nverso\r  código\n"
        for codec in ("utf-8", "utf-8-sig", "utf-16", "utf-32"):
            with self.subTest(codec=codec):
                result = PlaintextExtractor().extract(source(text.encode(codec)))
                self.assertEqual(result.state, ExtractionState.COMPLETE)
                self.assertEqual(result.document.blocks[0].text, text.replace("\r\n", "\n").replace("\r", "\n"))
                self.assertEqual(Document.from_snapshot(result.document.snapshot()), result.document)
                self.assertIn("NEWLINES_NORMALIZED", [d.code for d in result.diagnostics])

    def test_regional_requires_configuration(self):
        raw = "señor €".encode("cp1252")
        self.assertEqual(PlaintextExtractor().extract(source(raw)).state, ExtractionState.FAILED)
        self.assertEqual(PlaintextExtractor(regional_codec="cp1252").extract(source(raw)).document.blocks[0].text, "señor €")

    def test_errors_and_controls(self):
        for raw in (b"abc\x00def", b"abc\xff", b"\xff\xfea"):
            with self.subTest(raw=raw):
                self.assertEqual(PlaintextExtractor().extract(source(raw)).state, ExtractionState.FAILED)
        result = PlaintextExtractor().extract(source("texto �".encode()))
        self.assertIn("REPLACEMENT_CHARACTER", [x.code for x in result.diagnostics])

    def test_repair_is_opt_in_and_reported(self):
        raw = "cafÃ©".encode()
        original = PlaintextExtractor().extract(source(raw))
        repaired = PlaintextExtractor(repair_mojibake=True, repair_expected_sha256=exact_text_sha256("café")).extract(source(raw))
        self.assertEqual(original.document.blocks[0].text, "cafÃ©")
        self.assertEqual(repaired.document.blocks[0].text, "café")
        self.assertIn("MOJIBAKE_REPAIRED", [x.code for x in repaired.diagnostics])
        self.assertNotEqual(original.document.revision.revision_id, repaired.document.revision.revision_id)

    def test_dispatch_inventory(self):
        import tempfile
        from pathlib import Path
        from mason.data import ExtractorRegistry, InventoryRequest, inventory, dispatch
        raw = "Hola 😀 \u200f\n".encode()
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "x.txt").write_bytes(raw)
            entry = inventory(InventoryRequest(Path(directory)))[0]
            registry = ExtractorRegistry()
            registry.register(PlaintextExtractor())
            result = dispatch(entry, registry, "plaintext", source(raw))
            self.assertEqual(result.result.document.blocks[0].text, "Hola 😀 \u200f\n")

    def test_endian_without_bom_and_inventory(self):
        import tempfile
        from pathlib import Path
        from mason.data import ExtractorRegistry, InventoryRequest, inventory, dispatch
        text = "This is a sufficiently long line with café and emoji 😀.\n" * 4
        for codec in ("utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"):
            with self.subTest(codec=codec), tempfile.TemporaryDirectory() as directory:
                raw = text.encode(codec)
                Path(directory, "sample.txt").write_bytes(raw)
                entry = inventory(InventoryRequest(Path(directory)))[0]
                self.assertEqual(entry.state, "admissible")
                registry = ExtractorRegistry()
                registry.register(PlaintextExtractor())
                result = dispatch(entry, registry, "plaintext", source(raw)).result
                self.assertEqual(result.document.blocks[0].text, text)
                self.assertEqual(result.diagnostics[0].details["evidence"], "structural")

    def test_ambiguous_and_malformed_input(self):
        # Short BOM-less data has insufficient structural evidence.
        for raw in ("ab".encode("utf-16-le"), b"abc\x1b[31m", b"\xff\xfe\x00", b"\x00\x00\xfe\xff\x00"):
            with self.subTest(raw=raw):
                self.assertEqual(PlaintextExtractor().extract(source(raw)).state, ExtractionState.FAILED)
        mixed = b"A UTF8 caf\xc3\xa9 and CP1252 \xf1"
        result = PlaintextExtractor(regional_codec="cp1252").extract(source(mixed))
        self.assertEqual(result.diagnostics[0].code, "MIXED_ENCODING_SUSPECTED")
        invalid = PlaintextExtractor().extract(source(b"hello \xff"))
        self.assertEqual(invalid.diagnostics[0].details["offset"], 6)

    def test_size_replacement_and_policy(self):
        from mason.contracts import exact_text_sha256
        raw = b"0123456789"
        self.assertEqual(PlaintextExtractor(max_bytes=9).extract(source(raw)).diagnostics[0].code, "TEXT_SIZE_LIMIT")
        self.assertEqual(PlaintextExtractor(max_bytes=10).extract(source(raw)).state, ExtractionState.COMPLETE)
        self.assertEqual(PlaintextExtractor().extract(source("bad �".encode())).state, ExtractionState.PARTIAL)
        with self.assertRaises(ValueError):
            PlaintextExtractor(repair_mojibake=True)
        raw = "cafÃ©".encode()
        result = PlaintextExtractor(repair_mojibake=True, repair_expected_sha256=exact_text_sha256("incorrect")).extract(source(raw))
        self.assertEqual(result.document.blocks[0].text, "cafÃ©")
        self.assertIn("SUSPECT_ENCODING", [d.code for d in result.diagnostics])

    def test_unicode_span_and_revision_isolation(self):
        from mason.contracts import (EvidenceSpan, PermissionPurpose, PermissionStatus, SourcePermission,
                                     SpanCoverage, exact_text_sha256, ContractError)
        from mason.data import resolve_span
        from dataclasses import replace
        raw = "Verso\r\n  café 😀 \u200f\n  if x: print('Ã')\n".encode()
        src = source(raw)
        record = replace(src.record, permissions=(SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES, status=PermissionStatus.ALLOWED),))
        src = Source(record, raw)
        document = PlaintextExtractor().extract(src).document
        block = document.blocks[0]
        self.assertEqual(block.text, "Verso\n  café 😀 \u200f\n  if x: print('Ã')\n")
        start = block.text.index("café")
        excerpt = "café 😀"
        revision = document.revision
        span = EvidenceSpan(span_id="span", source_id="s", source_revision="v1", document_id="d", revision_id=revision.revision_id, derived_sha256=revision.derived_sha256, block_id=block.block_id, offset_start=start, offset_end=start + len(excerpt), excerpt_sha256=exact_text_sha256(excerpt), excerpt=excerpt, coverage=SpanCoverage.PARTIAL_BLOCK, locator=block.locator)
        self.assertEqual(resolve_span("p", record, document, span, PermissionPurpose.CONSTITUTIONAL_SOURCES), excerpt)
        other = PlaintextExtractor(max_bytes=100000).extract(src).document
        with self.assertRaises(ContractError):
            resolve_span("p", record, other, span, PermissionPurpose.CONSTITUTIONAL_SOURCES)

    def test_all_bom_byte_orders_and_invalid_tail(self):
        import codecs
        text = "Título 😀\n"
        encodings = ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
                     (codecs.BOM_UTF16_BE, "utf-16-be"), (codecs.BOM_UTF32_LE, "utf-32-le"),
                     (codecs.BOM_UTF32_BE, "utf-32-be"))
        for bom, codec in encodings:
            with self.subTest(codec=codec):
                result = PlaintextExtractor().extract(source(bom + text.encode(codec)))
                self.assertEqual(result.document.blocks[0].text, text)
                self.assertEqual(result.diagnostics[0].details["evidence"], "bom")
        raw = ("A" * 2100).encode("utf-16-le") + b"\x00"
        result = PlaintextExtractor().extract(source(raw))
        self.assertEqual(result.state, ExtractionState.FAILED)
        self.assertEqual(result.diagnostics[0].code, "DECODE_ERROR")

    def test_repair_leaves_valid_code_and_unicode_untouched(self):
        from mason.contracts import exact_text_sha256
        text = "def café():\n    return '😀 Ã'  # \u200e\n"
        result = PlaintextExtractor(repair_mojibake=True, repair_expected_sha256=exact_text_sha256("irrelevant")).extract(source(text.encode()))
        self.assertEqual(result.document.blocks[0].text, text)
        self.assertNotIn("MOJIBAKE_REPAIRED", [d.code for d in result.diagnostics])
