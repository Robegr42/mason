"""Conservative PDF paragraphs and local repeated-layer suppression."""
from __future__ import annotations

from dataclasses import dataclass
import re

from mason.contracts import canonical_sha256
from mason.data.document import Block, stable_block_id

POLICY_VERSION = "pdf-structure-2"
_PAGE_NUMBER = re.compile(
    r"(?:(?:página|pág\.?|page|p\.)\s*)?\d+(?:\s*(?:de|of|/)\s*\d+)?")
# Only join a narrow set of morphological endings. A line edge alone is
# insufficient evidence that an ASCII hyphen is discretionary.
_SUFFIX = re.compile(r"^(?:ción|ciones|mente|miento|mientos)\b")
_NON_PROSE = re.compile(r"^(?:[-*•]|\d+[.)])\s")


@dataclass(frozen=True, slots=True)
class StructureResult:
    blocks: tuple[Block, ...]
    pages_structured: int
    pages_abstained: int
    paragraphs: int
    suppressed: tuple[dict[str, object], ...]
    joined_lines: int
    dehyphenated: int

    def summary(self) -> dict[str, object]:
        return {"policy_version": POLICY_VERSION,
                "pages_structured": self.pages_structured,
                "pages_abstained": self.pages_abstained,
                "paragraphs": self.paragraphs,
                "suppressed": list(self.suppressed),
                "joined_lines": self.joined_lines,
                "dehyphenated": self.dehyphenated}


def _margin_key(block: Block, page: Block) -> tuple[str, str] | None:
    if block.kind != "pdf_line" or block.text is None:
        return None
    box = block.provenance[0].bbox
    height = page.attributes.get("page_height")
    if box is None or not isinstance(height, (float, int)) or height <= 0:
        return None
    if box[1] <= height*.18:
        zone = "header"
    elif box[3] >= height*.82:
        zone = "footer"
    else:
        return None
    normalized = " ".join(block.text.split()).casefold()
    if _PAGE_NUMBER.fullmatch(normalized):
        normalized = re.sub(r"\d+", "#", normalized)
    elif any(char.isdigit() for char in normalized):
        return None
    if not normalized or len(normalized) > 160:
        return None
    return zone, normalized


def _overlap(a: Block, b: Block) -> bool:
    if a.kind != "pdf_line" or b.kind != "pdf_line":
        return False
    aa, bb = a.provenance[0].bbox, b.provenance[0].bbox
    if aa is None or bb is None or a.text != b.text:
        return False
    return all(abs(x-y) <= 1 for x, y in zip(aa, bb))


def _receipt(block: Block, reason: str) -> dict[str, object]:
    return {"locator": block.locator, "block_id": block.block_id,
            "text_sha256": canonical_sha256({"text": block.text}),
            "bbox": list(block.provenance[0].bbox), "reason": reason}


def _protected_line(block: Block) -> bool:
    return (block.kind != "pdf_line" or
            bool(block.attributes.get("element_anchor")) or
            bool(block.attributes.get("element_uncertain")) or
            bool(_NON_PROSE.match(block.text or "")))


