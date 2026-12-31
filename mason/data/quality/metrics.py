"""Métricas Unicode, de cobertura y de cambios sin juicios calibrados."""
from __future__ import annotations

import re
import unicodedata

from mason.data.document import Document

_CID_PATTERN = re.compile(r"\(cid:\d+\)", re.IGNORECASE)

_SCRIPT_RANGES: tuple[tuple[str, tuple[tuple[int, int], ...]], ...] = (
    ("latin", ((0x0041, 0x005A), (0x0061, 0x007A), (0x00C0, 0x024F),
               (0x1E00, 0x1EFF), (0x2C60, 0x2C7F), (0xA720, 0xA7FF),
               (0xAB30, 0xAB6F), (0xFB00, 0xFB06))),
    ("greek", ((0x0370, 0x03FF), (0x1F00, 0x1FFF))),
    ("cyrillic", ((0x0400, 0x052F), (0x2DE0, 0x2DFF), (0xA640, 0xA69F))),
    ("hebrew", ((0x0590, 0x05FF),)),
    ("arabic", ((0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF),
                (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))),
    ("devanagari", ((0x0900, 0x097F), (0xA8E0, 0xA8FF))),
    ("thai", ((0x0E00, 0x0E7F),)),
    ("han", ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),
             (0x20000, 0x2FA1F))),
    ("hiragana", ((0x3040, 0x309F),)),
    ("katakana", ((0x30A0, 0x30FF), (0x31F0, 0x31FF))),
    ("hangul", ((0x1100, 0x11FF), (0x3130, 0x318F), (0xAC00, 0xD7AF))),
)

_BIDI_CODEPOINTS = frozenset({
    0x061C, 0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
    0x2066, 0x2067, 0x2068, 0x2069,
})
_JOIN_CODEPOINTS = frozenset({0x200C, 0x200D})


def _is_private_use(code: int) -> bool:
    return (0xE000 <= code <= 0xF8FF or 0xF0000 <= code <= 0xFFFFD
            or 0x100000 <= code <= 0x10FFFD)


def _is_disallowed_control(char: str) -> bool:
    code = ord(char)
    if code < 32:
        return char not in "\t\n\f\r"
    return 0x7F <= code <= 0x9F


def _category_bucket(category: str) -> str:
    if category.startswith("L"):
        return "letter"
    if category.startswith("M"):
        return "mark"
    if category.startswith("N"):
        return "number"
    if category.startswith("P"):
        return "punctuation"
    if category.startswith("S"):
        return "symbol"
    if category.startswith("Z"):
        return "separator"
    if category == "Cc":
        return "control"
    if category == "Cf":
        return "format"
    if category == "Co":
        return "private_use"
    if category == "Cs":
        return "surrogate"
    if category == "Cn":
        return "unassigned"
    return "other"


def _script_for(code: int) -> str:
    for name, ranges in _SCRIPT_RANGES:
        for start, end in ranges:
            if start <= code <= end:
                return name
    return "other"


def _ratio(count: int, total: int) -> float | None:
    return None if total == 0 else count / total


def measure_document(document: Document) -> dict[str, object]:
    """Mide el texto y la estructura sin inferir calidad de contenido."""
    leaves = document.leaves()
    texts = [leaf.text for leaf in leaves if leaf.text is not None]
    joined = "".join(texts)
    total_chars = len(joined)

    categories = {
        "letter": 0, "mark": 0, "number": 0, "punctuation": 0,
        "symbol": 0, "separator": 0, "control": 0, "format": 0,
        "private_use": 0, "surrogate": 0, "unassigned": 0, "other": 0,
    }
    scripts: dict[str, int] = {}
    replacement_chars = 0
    pua_chars = 0
    nul_chars = 0
    disallowed_controls = 0
    bidi_marks = 0
    join_controls = 0

    for char in joined:
        code = ord(char)
        category = unicodedata.category(char)
        hook = _category_bucket(category)
        categories[hook] += 1
        if char == "\ufffd":
            replacement_chars += 1
        if _is_private_use(code):
            pua_chars += 1
        if char == "\x00":
            nul_chars += 1
        if _is_disallowed_control(char):
            disallowed_controls += 1
        if code in _BIDI_CODEPOINTS:
            bidi_marks += 1
        if code in _JOIN_CODEPOINTS:
            join_controls += 1
        if category.startswith("L"):
            script = _script_for(code)
            scripts[script] = scripts.get(script, 0) + 1

    pages: set[int] = set()
    blocks_without_page = 0
    def visit(block) -> None:
        nonlocal blocks_without_page
        if block.page is not None:
            pages.add(block.page)
        provenance_pages = [item.page for item in block.provenance
                            if item.page is not None]
        pages.update(provenance_pages)
        if block.children:
            for child in block.children:
                visit(child)
        elif block.page is None and not provenance_pages:
            blocks_without_page += 1
    for block in document.blocks:
        visit(block)

    total_leaves = len(leaves)
    text_blocks = len(texts)
    partial_blocks = sum(1 for leaf in leaves if leaf.partial)
    empty_blocks = total_leaves - text_blocks
    complete = (not document.partial and partial_blocks == 0
                and empty_blocks == 0)
    cid_markers = len(_CID_PATTERN.findall(joined))
    diagnostics = [item.code for item in document.diagnostics]

    return {
        "characters": total_chars,
        "blocks": {
            "total": total_leaves,
            "with_text": text_blocks,
            "partial": partial_blocks,
            "empty": empty_blocks,
        },
        "unicode": {
            "replacement_chars": replacement_chars,
            "replacement_ratio": _ratio(replacement_chars, total_chars),
            "private_use_chars": pua_chars,
            "private_use_ratio": _ratio(pua_chars, total_chars),
            "nul_chars": nul_chars,
            "disallowed_control_chars": disallowed_controls,
            "bidi_marks": bidi_marks,
            "join_controls": join_controls,
            "cid_markers": cid_markers,
        },
        "categories": categories,
        "scripts": {name: scripts[name] for name in sorted(scripts)},
        "coverage": {
            "blocks_total": total_leaves,
            "blocks_with_text": text_blocks,
            "partial_blocks": partial_blocks,
            "empty_blocks": empty_blocks,
            "text_ratio": _ratio(text_blocks, total_leaves),
            "complete": complete,
            "partial_document": document.partial,
            "pages_observed": sorted(pages),
            "blocks_without_page": blocks_without_page,
            "page_coverage_ratio": None,
        },
        "text_blank": not joined.strip(),
        "extraction_diagnostics": diagnostics,
    }


