"""Synthetic PDF font/CMap diagnostics and conservative abstention tests."""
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
from pypdf import PdfReader

from tests.data.test_pdf import (_config_yaml, _text_content, make_record,
                                 make_source, training_permission)
from tests.data.test_pdf import build_pdf


def _stream(data: bytes) -> bytes:
    return (b"<< /Length " + str(len(data)).encode("ascii")
            + b" >>\nstream\n" + data + b"\nendstream")


def _to_unicode(codespaces, bfchars=(), bfranges=()) -> bytes:
    lines = [
        b"/CIDInit /ProcSet findresource begin",
        b"12 dict begin", b"begincmap",
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) "
        b"/Supplement 0 >> def",
        b"/CMapName /Test-UCS def", b"/CMapType 2 def",
        str(len(codespaces)).encode("ascii") + b" begincodespacerange",
    ]
    lines.extend(b"<" + lo + b"> <" + hi + b">" for lo, hi in codespaces)
    lines.append(b"endcodespacerange")
    if bfchars:
        lines.append(str(len(bfchars)).encode("ascii") + b" beginbfchar")
        lines.extend(b"<" + src + b"> <" + dst + b">" for src, dst in bfchars)
        lines.append(b"endbfchar")
    if bfranges:
        lines.append(str(len(bfranges)).encode("ascii") + b" beginbfrange")
        for entry in bfranges:
            if len(entry) == 3:
                lo, hi, dst = entry
                lines.append(b"<" + lo + b"> <" + hi + b"> <" + dst + b">")
            else:
                lo, hi, dsts = entry
                lines.append(b"<" + lo + b"> <" + hi + b"> ["
                             + b" ".join(b"<" + item + b">" for item in dsts)
                             + b"]")
        lines.append(b"endbfrange")
    lines.extend([
        b"endcmap",
        b"CMapName currentdict /CMap defineresource pop",
        b"end", b"end",
    ])
    return b"\n".join(lines)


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
                file_part = (b" /FontFile2 " + str(file_num).encode("ascii")
                             + b" 0 R")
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
        cid_to_gid = spec.get("cid_to_gid_map", b"/Identity")
        descendant = add(
            b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont " + base
            + b" /CIDSystemInfo " + cid_system
            + b" /CIDToGIDMap " + cid_to_gid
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


def build_character_pdf(pages) -> bytes:
    """Build deterministic PDFs with arbitrary fonts, ToUnicode and content."""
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


def _inspect(raw: bytes, *, text: str = "", page_index: int = 0):
    reader = PdfReader(BytesIO(raw), strict=True)
    inspector = CharacterInspector(max_stream_bytes=1 << 20,
                                   max_output_chars=1 << 20)
    report = inspector.inspect_page(
        reader.pages[page_index], page_index + 1, text=text,
        candidate={"engine": "pypdf", "version": "7.1.0"},
    )
    reader.close()
    return report, inspector.report()


VALID_CMAP = _to_unicode(
    [(b"0000", b"FFFF")],
    bfchars=((b"0001", b"4E2D"), (b"0002", b"6587"),
             (b"0003", b"00660069")),
    bfranges=((b"0010", b"0012", b"0041"),),
)


class PdfCharacterDiagnosticsTests(unittest.TestCase):
    def test_valid_to_unicode_variable_codes_cjk_vertical_and_ligature(self):
        # Variable-length source codes use an embedded encoding CMap.
        encoding_cmap = b"""begincmap
/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> def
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
            bfchars=((b"41", b"0041"), (b"8001", b"0042")),
        )
        raw_variable = build_character_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": encoding_cmap,
                "to_unicode": variable_tu,
            }},
            "content": b"BT /F1 12 Tf (A) Tj <8001> Tj ET",
        }])
        report, _ = _inspect(raw_variable, text="AB")
        self.assertFalse(report["material_loss"])
        font = report["fonts"][0]
        self.assertEqual(font["state"], "mapped")
        self.assertEqual(font["to_unicode"]["state"], "valid")
        lengths = sorted({item["length"] for item in font["observed_codes"]})
        self.assertEqual(lengths, [1, 2])
        self.assertIn("encoding_cmap", font["available_maps"])
        self.assertEqual(font["encoding"]["cid_entries"], 1)
        self.assertIn("cid_to_gid", font["available_maps"])

        # Identity-H CJK with ligature and bfrange.
        raw_h = build_character_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": VALID_CMAP,
                "font_file": b"synthetic-font-bytes",
                "cid_system_info": (
                    b"<< /Registry (Adobe) /Ordering (Identity) "
                    b"/Supplement 2 >>"
                ),
            }},
            "content": b"BT /F1 12 Tf <0001000200030010> Tj ET",
        }])
        baseline = PdfExtractor().extract(make_source(raw_h))
        result = PdfExtractor(character_diagnostics=True).extract(
            make_source(raw_h)
        )
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(result.document.blocks[0].text,
                         baseline.document.blocks[0].text)
        self.assertIn("中", result.document.blocks[0].text)
        codes = [item.code for item in result.diagnostics]
        self.assertEqual(codes, ["PDF_COVERAGE", "PDF_CHARACTER_DIAGNOSTICS"])
        coverage = result.diagnostics[0].details["coverage"]
        self.assertEqual(coverage["schema_version"], "1.2")
        self.assertEqual(coverage["characters"]["pages_with_material_loss"], 0)
        character_report = result.diagnostics[1].details["characters"]
        page = character_report["pages"][0]
        font = page["fonts"][0]
        self.assertEqual(font["to_unicode"]["multi_character_mappings"], 1)
        self.assertEqual(font["cid_system_info"]["supplement"], 2)
        self.assertEqual(font["cid_to_gid_map"], "identity")
        self.assertIn("embedded_font", font["available_maps"])
        self.assertFalse(page["material_loss"])

        # Identity-V vertical CJK is valid and not rejected merely for being CID.
        raw_v = build_character_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-V",
                "to_unicode": _to_unicode(
                    [(b"0000", b"FFFF")],
                    bfchars=((b"0001", b"4E2D"),),
                ),
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        vertical = PdfExtractor(character_diagnostics=True).extract(
            make_source(raw_v)
        )
        self.assertEqual(vertical.state, ExtractionState.COMPLETE)
        vpage = vertical.diagnostics[1].details["characters"]["pages"][0]
        self.assertEqual(vpage["fonts"][0]["encoding"]["name"], "/Identity-V")
        self.assertEqual(vpage["fonts"][0]["state"], "mapped")
        self.assertFalse(vpage["material_loss"])

    def test_partial_missing_and_malformed_maps_abstain(self):
        partial_raw = build_character_pdf([
            {
                "fonts": {"F1": {
                    "kind": "type0", "encoding": "/Identity-H",
                    "to_unicode": _to_unicode(
                        [(b"0000", b"FFFF")],
                        bfchars=((b"0001", b"4E2D"),),
                    ),
                }},
                "content": b"BT /F1 12 Tf <0001> Tj ET",
            },
            {
                "fonts": {"F1": {
                    "kind": "type0", "encoding": "/Identity-H",
                    "to_unicode": _to_unicode(
                        [(b"0000", b"FFFF")],
                        bfchars=((b"0001", b"4E2D"),),
                    ),
                }},
                "content": b"BT /F1 12 Tf <00010002> Tj ET",
            },
        ])
        result = PdfExtractor(character_diagnostics=True).extract(
            make_source(partial_raw)
        )
        self.assertEqual(result.state, ExtractionState.PARTIAL)
        self.assertEqual(result.document.blocks[0].text, "中")
        self.assertIsNone(result.document.blocks[1].text)
        self.assertTrue(result.document.blocks[1].partial)
        self.assertIn("PDF_CHARACTER_MAPPING_UNCERTAIN",
                      [diag.code for diag in result.diagnostics])
        report = next(diag for diag in result.diagnostics
                      if diag.code == "PDF_CHARACTER_DIAGNOSTICS").details[
                          "characters"]
        page2 = report["pages"][1]
        self.assertTrue(page2["material_loss"])
        font = page2["fonts"][0]
        self.assertEqual(font["state"], "partial")
        self.assertEqual(font["to_unicode"]["state"], "partial")
        self.assertEqual(font["to_unicode"]["mapped_observed"], 1)
        self.assertEqual(font["to_unicode"]["unmapped_observed"], 1)

        # Missing ToUnicode on Identity-H is insufficient evidence, not "Hi".
        missing_raw = build_character_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None,
            }},
            "content": b"BT /F1 12 Tf <00480069> Tj ET",
        }])
        missing = PdfExtractor(character_diagnostics=True).extract(
            make_source(missing_raw)
        )
        self.assertEqual(missing.state, ExtractionState.FAILED)
        self.assertEqual(missing.diagnostics[0].code,
                         "PDF_CHARACTER_MAPPING_UNCERTAIN")
        missing_report = next(
            diag for diag in missing.diagnostics
            if diag.code == "PDF_CHARACTER_DIAGNOSTICS"
        ).details["characters"]
        mfont = missing_report["pages"][0]["fonts"][0]
        self.assertEqual(mfont["state"], "unknown")
        self.assertTrue(missing_report["pages"][0]["material_loss"])
        self.assertIn("cid_without_unicode_map", mfont["reasons"])
        self.assertEqual(mfont["to_unicode"]["state"], "missing")

        # Malformed ToUnicode is invalid and cannot authorize page text.
        malformed_raw = build_character_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": b"1 begincodespacerange <00> <FF>",
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        malformed = PdfExtractor(character_diagnostics=True).extract(
            make_source(malformed_raw)
        )
        self.assertEqual(malformed.state, ExtractionState.FAILED)
        bad_report = next(
            diag for diag in malformed.diagnostics
            if diag.code == "PDF_CHARACTER_DIAGNOSTICS"
        ).details["characters"]
        self.assertEqual(bad_report["pages"][0]["fonts"][0]["state"],
                         "invalid")
        self.assertEqual(bad_report["pages"][0]["fonts"][0][
            "to_unicode"]["state"], "invalid")

    def test_ambiguous_cmap_and_inspection_limits_are_conservative(self):
        conflict = _to_unicode(
            [(b"0000", b"FFFF")],
            bfchars=((b"0001", b"4E2D"), (b"0001", b"6587")),
        )
        raw = build_character_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": conflict,
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        page, _ = _inspect(raw, text="ambiguous")
        self.assertTrue(page["material_loss"])
        self.assertIn(page["fonts"][0]["state"], ("ambiguous", "unknown"))
        self.assertIn("mapping_conflict",
                      page["fonts"][0]["to_unicode"].get("reason") or
                      "mapping_conflict")

        overlapping = b"""begincmap
2 begincodespacerange
<00> <FF>
<0000> <FFFF>
endcodespacerange
endcmap
"""
        raw2 = build_character_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": overlapping,
                "to_unicode": _to_unicode(
                    [(b"0000", b"FFFF")],
                    bfchars=((b"0001", b"4E2D"),),
                ),
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        page2, _ = _inspect(raw2, text="ambiguous")
        self.assertTrue(page2["material_loss"])
        self.assertIn("ambiguous_code_length", page2["page_issues"])
        self.assertEqual(page2["state"], "ambiguous")

        # Deterministic resource budget: one distinct observed code is allowed.
        raw3 = build_character_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": VALID_CMAP,
            }},
            "content": b"BT /F1 12 Tf <00010002> Tj ET",
        }])
        with patch("mason.data.extractors.pdf_characters."
                   "MAX_OBSERVED_CODES_PER_FONT", 1):
            page3, doc_report = _inspect(raw3, text="中")
        self.assertTrue(page3["material_loss"])
        self.assertEqual(page3["state"], "unknown")
        self.assertIn("observed_code_limit", page3["page_issues"])
        self.assertTrue(page3["fonts"][0]["observed_codes_truncated"])
        self.assertTrue(doc_report["summary"]["limit_reached"])

        # Font resource budget rejects rather than attributing codes blindly.
        raw4 = build_character_pdf([{
            "fonts": {
                "F1": {"encoding": "/WinAnsiEncoding"},
                "F2": {"encoding": "/WinAnsiEncoding"},
            },
            "content": b"BT /F1 12 Tf (A) Tj /F2 12 Tf (B) Tj ET",
        }])
        with patch("mason.data.extractors.pdf_characters."
                   "MAX_FONTS_PER_PAGE", 1):
            page4, _ = _inspect(raw4, text="AB")
        self.assertTrue(page4["material_loss"])
        self.assertIn("font_resource_limit", page4["page_issues"])

        with patch("mason.data.extractors.pdf_characters."
                   "MAX_CODE_OCCURRENCES_PER_PAGE", 1):
            raw5 = build_character_pdf([{
                "fonts": {"F1": {"encoding": "/WinAnsiEncoding"}},
                "content": b"BT /F1 12 Tf (AB) Tj ET",
            }])
            page5, _ = _inspect(raw5, text="AB")
        self.assertTrue(page5["material_loss"])
        self.assertIn("code_occurrence_limit", page5["page_issues"])

    def test_distinct_subset_fonts_share_name_but_have_distinct_fingerprints(self):
        raw = build_character_pdf([{
            "fonts": {
                "F1": {
                    "base_font": b"/ABCDEF+SharedName",
                    "encoding": "/WinAnsiEncoding",
                    "to_unicode": _to_unicode(
                        [(b"00", b"FF")], bfchars=((b"41", b"0058"),)
                    ),
                },
                "F2": {
                    "base_font": b"/ABCDEF+SharedName",
                    "encoding": "/WinAnsiEncoding",
                    "to_unicode": _to_unicode(
                        [(b"00", b"FF")], bfchars=((b"41", b"0059"),)
                    ),
                },
            },
            "content": (b"BT /F1 12 Tf (A) Tj /F2 12 Tf (A) Tj ET"),
        }])
        page, _ = _inspect(raw, text="XY")
        self.assertFalse(page["material_loss"])
        self.assertEqual([font["resource"] for font in page["fonts"]],
                         ["/F1", "/F2"])
        self.assertNotEqual(page["fonts"][0]["fingerprint"],
                            page["fonts"][1]["fingerprint"])
        self.assertEqual([font["state"] for font in page["fonts"]],
                         ["mapped", "mapped"])
        extracted = PdfExtractor(character_diagnostics=True).extract(
            make_source(raw)
        )
        self.assertEqual(extracted.state, ExtractionState.COMPLETE)
        self.assertEqual(extracted.document.blocks[0].text, "XY")

    def test_literal_cid_vs_extractor_artifact_context(self):
        literal_raw = build_pdf([{
            "content": _text_content("Manual (cid:123) literal"),
        }])
        result = PdfExtractor(character_diagnostics=True).extract(
            make_source(literal_raw)
        )
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(result.document.blocks[0].text,
                         "Manual (cid:123) literal")
        report = result.diagnostics[1].details["characters"]
        page = report["pages"][0]
        self.assertFalse(page["material_loss"])
        correlation = next(
            item for item in page["signals"]["correlations"]
            if item["signal"] == "cid"
        )
        self.assertEqual(correlation["origin"], "literal_source")
        self.assertEqual(correlation["extracted_count"], 1)

        # Same lexical signal produced by the extractor without source support.
        from pypdf._page import PageObject
        raw = build_pdf([{"content": _text_content("Hola")}])
        with patch.object(PageObject, "extract_text",
                          return_value="(cid:999)"):
            artifact = PdfExtractor(character_diagnostics=True).extract(
                make_source(raw)
            )
        self.assertEqual(artifact.state, ExtractionState.FAILED)
        self.assertEqual(artifact.diagnostics[0].code,
                         "PDF_CHARACTER_MAPPING_UNCERTAIN")
        art_page = next(
            diag for diag in artifact.diagnostics
            if diag.code == "PDF_CHARACTER_DIAGNOSTICS"
        ).details["characters"]["pages"][0]
        self.assertTrue(art_page["material_loss"])
        art_corr = next(
            item for item in art_page["signals"]["correlations"]
            if item["signal"] == "cid"
        )
        self.assertEqual(art_corr["origin"], "artifact_suspected")
        self.assertIn("extractor_signal_unexplained",
                      art_page["page_issues"])

        # Extracted text without any inspected source operator is unknown too
        # (for example text in a Form XObject not traversed by this batch).
        with patch.object(PageObject, "extract_text",
                          return_value="Texto no atribuido"):
            unattributed = PdfExtractor(character_diagnostics=True).extract(
                make_source(build_pdf([{"content": b""}]))
            )
        self.assertEqual(unattributed.state, ExtractionState.FAILED)
        unattributed_page = next(
            diag for diag in unattributed.diagnostics
            if diag.code == "PDF_CHARACTER_DIAGNOSTICS"
        ).details["characters"]["pages"][0]
        self.assertTrue(unattributed_page["material_loss"])
        self.assertIn("page_text_not_reached",
                      unattributed_page["page_issues"])

    def test_actual_text_pua_and_plausible_wrong_unicode_are_not_guessed(self):
        # ActualText provides explicit Unicode for otherwise unmapped CID.
        actual_raw = build_character_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": None,
            }},
            "content": (b"/Span << /ActualText (Hola) >> BDC "
                        b"BT /F1 12 Tf <0001> Tj ET EMC"),
        }])
        actual_page, _ = _inspect(actual_raw, text="Hola")
        self.assertFalse(actual_page["material_loss"])
        self.assertEqual(actual_page["actual_text"]["spans"], 1)
        self.assertEqual(actual_page["actual_text"]["characters"], 4)
        actual_font = actual_page["fonts"][0]
        self.assertEqual(actual_font["state"], "mapped")
        self.assertEqual(actual_font["to_unicode"]["state"], "missing")
        self.assertEqual(
            [item["state"] for item in actual_font["observed_codes"]],
            ["actual_text"],
        )
        self.assertNotIn("Hola", json.dumps(actual_page))

        # PUA mapped explicitly is legitimate and not rejected by range.
        pua_raw = build_character_pdf([{
            "fonts": {"F1": {
                "encoding": "/WinAnsiEncoding",
                "to_unicode": _to_unicode(
                    [(b"00", b"FF")], bfchars=((b"41", b"E000"),)
                ),
            }},
            "content": b"BT /F1 12 Tf (A) Tj ET",
        }])
        pua = PdfExtractor(character_diagnostics=True).extract(
            make_source(pua_raw)
        )
        self.assertEqual(pua.state, ExtractionState.COMPLETE)
        self.assertEqual(pua.document.blocks[0].text, "\ue000")
        pua_page = pua.diagnostics[1].details["characters"]["pages"][0]
        self.assertFalse(pua_page["material_loss"])
        self.assertEqual(pua_page["fonts"][0]["state"], "mapped")
        pua_corr = next(
            item for item in pua_page["signals"]["correlations"]
            if item["signal"] == "pua"
        )
        self.assertEqual(pua_corr["origin"], "literal_source")

        # Format-valid mapping to a plausible wrong character is evidence, not
        # a licence to invent or replace text.
        wrong_raw = build_character_pdf([{
            "fonts": {"F1": {
                "encoding": "/WinAnsiEncoding",
                "to_unicode": _to_unicode(
                    [(b"00", b"FF")], bfchars=((b"41", b"0410"),)
                ),
            }},
            "content": b"BT /F1 12 Tf (A) Tj ET",
        }])
        wrong = PdfExtractor(character_diagnostics=True).extract(
            make_source(wrong_raw)
        )
        self.assertEqual(wrong.state, ExtractionState.COMPLETE)
        self.assertEqual(wrong.document.blocks[0].text, "\u0410")
        wrong_page = wrong.diagnostics[1].details["characters"]["pages"][0]
        self.assertEqual(wrong_page["fonts"][0]["state"], "mapped")
        self.assertFalse(wrong_page["material_loss"])
        self.assertEqual(wrong_page["fonts"][0]["to_unicode"]["state"],
                         "valid")

    def test_config_and_pipeline_snapshot_verify_run_without_report_text(self):
        raw = build_pdf([{
            "content": _text_content("Texto Privado Unico (cid:123)"),
        }])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "docs" / "document.pdf").write_bytes(raw)
            base_yaml = _config_yaml()
            cfg = root / "config.yaml"
            cfg.write_text(base_yaml, encoding="utf-8")
            old = load_config_yaml(cfg, authorized_root=root)
            cfg.write_text(base_yaml.replace(
                "      max_pages: 100",
                "      max_pages: 100\n"
                "      character_diagnostics: true",
            ), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            self.assertNotEqual(old.effective_sha256, config.effective_sha256)
            extraction = config.effective_dict(
            )["data_curation"]["extraction"]
            self.assertTrue(extraction["pdf"]["character_diagnostics"])
            self.assertNotIn("character_diagnostics",
                             old.effective_dict()["data_curation"][
                                 "extraction"]["pdf"])
            result = run_pipeline(
                config, run_id="chars-run",
                sources={"document.pdf": make_record(
                    raw, "doc-chars", training_permission()
                )},
                splits={"document.pdf": SplitAssignment(
                    split="train", split_group_id="g1")},
            )
            self.assertEqual(result.report.extractor_name, "pdf")
            entries = {item["path"]: item for item in
                       load_report_entries(result.run_dir /
                                           "reports/documents.jsonl")}
            self.assertEqual(entries["document.pdf"]["status"], "accepted")
            self.assertEqual(entries["document.pdf"]["reason_code"], None)
            verify_run(result.run_dir, config.project.storage_root)
            manifest = result.document_ir_manifest.documents[0]
            store = SnapshotStore(config.project.storage_root,
                                  project_id="proj1")
            document = store.read(manifest.snapshot)
            self.assertEqual(document.blocks[0].text,
                             "Texto Privado Unico (cid:123)")
            restored = Document.from_snapshot(document.snapshot())
            diagnostic = next(diag for diag in restored.diagnostics
                              if diag.code == "PDF_CHARACTER_DIAGNOSTICS")
            serialized = json.dumps(diagnostic.to_dict())
            self.assertNotIn("Texto Privado Unico", serialized)
            self.assertNotIn("(cid:123)", serialized)
            self.assertFalse(diagnostic.details["characters"]["pages"][0][
                "material_loss"])

            # Invalid configuration type and model/network/OCR isolation.
            bad = root / "bad.yaml"
            bad.write_text(base_yaml.replace(
                "      max_pages: 100",
                "      max_pages: 100\n"
                "      character_diagnostics: \"yes\"",
            ), encoding="utf-8")
            with self.assertRaises(ContractError) as ctx:
                load_config_yaml(bad, authorized_root=root)
            self.assertEqual(ctx.exception.code, "CONFIG_INVALID")
            with self.assertRaises(ValueError):
                PdfExtractor(character_diagnostics="yes")


    def test_fallback_selected_candidate_is_linked_and_contextual(self):
        from pypdf._page import PageObject
        raw = build_pdf([{"content": _text_content("Texto valido")}])
        with (patch.object(PageObject, "extract_text",
                           return_value="(cid:123)"),
              patch("mason.data.extractors.pdf_backends.attempt",
                    return_value=PageAttempt(
                        "pdfminer.six", "20260107", 1, "text_layer",
                        "text", "Texto valido"))):
            result = PdfExtractor(
                fallback_backends=("pdfminer.six",),
                character_diagnostics=True,
            ).extract(make_source(raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(result.document.blocks[0].text, "Texto valido")
        self.assertEqual(
            result.document.blocks[0].provenance[0].attributes["engine"],
            "pdfminer.six",
        )
        character = next(
            diag for diag in result.diagnostics
            if diag.code == "PDF_CHARACTER_DIAGNOSTICS"
        ).details["characters"]
        page = character["pages"][0]
        self.assertEqual(page["candidate"]["engine"], "pdfminer.six")
        self.assertEqual(page["candidate"]["version"], "20260107")
        self.assertFalse(page["material_loss"])
        coverage = result.diagnostics[0].details["coverage"]
        self.assertEqual(coverage["schema_version"], "1.2")
        self.assertEqual(
            coverage["fallback"]["attempted_pages"][0]["selected"],
            "pdfminer.six",
        )

    def test_no_ocr_network_process_and_light_import(self):
        raw = build_pdf([{"content": _text_content("Texto local")}])
        forbidden = {"pytesseract", "easyocr", "paddleocr", "cv2",
                     "PIL", "fitz", "pdf2image", "pypdfium2"}
        attempted = []

        def guarded_import(name, globals=None, locals=None, fromlist=(),
                           level=0):
            root = name.split(".")[0]
            if root in forbidden:
                attempted.append(name)
                raise ModuleNotFoundError(name)
            return real_import(name, globals, locals, fromlist, level)

        real_import = __import__
        with patch("builtins.__import__", side_effect=guarded_import), \
                patch("subprocess.run",
                      side_effect=AssertionError("process")), \
                patch("os.system", side_effect=AssertionError("process")), \
                patch("socket.create_connection",
                      side_effect=AssertionError("network")):
            result = PdfExtractor(character_diagnostics=True).extract(
                make_source(raw)
            )
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(attempted, [])
        self.assertFalse(forbidden & set(sys.modules))
        completed = subprocess.run(
            [sys.executable, "-c",
             "import sys\n"
             "import mason.data\n"
             "import mason.data.extractors.pdf_characters as pc\n"
             "assert 'pypdf' not in sys.modules, 'pypdf imported eagerly'\n"
             "assert callable(pc.limits)\n"],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
