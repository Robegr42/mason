"""Synthetic deterministic PDF character recovery tests (CORPUS-15)."""
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mason.contracts import ContractError
from mason.data import (Document, SnapshotStore, SplitAssignment,
                        load_config_yaml, load_report_entries, run_pipeline,
                        verify_run)
from mason.data.config import PdfExtractionConfig
from mason.data.document import ExtractionState
from mason.data.extractors.pdf import PdfExtractor
from mason.data.extractors.pdf_backends import PageAttempt
from mason.data.extractors.pdf_characters import CharacterInspector
from mason.data.extractors.pdf_recovery import (PDFCharacterResolver,
                                                RecoveryCandidate)
from pypdf import PdfReader
from pypdf._page import PageObject

from tests.data.test_pdf import (build_pdf, make_record, make_source,
                                 training_permission, _config_yaml,
                                 _text_content)
from tests.data.test_pdf_characters import _stream, _to_unicode


def _add_font(add, spec: dict) -> int:
    base = spec.get("base_font", b"/TestFont")
    to_unicode = spec.get("to_unicode")
    tu_num = add(_stream(to_unicode)) if to_unicode is not None else None
    tu_part = (b" /ToUnicode " + str(tu_num).encode("ascii") + b" 0 R"
               if tu_num is not None else b"")
    if spec.get("kind") == "type0":
        encoding = spec.get("encoding", "/Identity-H")
        if encoding is None:
            enc_part = b""
        elif isinstance(encoding, bytes):
            enc_num = add(_stream(encoding))
            enc_part = b" /Encoding " + str(enc_num).encode("ascii") + b" 0 R"
        else:
            enc_part = b" /Encoding " + encoding.encode("ascii")
        descriptor_part = b""
        if spec.get("descriptor", True):
            file_part = b""
            if spec.get("font_file") is not None:
                file_num = add(_stream(spec["font_file"]))
                key = spec.get("font_file_key", b"/FontFile2")
                file_part = (b" " + key + b" "
                             + str(file_num).encode("ascii") + b" 0 R")
            desc_num = add(
                b"<< /Type /FontDescriptor /FontName " + base
                + b" /Flags 4 /FontBBox [0 0 1000 1000] /ItalicAngle 0 "
                b"/Ascent 800 /Descent -200 /CapHeight 700 /StemV 80"
                + file_part + b" >>"
            )
            descriptor_part = (b" /FontDescriptor "
                               + str(desc_num).encode("ascii") + b" 0 R")
        cid_system = spec.get(
            "cid_system_info",
            b"<< /Registry (Adobe) /Ordering (Identity) /Supplement 0 >>",
        )
        if spec.get("cid_to_gid_data") is not None:
            cid_num = add(_stream(spec["cid_to_gid_data"]))
            cid_part = (b" /CIDToGIDMap "
                        + str(cid_num).encode("ascii") + b" 0 R")
        elif "cid_to_gid_map" in spec and spec["cid_to_gid_map"] is None:
            cid_part = b""
        else:
            cid_part = (b" /CIDToGIDMap "
                        + spec.get("cid_to_gid_map", b"/Identity"))
        descendant = add(
            b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont " + base
            + b" /CIDSystemInfo " + cid_system
            + cid_part
            + descriptor_part + b" /DW 1000 >>"
        )
        return add(
            b"<< /Type /Font /Subtype /Type0 /BaseFont " + base
            + enc_part + b" /DescendantFonts ["
            + str(descendant).encode("ascii") + b" 0 R]" + tu_part + b" >>"
        )
    encoding = spec.get("encoding", "/WinAnsiEncoding")
    if encoding is None:
        enc_part = b""
    elif isinstance(encoding, bytes):
        enc_part = b" /Encoding " + encoding
    else:
        enc_part = b" /Encoding " + encoding.encode("ascii")
    subtype = spec.get("subtype", b"/Type1")
    return add(
        b"<< /Type /Font /Subtype " + subtype + b" /BaseFont " + base
        + enc_part + tu_part + b" >>"
    )