def measure_units(document: Document, *, max_leaves: int = 5_000,
                  max_pages: int = 1_000) -> dict[str, object]:
    """Bounded technical counts by leaf and page; never includes source text."""
    from mason.data.quality.profiles import PROSE_KINDS

    leaves = document.leaves()
    blocks: list[dict[str, object]] = []
    pages: dict[int, dict[str, int]] = {}
    for leaf in leaves[:max_leaves]:
        value = leaf.text or ""
        counts = {"characters": len(value), "letters": 0,
                  "replacement_chars": value.count("\ufffd"),
                  "private_use_chars": 0, "bidi_marks": 0,
                  "newlines": value.count("\n")}
        scripts: dict[str, int] = {}
        for char in value:
            code = ord(char)
            if _is_private_use(code):
                counts["private_use_chars"] += 1
            if code in _BIDI_CODEPOINTS:
                counts["bidi_marks"] += 1
            if unicodedata.category(char).startswith("L"):
                counts["letters"] += 1
                script = _script_for(code)
                scripts[script] = scripts.get(script, 0) + 1
        page = leaf.page or next((item.page for item in leaf.provenance
                                  if item.page is not None), None)
        blocks.append({"block_id": leaf.block_id, "kind": leaf.kind,
                       "page": page, "rule_version": "quality-units-1",
                       "prose_applicable": leaf.kind in PROSE_KINDS,
                       "counts": counts,
                       "scripts": {key: scripts[key] for key in sorted(scripts)}})
        if page is not None and (page in pages or len(pages) < max_pages):
            unit = pages.setdefault(page, {key: 0 for key in counts})
            for key, count in counts.items():
                unit[key] += count
    uncertain = sum(
        len(item.details.get("elements", {}).get("uncertain", ()))
        for item in document.diagnostics if item.code == "PDF_ELEMENTS")
    return {"rule_version": "quality-units-1",
            "total_leaves": len(leaves),
            "reported_leaves": len(blocks),
            "truncated": len(leaves) > max_leaves,
            "blocks": blocks,
            "pages": [{"page": page, "counts": pages[page]}
                      for page in sorted(pages)],
            "page_truncated": len(pages) >= max_pages and
                              any(block["page"] not in pages for block in blocks),
            "uncertain_pdf_elements": uncertain}


def technical_ratio(metrics: dict[str, object], granular: dict[str, object],
                    metric: str) -> dict[str, object]:
    """Return an explicit numerator/denominator; zero denominator abstains."""
    chars = metrics["characters"]
    if metric == "private_use_ratio":
        numerator, denominator = metrics["unicode"]["private_use_chars"], chars
    elif metric == "bidi_mark_ratio":
        numerator = metrics["unicode"]["bidi_marks"]
        denominator = chars
    elif metric == "unassigned_ratio":
        numerator, denominator = metrics["categories"]["unassigned"], chars
    elif metric == "uncertain_element_ratio":
        numerator = granular["uncertain_pdf_elements"]
        denominator = metrics["blocks"]["total"]
    else:
        raise ValueError("unknown technical metric")
    return {"numerator": numerator, "denominator": denominator,
            "unit": "characters" if metric != "uncertain_element_ratio"
                    else "leaf_blocks",
            "value": numerator / denominator if denominator else None,
            "not_applicable": denominator == 0}