def structure_pages(blocks: tuple[Block, ...], document_id: str) -> StructureResult:
    """Transform only pages whose layout was ordered; keep source receipts."""
    eligible = [page for page in blocks if page.kind == "pdf_page"
                and page.children and page.attributes.get("layout_policy")
                and not page.provenance[0].attributes.get("rotation")]
    eligible_ids = {id(page) for page in eligible}
    total_pages = len(blocks)
    margin_pages: dict[tuple[str, str], dict[int, tuple[float, float]]] = {}
    for page in eligible:
        for line in page.children:
            if _protected_line(line):
                continue
            key = _margin_key(line, page)
            if key is not None:
                box = line.provenance[0].bbox
                margin_pages.setdefault(key, {})[page.page] = (
                    box[0] / page.attributes["page_width"],
                    box[1] / page.attributes["page_height"])
    repeated = {
        key for key, pages in margin_pages.items()
        if total_pages >= 3 and len(pages) >= 3
        and len(pages)*4 >= total_pages*3
        and max(x for x, _ in pages.values()) - min(x for x, _ in pages.values()) <= .05
        and max(y for _, y in pages.values()) - min(y for _, y in pages.values()) <= .03
    }
    output: list[Block] = []
    suppressed: list[dict[str, object]] = []
    paragraph_count = joined = dehyphenated = 0
    for page in blocks:
        if id(page) not in eligible_ids:
            output.append(page)
            continue
        kept: list[Block] = []
        for line in page.children:
            if _protected_line(line):
                kept.append(line)
                continue
            key = _margin_key(line, page)
            if key in repeated:
                suppressed.append(_receipt(line, key[0]))
            elif any(_overlap(line, prior) for prior in kept):
                suppressed.append(_receipt(line, "duplicate_layer"))
            else:
                kept.append(line)
        if not kept:
            # A structured page cannot have zero readable leaves. Retain the
            # layout page and report no suppression for this page.
            output.append(page)
            suppressed = [item for item in suppressed
                          if not item["locator"].startswith(page.locator + ":")]
            continue
        groups: list[list[Block]] = []
        for line in kept:
            if not groups:
                groups.append([line])
                continue
            last = groups[-1][-1]
            if _protected_line(last) or _protected_line(line):
                groups.append([line])
                continue
            old_box = last.provenance[0].bbox
            new_box = line.provenance[0].bbox
            same_col = last.attributes.get("column") == line.attributes.get("column")
            gap = new_box[1] - old_box[1]
            height = max(1.0, old_box[3]-old_box[1])
            page_width = page.attributes.get("page_width", 0)
            short_verse_like = (old_box[2] < page_width*.5
                                and new_box[2] < page_width*.5
                                and not last.text.endswith("-"))
            if (same_col and -.3*height <= gap <= 1.8*height
                    and not short_verse_like
                    and not _protected_line(last)
                    and not _protected_line(line)):
                groups[-1].append(line)
            else:
                groups.append([line])
        paragraphs: list[Block] = []
        for group in groups:
            if len(group) == 1 and (group[0].kind != "pdf_line" or
                                    group[0].attributes.get("element_anchor") or
                                    group[0].attributes.get("element_uncertain")):
                paragraphs.append(group[0])
                continue
            text = group[0].text
            decisions: list[str] = []
            for previous, current in zip(group, group[1:]):
                prior_box = previous.provenance[0].bbox
                page_width = page.attributes.get("page_width", 0)
                edge = (text.endswith("-") and current.text[:1].islower()
                        and prior_box[2] >= page_width*.65)
                cut = edge and _SUFFIX.match(current.text)
                if cut:
                    text = text[:-1] + current.text.lstrip()
                    dehyphenated += 1
                    decisions.append("dehyphenated")
                elif edge:
                    text += current.text
                    decisions.append("hyphen_preserved")
                else:
                    text += " " + current.text.lstrip()
                    decisions.append("joined")
                joined += 1
            index = len(paragraphs)+1
            locator = f"{page.locator}:paragraph[{index}]"
            paragraphs.append(Block(
                stable_block_id(document_id, locator),
                "paragraph", text,
                tuple(line.provenance[0] for line in group),
                page=page.page, locator=locator,
                attributes={"source_line_ids": [line.block_id for line in group],
                            "rules": decisions, "column": group[0].attributes.get("column")}))
        paragraph_count += len(paragraphs)
        output.append(Block(page.block_id, page.kind, None, page.provenance,
                            tuple(paragraphs), page=page.page,
                            locator=page.locator,
                            attributes={**page.attributes,
                                        "structure_policy": POLICY_VERSION}))
    return StructureResult(tuple(output),
                           sum(page.attributes.get("structure_policy") == POLICY_VERSION
                               for page in output),
                           len(blocks)-sum(page.attributes.get("structure_policy") == POLICY_VERSION
                                           for page in output),
                           paragraph_count, tuple(suppressed), joined,
                           dehyphenated)