def build_recovery_pdf(pages) -> bytes:
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_num = add(b"")
    pages_num = add(b"")
    page_nums: list[int] = []
    for page in pages:
        font_parts = []
        for name, spec in page.get("fonts", {}).items():
            font_num = _add_font(add, spec)
            font_parts.append(b"/" + name.encode("ascii") + b" "
                              + str(font_num).encode("ascii") + b" 0 R")
        content = page.get("content")
        content_num = add(_stream(content)) if content is not None else None
        resources = b"<< /Font << " + b" ".join(font_parts) + b" >> >>"
        entries = [
            b"/Type /Page",
            b"/Parent " + str(pages_num).encode("ascii") + b" 0 R",
            b"/MediaBox [0 0 300 300]",
            b"/Resources " + resources,
            b"/Contents " + (
                str(content_num).encode("ascii") + b" 0 R"
                if content_num is not None else b"[]"
            ),
        ]
        page_nums.append(add(b"<< " + b" ".join(entries) + b" >>"))
    objects[catalog_num - 1] = (
        b"<< /Type /Catalog /Pages " + str(pages_num).encode("ascii")
        + b" 0 R >>"
    )
    objects[pages_num - 1] = (
        b"<< /Type /Pages /Kids ["
        + b" ".join(str(number).encode("ascii") + b" 0 R"
                    for number in page_nums)
        + b"] /Count " + str(len(page_nums)).encode("ascii") + b" >>"
    )
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output += (str(number).encode("ascii") + b" 0 obj\n" + body
                   + b"\nendobj\n")
    xref = len(output)
    output += b"xref\n0 " + str(len(objects) + 1).encode("ascii") + b"\n"
    output += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        output += ("%010d 00000 n \n" % offset).encode("ascii")
    output += (
        b"trailer\n<< /Size " + str(len(objects) + 1).encode("ascii")
        + b" /Root " + str(catalog_num).encode("ascii") + b" 0 R >>\n"
        b"startxref\n" + str(xref).encode("ascii") + b"\n%%EOF\n"
    )
    return bytes(output)


def make_truetype_font(pairs, *, fmt: int = 4) -> bytes:
    """Minimal deterministic sfnt with one Unicode cmap subtable."""
    pairs = sorted(pairs)
    if fmt == 4:
        segments = [(code, code, (gid - code) & 0xFFFF, 0)
                    for code, gid in pairs]
        segments.append((0xFFFF, 0xFFFF, 1, 0))
        count = len(segments)
        end = b"".join(item[1].to_bytes(2, "big") for item in segments)
        start = b"".join(item[0].to_bytes(2, "big") for item in segments)
        delta = b"".join(item[2].to_bytes(2, "big") for item in segments)
        offsets = b"".join(item[3].to_bytes(2, "big") for item in segments)
        length = 16 + 8 * count
        subtable = (
            (4).to_bytes(2, "big") + length.to_bytes(2, "big")
            + b"\x00\x00" + (count * 2).to_bytes(2, "big")
            + b"\x00\x00\x00\x00\x00\x00"
            + end + b"\x00\x00" + start + delta + offsets
        )
        platform, encoding = 3, 1
    elif fmt == 12:
        groups = [(code, code, gid) for code, gid in pairs]
        body = b"".join(
            start.to_bytes(4, "big") + end.to_bytes(4, "big")
            + gid.to_bytes(4, "big")
            for start, end, gid in groups
        )
        length = 16 + len(body)
        subtable = (
            (12).to_bytes(2, "big") + b"\x00\x00"
            + length.to_bytes(4, "big") + b"\x00\x00\x00\x00"
            + len(groups).to_bytes(4, "big") + body
        )
        platform, encoding = 3, 10
    else:
        raise ValueError("unsupported test format")
    cmap = (
        b"\x00\x00\x00\x01"
        + platform.to_bytes(2, "big") + encoding.to_bytes(2, "big")
        + (12).to_bytes(4, "big") + subtable
    )
    header = (0x00010000).to_bytes(4, "big") + (1).to_bytes(2, "big") + b"\x00" * 6
    record = b"cmap" + b"\x00" * 4 + (28).to_bytes(4, "big") \
        + len(cmap).to_bytes(4, "big")
    return header + record + cmap


def _resolve(raw: bytes, candidate_text: str = "", *,
             resolver: PDFCharacterResolver | None = None):
    reader = PdfReader(BytesIO(raw), strict=True)
    try:
        inspector = CharacterInspector(
            max_stream_bytes=1 << 20, max_output_chars=1 << 20,
            collect_recovery=True,
        )
        page = reader.pages[0]
        report = inspector.inspect_page(
            page, 1, text=candidate_text,
            candidate={"engine": "pypdf", "version": "7.1.0"},
        )
        evidence = inspector.pop_page_evidence(1)
    finally:
        reader.close()
    active = resolver or PDFCharacterResolver(
        max_stream_bytes=1 << 20, max_output_chars=1 << 20)
    candidate = active.recover_page(
        evidence, report, candidate_text=candidate_text)
    return report, candidate


def _identity_tu(mapping: dict[int, str]) -> bytes:
    return _to_unicode(
        [(b"0000", b"FFFF")],
        bfchars=tuple(
            (("%04X" % code).encode("ascii"),
             value.encode("utf-16-be").hex().upper().encode("ascii"))
            for code, value in mapping.items()),
    )


class PdfCharacterRecoveryTests(unittest.TestCase):
    def test_to_unicode_recovery_paths_provenance_and_no_report_text(self):
        raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": _identity_tu({1: "中", 2: "文"}),
            }},
            "content": b"BT /F1 12 Tf <00010002> Tj ET",
        }])
        report, candidate = _resolve(raw, "(cid:1)")
        self.assertEqual(candidate.status, "recovered")
        self.assertEqual(candidate.text, "中文")
        self.assertEqual(len(candidate.units), 2)
        first = candidate.units[0]
        self.assertEqual(first.evidence, "to_unicode")
        self.assertEqual(first.codes[0].resource, "/F1")
        self.assertEqual(first.codes[0].length, 2)
        self.assertEqual(first.codes[0].code, 1)
        self.assertEqual(len(first.map_digest), 64)
        self.assertEqual(candidate.fonts[0].maps, ("to_unicode",))
        self.assertEqual(candidate.comparison, "candidate_artifact_replaced")

        with patch.object(PageObject, "extract_text", return_value="(cid:1)"):
            baseline = PdfExtractor(character_diagnostics=True).extract(
                make_source(raw))
            recovered = PdfExtractor(
                character_diagnostics=True, character_recovery=True,
            ).extract(make_source(raw))
        self.assertEqual(baseline.state, ExtractionState.FAILED)
        self.assertEqual(recovered.state, ExtractionState.COMPLETE)
        block = recovered.document.blocks[0]
        self.assertEqual(block.text, "中文")
        provenance = block.provenance[0].attributes
        self.assertEqual(provenance["engine"], "pypdf")
        self.assertEqual(provenance["recovery"]["engine"],
                         "pdf-character-recovery")
        self.assertEqual(provenance["recovery"]["policy_version"],
                         "pdf-recovery-1")
        self.assertIn("to_unicode", provenance["recovery"]["maps"])
        self.assertEqual(len(provenance["recovery"]["evidence_sha256"]), 64)
        coverage = recovered.diagnostics[0].details["coverage"]
        self.assertEqual(coverage["schema_version"], "1.3")
        self.assertEqual(coverage["characters"]["pages_recovered"], 1)
        self.assertEqual(
            coverage["characters"]["pages_with_unresolved_material_loss"], 0)
        self.assertEqual(coverage["recovery"]["summary"]["pages_recovered"], 1)
        recovery_diag = next(
            item for item in recovered.diagnostics
            if item.code == "PDF_CHARACTER_RECOVERY")
        self.assertEqual(recovery_diag.severity.value, "info")
        self.assertEqual(recovery_diag.details["recovery"]["summary"][
            "pages_recovered"], 1)
        serialized = json.dumps(
            [item.to_dict() for item in recovered.diagnostics],
            ensure_ascii=False)
        self.assertNotIn("中文", serialized)
        self.assertNotIn("(cid:1)", serialized)
        self.assertEqual(recovery_diag.details["recovery"]["pages"][0][
            "fonts"][0]["resource"], "/F1")
        restored = Document.from_snapshot(recovered.document.snapshot())
        self.assertEqual(restored, recovered.document)

    def test_actual_text_ligature_variable_codes_vertical_and_differences(self):
        # ActualText supplies an explicit replacement for unmapped CID codes.
        actual_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None,
            }},
            "content": (b"/Span << /ActualText (Hola) >> BDC "
                        b"BT /F1 12 Tf <0001> Tj ET EMC"),
        }])
        report, candidate = _resolve(actual_raw, "Hola")
        self.assertFalse(report["material_loss"])
        # Artifact candidate forces the resolver while ActualText is present.
        report, candidate = _resolve(actual_raw, "(cid:1)")
        self.assertEqual(candidate.status, "recovered")
        self.assertEqual(candidate.text, "Hola")
        self.assertIn("actual_text", candidate.maps)
        self.assertEqual(candidate.units[0].evidence, "actual_text")
        self.assertEqual(candidate.units[0].codes[0].length, 2)
        self.assertEqual(candidate.units[0].codes[0].code, 1)

        # A ToUnicode ligature maps one two-byte code to a two-character
        # sequence; variable codes use an embedded encoding CMap.
        encoding_cmap = b"""begincmap
1 begincodespacerange
<00> <7F>
endcodespacerange
1 begincodespacerange
<8000> <FFFF>
endcodespacerange
1 begincidrange
<8001> <8001> 2
endcidrange
endcmap
"""
        variable_tu = _to_unicode(
            [(b"00", b"7F"), (b"8000", b"FFFF")],
            bfchars=((b"41", b"0041"), (b"8001", b"0042"),
                     (b"42", b"00660069")),
        )
        variable_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": encoding_cmap,
                "to_unicode": variable_tu,
            }},
            "content": b"BT /F1 12 Tf (A) Tj <8001> Tj (B) Tj ET",
        }])
        _, variable = _resolve(variable_raw, "(cid:9)")
        self.assertEqual(variable.status, "recovered")
        self.assertEqual(variable.text, "ABfi")
        self.assertEqual([unit.codes[0].length for unit in variable.units],
                         [1, 2, 1])
        self.assertTrue(all(unit.evidence == "to_unicode"
                            for unit in variable.units))

        vertical_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-V",
                "to_unicode": _identity_tu({1: "中"}),
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        _, vertical = _resolve(vertical_raw, "(cid:1)")
        self.assertEqual(vertical.status, "recovered")
        self.assertEqual(vertical.text, "中")

        # Simple font with /Differences resolves a glyph name locally.
        simple_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "encoding": (b"<< /Type /Encoding /BaseEncoding "
                             b"/WinAnsiEncoding /Differences [65 /eacute] >>"),
            }},
            "content": b"BT /F1 12 Tf (A) Tj ET",
        }])
        _, simple = _resolve(simple_raw, "(cid:7)")
        self.assertEqual(simple.status, "recovered")
        self.assertEqual(simple.text, "é")
        self.assertEqual(simple.units[0].evidence, "encoding")
        self.assertEqual(simple.units[0].codes[0].code, 65)

    def test_embedded_truetype_cmap_identity_cid_stream_and_partial(self):
        font = make_truetype_font([(0x41, 5), (0x4E2D, 6)])
        raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None, "font_file": font,
            }},
            "content": b"BT /F1 12 Tf <00050006> Tj ET",
        }])
        with patch.object(PageObject, "extract_text", return_value=""):
            result = PdfExtractor(
                character_diagnostics=True, character_recovery=True,
            ).extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(result.document.blocks[0].text, "A中")
        recovery = next(item for item in result.diagnostics
                        if item.code == "PDF_CHARACTER_RECOVERY")
        page = recovery.details["recovery"]["pages"][0]
        self.assertEqual(page["status"], "recovered")
        self.assertIn("embedded_truetype_cmap", page["maps"])
        self.assertEqual(list(page["fonts"][0]["maps"]),
                         ["embedded_truetype_cmap"])

        # Absent CIDToGIDMap defaults to identity for CIDFontType2.
        raw_absent = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None, "font_file": font,
                "cid_to_gid_map": None,
            }},
            "content": b"BT /F1 12 Tf <0005> Tj ET",
        }])
        _, absent = _resolve(raw_absent, "(cid:5)")
        self.assertEqual(absent.status, "recovered")
        self.assertEqual(absent.text, "A")

        # Explicit CIDToGIDMap stream and format 12 cmap.
        font12 = make_truetype_font([(0x41, 5), (0x4E2D, 6)], fmt=12)
        cid_stream = (1).to_bytes(2, "big") + (2).to_bytes(2, "big") \
            + (5).to_bytes(2, "big") + (6).to_bytes(2, "big")
        raw_stream = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None, "font_file": font12,
                "cid_to_gid_data": cid_stream,
            }},
            "content": b"BT /F1 12 Tf <00020003> Tj ET",
        }])
        report, candidate = _resolve(raw_stream, "(cid:2)")
        self.assertEqual(candidate.status, "recovered")
        self.assertEqual(candidate.text, "A中")
        self.assertEqual(candidate.comparison, "candidate_artifact_replaced")

        # Partial ToUnicode is completed only by the verified embedded cmap.
        partial_tu = _to_unicode(
            [(b"0000", b"FFFF")], bfchars=((b"0001", "中".encode(
                "utf-16-be").hex().upper().encode("ascii")),),
        )
        partial_font = make_truetype_font([(0x41, 2)])
        partial_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": partial_tu, "font_file": partial_font,
            }},
            "content": b"BT /F1 12 Tf <00010002> Tj ET",
        }])
        report, partial = _resolve(partial_raw, "")
        self.assertTrue(report["material_loss"])
        self.assertEqual(partial.status, "recovered")
        self.assertEqual(partial.text, "中A")
        self.assertEqual(set(partial.maps),
                         {"embedded_truetype_cmap", "to_unicode"})

        # Without the embedded font, partial ToUnicode remains abstained.
        partial_no_font = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": partial_tu,
            }},
            "content": b"BT /F1 12 Tf <00010002> Tj ET",
        }])
        _, no_font = _resolve(partial_no_font, "")
        self.assertEqual(no_font.status, "abstained")
        self.assertEqual(no_font.reason, "embedded_font_unavailable")

    def test_ambiguous_missing_unsupported_and_limit_cases_abstain(self):
        ambiguous_font = make_truetype_font([(0x41, 5), (0x42, 5)])
        ambiguous_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None, "font_file": ambiguous_font,
            }},
            "content": b"BT /F1 12 Tf <0005> Tj ET",
        }])
        _, ambiguous = _resolve(ambiguous_raw, "(cid:5)")
        self.assertEqual(ambiguous.status, "abstained")
        self.assertEqual(ambiguous.reason, "embedded_cmap_ambiguous_glyph")

        missing_font = make_truetype_font([(0x41, 5)])
        missing_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None, "font_file": missing_font,
            }},
            "content": b"BT /F1 12 Tf <0006> Tj ET",
        }])
        _, missing = _resolve(missing_raw, "")
        self.assertEqual(missing.reason, "embedded_cmap_missing_glyph")

        cff_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None, "font_file": b"cff-bytes",
                "font_file_key": b"/FontFile3",
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        _, cff = _resolve(cff_raw, "")
        self.assertEqual(cff.reason, "embedded_font_unavailable")

        # Identity-H without ToUnicode or embedded map never uses CID=Unicode.
        identity_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None,
            }},
            "content": b"BT /F1 12 Tf <00480069> Tj ET",
        }])
        with patch.object(PageObject, "extract_text", return_value="Hi"):
            result = PdfExtractor(
                character_diagnostics=True, character_recovery=True,
            ).extract(make_source(identity_raw))
        self.assertEqual(result.state, ExtractionState.FAILED)
        self.assertEqual(result.diagnostics[0].code,
                         "PDF_CHARACTER_MAPPING_UNCERTAIN")
        self.assertIsNone(result.document)
        recovery = next(item for item in result.diagnostics
                        if item.code == "PDF_CHARACTER_RECOVERY")
        page = recovery.details["recovery"]["pages"][0]
        self.assertEqual(page["status"], "abstained")
        self.assertEqual(page["reason"], "embedded_font_unavailable")

        conflict_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": _to_unicode(
                    [(b"0000", b"FFFF")],
                    bfchars=((b"0001", b"4E2D"), (b"0001", b"6587")),
                ),
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        _, conflict = _resolve(conflict_raw, "(cid:1)")
        self.assertEqual(conflict.status, "abstained")
        self.assertEqual(conflict.reason, "to_unicode_ambiguous")

        usecmap_tu = b"""begincmap
/Identity-H usecmap
1 begincodespacerange
<0000> <FFFF>
endcodespacerange
endcmap
"""
        usecmap_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": usecmap_tu,
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        _, usecmap = _resolve(usecmap_raw, "")
        self.assertEqual(usecmap.status, "abstained")
        self.assertEqual(usecmap.reason, "to_unicode_usecmap_unresolved")

        # Deterministic page code budget.
        two_codes = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": _identity_tu({1: "中", 2: "文"}),
            }},
            "content": b"BT /F1 12 Tf <00010002> Tj ET",
        }])
        with patch("mason.data.extractors.pdf_recovery.MAX_PAGE_CODES", 1):
            _, limited = _resolve(two_codes, "")
        self.assertEqual(limited.status, "abstained")
        self.assertEqual(limited.reason, "recovery_limit_codes")
        self.assertTrue(limited.limit_reached)

        # Deterministic embedded cmap entry budget.
        over_limit_font = make_truetype_font([(0x41, 5), (0x42, 6)])
        over_limit_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None, "font_file": over_limit_font,
            }},
            "content": b"BT /F1 12 Tf <0005> Tj ET",
        }])
        with patch("mason.data.extractors.pdf_recovery.MAX_CMAP_ENTRIES", 1):
            _, cmap_limited = _resolve(over_limit_raw, "")
        self.assertEqual(cmap_limited.reason, "embedded_cmap_limit")

    def test_clean_divergence_pua_literal_cid_and_unresolved_differences(self):
        font = make_truetype_font([(0x41, 5)])
        raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None, "font_file": font,
            }},
            "content": b"BT /F1 12 Tf <0005> Tj ET",
        }])
        with patch.object(PageObject, "extract_text", return_value="B"):
            divergent = PdfExtractor(
                character_diagnostics=True, character_recovery=True,
            ).extract(make_source(raw))
        self.assertEqual(divergent.state, ExtractionState.FAILED)
        self.assertEqual(divergent.diagnostics[0].code,
                         "PDF_CHARACTER_MAPPING_UNCERTAIN")
        recovery = next(item for item in divergent.diagnostics
                        if item.code == "PDF_CHARACTER_RECOVERY")
        self.assertEqual(recovery.details["recovery"]["pages"][0][
            "reason"], "candidate_divergence_unexplained")

        # PUA explicitly mapped is legitimate and not rejected by range.
        pua_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "encoding": "/WinAnsiEncoding",
                "to_unicode": _to_unicode(
                    [(b"00", b"FF")], bfchars=((b"41", b"E000"),)),
            }},
            "content": b"BT /F1 12 Tf (A) Tj ET",
        }])
        with patch.object(PageObject, "extract_text", return_value="(cid:1)"):
            pua = PdfExtractor(
                character_diagnostics=True, character_recovery=True,
            ).extract(make_source(pua_raw))
        self.assertEqual(pua.state, ExtractionState.COMPLETE)
        self.assertEqual(pua.document.blocks[0].text, "\ue000")

        # Literal (cid:n) without a mapping loss is not rewritten.
        literal_raw = build_pdf([{"content": _text_content("Manual (cid:123)")}])
        literal = PdfExtractor(
            character_diagnostics=True, character_recovery=True,
        ).extract(make_source(literal_raw))
        self.assertEqual(literal.state, ExtractionState.COMPLETE)
        self.assertEqual(literal.document.blocks[0].text, "Manual (cid:123)")
        recovery = next(item for item in literal.diagnostics
                        if item.code == "PDF_CHARACTER_RECOVERY")
        self.assertEqual(recovery.details["recovery"]["summary"][
            "pages_attempted"], 0)

        # Unresolved /Differences glyph name is not invented.
        unresolved_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "encoding": (b"<< /Type /Encoding /BaseEncoding "
                             b"/WinAnsiEncoding /Differences [65 /NoSuchGlyph] >>"),
            }},
            "content": b"BT /F1 12 Tf (A) Tj ET",
        }])
        _, unresolved = _resolve(unresolved_raw, "(cid:1)")
        self.assertEqual(unresolved.status, "abstained")

        # Two subsets share BaseFont name but distinct maps never mix.
        subsets = build_recovery_pdf([{
            "fonts": {
                "F1": {
                    "base_font": b"/ABCDEF+SharedName",
                    "encoding": "/WinAnsiEncoding",
                    "to_unicode": _to_unicode(
                        [(b"00", b"FF")], bfchars=((b"41", b"0058"),)),
                },
                "F2": {
                    "base_font": b"/ABCDEF+SharedName",
                    "encoding": "/WinAnsiEncoding",
                    "to_unicode": _to_unicode(
                        [(b"00", b"FF")], bfchars=((b"41", b"0059"),)),
                },
            },
            "content": b"BT /F1 12 Tf (A) Tj /F2 12 Tf (A) Tj ET",
        }])
        _, subsets_candidate = _resolve(subsets, "(cid:1)")
        self.assertEqual(subsets_candidate.status, "recovered")
        self.assertEqual(subsets_candidate.text, "XY")
        self.assertEqual(len({item.font_fingerprint for item in
                              subsets_candidate.units[0].codes
                              + subsets_candidate.units[1].codes}), 2)

        # Empty resolved text or only unresolved text does not invent output.
        empty_raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None,
            }},
            "content": b"BT /F1 12 Tf () Tj ET",
        }])
        _, empty = _resolve(empty_raw, "")
        self.assertEqual(empty.status, "abstained")

    def test_fallback_integration_and_competing_candidates(self):
        font = make_truetype_font([(0x41, 5)])
        raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None, "font_file": font,
            }},
            "content": b"BT /F1 12 Tf <0005> Tj ET",
        }])
        with (patch.object(PageObject, "extract_text", return_value="(cid:5)"),
              patch("mason.data.extractors.pdf_backends.attempt",
                    return_value=PageAttempt(
                        "pdfminer.six", "20260107", 1, "text_layer",
                        "text", "A"))):
            result = PdfExtractor(
                fallback_backends=("pdfminer.six",),
                character_diagnostics=True,
                character_recovery=True,
            ).extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        block = result.document.blocks[0]
        self.assertEqual(block.text, "A")
        attributes = block.provenance[0].attributes
        self.assertEqual(attributes["engine"], "pdfminer.six")
        self.assertEqual(attributes["recovery"]["source_engine"],
                         "pdfminer.six")
        self.assertEqual(attributes["recovery"]["engine"],
                         "pdf-character-recovery")
        coverage = result.diagnostics[0].details["coverage"]
        self.assertEqual(coverage["fallback"]["attempted_pages"][0][
            "selected"], "pdfminer.six")
        self.assertEqual(coverage["recovery"]["summary"]["pages_recovered"], 1)

        # A clean competing candidate that differs forces abstention.
        with (patch.object(PageObject, "extract_text", return_value="(cid:5)"),
              patch("mason.data.extractors.pdf_backends.attempt",
                    return_value=PageAttempt(
                        "pdfminer.six", "20260107", 1, "text_layer",
                        "text", "B"))):
            divergent = PdfExtractor(
                fallback_backends=("pdfminer.six",),
                character_diagnostics=True,
                character_recovery=True,
            ).extract(make_source(raw))
        self.assertEqual(divergent.state, ExtractionState.FAILED)
        self.assertEqual(divergent.diagnostics[0].code,
                         "PDF_CHARACTER_MAPPING_UNCERTAIN")
        recovery = next(item for item in divergent.diagnostics
                        if item.code == "PDF_CHARACTER_RECOVERY")
        self.assertEqual(recovery.details["recovery"]["pages"][0][
            "reason"], "candidate_divergence_unexplained")

        # Divergent clean fallback candidates cannot be mixed or overridden.
        with (patch.object(PageObject, "extract_text", return_value=""),
              patch("mason.data.extractors.pdf_backends.attempt",
                    side_effect=lambda raw, backend, page, max_chars:
                    PageAttempt(backend, "1", page, "text_layer", "text",
                                "A" if backend == "pypdfium2" else "B"))):
            competing = PdfExtractor(
                fallback_backends=("pypdfium2", "pdfminer.six"),
                character_diagnostics=True,
                character_recovery=True,
            ).extract(make_source(raw))
        self.assertEqual(competing.state, ExtractionState.FAILED)
        recovery = next(item for item in competing.diagnostics
                        if item.code == "PDF_CHARACTER_RECOVERY")
        page = recovery.details["recovery"]["pages"][0]
        self.assertEqual(page["status"], "abstained")
        self.assertIn(page["reason"],
                      {"competing_candidate_divergence",
                       "candidate_divergence_unexplained"})

    def test_config_validation_pipeline_quality_and_verify_run(self):
        raw = build_pdf([{"content": _text_content("Texto privado")}])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "docs" / "document.pdf").write_bytes(raw)
            base = _config_yaml()
            cfg = root / "config.yaml"
            cfg.write_text(base, encoding="utf-8")
            old = load_config_yaml(cfg, authorized_root=root)
            cfg.write_text(base.replace(
                "      max_pages: 100",
                "      max_pages: 100\n      character_diagnostics: true",
            ), encoding="utf-8")
            diag_only = load_config_yaml(cfg, authorized_root=root)
            cfg.write_text(base.replace(
                "      max_pages: 100",
                "      max_pages: 100\n"
                "      character_diagnostics: true\n"
                "      character_recovery: true",
            ), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            self.assertEqual(old.extraction.pdf.character_recovery, False)
            self.assertNotEqual(old.effective_sha256, config.effective_sha256)
            self.assertNotEqual(diag_only.effective_sha256,
                                config.effective_sha256)
            self.assertNotIn("character_recovery", old.effective_dict()[
                "data_curation"]["extraction"]["pdf"])
            self.assertTrue(config.effective_dict()[
                "data_curation"]["extraction"]["pdf"]["character_recovery"])
            cfg.write_text(base.replace(
                "      max_pages: 100",
                "      max_pages: 100\n      character_recovery: true",
            ), encoding="utf-8")
            with self.assertRaises(ContractError) as ctx:
                load_config_yaml(cfg, authorized_root=root)
            self.assertEqual(ctx.exception.code, "CONFIG_INVALID")
            cfg.write_text(base.replace(
                "      max_pages: 100",
                "      max_pages: 100\n"
                "      character_diagnostics: true\n"
                "      character_recovery: \"yes\"",
            ), encoding="utf-8")
            with self.assertRaises(ContractError) as ctx:
                load_config_yaml(cfg, authorized_root=root)
            self.assertEqual(ctx.exception.code, "CONFIG_INVALID")
            with self.assertRaises(ValueError):
                PdfExtractor(character_recovery=True)
            with self.assertRaises(ValueError):
                PdfExtractor(character_diagnostics=True,
                             character_recovery="yes")
            with self.assertRaises(ContractError):
                PdfExtractionConfig(character_recovery=True)

            with patch.object(PageObject, "extract_text",
                              return_value="(cid:99)"):
                result = run_pipeline(
                    config, run_id="recovery-run",
                    sources={"document.pdf": make_record(
                        raw, "doc-recovery", training_permission())},
                    splits={"document.pdf": SplitAssignment(
                        split="train", split_group_id="g1")},
                )
            entries = {item["path"]: item for item in
                       load_report_entries(result.run_dir /
                                           "reports/documents.jsonl")}
            self.assertEqual(entries["document.pdf"]["status"], "accepted")
            self.assertEqual(entries["document.pdf"]["split"], "train")
            verify_run(result.run_dir, config.project.storage_root)
            manifest = result.document_ir_manifest.documents[0]
            store = SnapshotStore(config.project.storage_root,
                                  project_id="proj1")
            document = store.read(manifest.snapshot)
            self.assertEqual(document.blocks[0].text, "Texto privado")
            restored = Document.from_snapshot(document.snapshot())
            diagnostic = next(item for item in restored.diagnostics
                              if item.code == "PDF_CHARACTER_RECOVERY")
            serialized = json.dumps(diagnostic.to_dict(), ensure_ascii=False)
            self.assertNotIn("Texto privado", serialized)
            self.assertNotIn("(cid:99)", serialized)
            self.assertEqual(diagnostic.details["recovery"]["summary"][
                "pages_recovered"], 1)

    def test_light_import_and_no_ocr_network_process_during_recovery(self):
        raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": _identity_tu({1: "中"}),
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        forbidden = {"pytesseract", "easyocr", "paddleocr", "cv2", "PIL",
                     "fitz", "pdf2image", "fontTools"}
        attempted = []
        real_import = __import__

        def guarded_import(name, globals=None, locals=None, fromlist=(),
                           level=0):
            root = name.split(".")[0]
            if root in forbidden:
                attempted.append(name)
                raise ModuleNotFoundError(name)
            return real_import(name, globals, locals, fromlist, level)

        with (patch("builtins.__import__", side_effect=guarded_import),
              patch.object(PageObject, "extract_text", return_value="(cid:1)"),
              patch("subprocess.run",
                    side_effect=AssertionError("process")),
              patch("os.system", side_effect=AssertionError("process")),
              patch("socket.create_connection",
                    side_effect=AssertionError("network"))):
            result = PdfExtractor(
                character_diagnostics=True, character_recovery=True,
            ).extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(result.document.blocks[0].text, "中")
        self.assertEqual(attempted, [])
        completed = subprocess.run(
            [sys.executable, "-c",
             "import sys\n"
             "import mason.data\n"
             "import mason.data.extractors.pdf_recovery as pr\n"
             "assert 'pypdf' not in sys.modules, 'pypdf imported eagerly'\n"
             "assert 'fontTools' not in sys.modules, 'fontTools imported eagerly'\n"
             "assert callable(pr.limits)\n"],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
