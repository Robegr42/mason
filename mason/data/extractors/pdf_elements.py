"""Conservative, text-anchored PDF elements over already aligned layout lines."""
from __future__ import annotations

from dataclasses import dataclass
from collections import Counter
import re

from mason.contracts import ContractError, canonical_sha256
from mason.data.document import Block, stable_block_id

POLICY_VERSION = "pdf-elements-2"
MAX_LINES_PER_PAGE = 2_000
MAX_TABLE_ROWS = 100
MAX_COLUMNS = 16

_NOTE = re.compile(r"^\[(\d{1,3})\]\s+\S")
_CAPTION = re.compile(r"^(Figure|Fig\.|Table)\s+(\d{1,3})\s*[:.]\s+\S", re.I)
_EQUATION = re.compile(r"^\$\$.+\$\$$")


@dataclass(frozen=True, slots=True)
class ElementResult:
    blocks: tuple[Block, ...]
    pages_processed: int
    pages_abstained: int
    tables: int
    footnotes: int
    captions: int
    equations: int
    uncertain: tuple[dict[str, object], ...]

    def summary(self) -> dict[str, object]:
        return {"policy_version": POLICY_VERSION,
                "pages_processed": self.pages_processed,
                "pages_abstained": self.pages_abstained,
                "tables": self.tables, "footnotes": self.footnotes,
                "captions": self.captions, "equations": self.equations,
                "uncertain": list(self.uncertain)}


def _split_row(line: Block) -> list[str] | None:
    text = line.text or ""
    if "|" not in text or "\n" in text:
        return None
    body = text.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    parts = body.split("|")
    if not 2 <= len(parts) <= MAX_COLUMNS or any(not part.strip() for part in parts):
        return None
    return [part.strip() for part in parts]


def _uncertain(line: Block, reason: str) -> tuple[Block, dict[str, object]]:
    item = Block(line.block_id, line.kind, line.text, line.provenance,
                 line.children, line.partial, page=line.page,
                 locator=line.locator,
                 attributes={**line.attributes, "element_uncertain": reason})
    return item, {"locator": line.locator, "block_id": line.block_id,
                  "text_sha256": canonical_sha256({"text": line.text}),
                  "reason": reason}


def classify_pages(blocks: tuple[Block, ...], document_id: str) -> ElementResult:
    """Consume explicit row delimiters and anchored labels, never inferred cells."""
    output: list[Block] = []
    counts = {"tables": 0, "footnotes": 0, "captions": 0, "equations": 0}
    uncertain: list[dict[str, object]] = []
    processed = abstained = 0
    for page in blocks:
        if (page.kind != "pdf_page" or not page.children
                or not page.attributes.get("layout_policy")
                or len(page.children) > MAX_LINES_PER_PAGE
                or any(child.kind != "pdf_line" for child in page.children)):
            output.append(page)
            abstained += 1
            continue
        processed += 1
        lines = page.children
        page_texts = [line.text or "" for line in lines]
        note_labels = Counter(match[1] for text in page_texts
                              if (match := _NOTE.match(text)))
        caption_labels = Counter((match[1].casefold(), match[2])
                                 for text in page_texts
                                 if (match := _CAPTION.match(text)))
        children: list[Block] = []
        i = 0
        while i < len(lines):
            line = lines[i]
            parts = _split_row(line)
            if parts is not None:
                run = []
                while i + len(run) < len(lines) and len(run) < MAX_TABLE_ROWS:
                    current = lines[i + len(run)]
                    cells = _split_row(current)
                    if cells is None or len(cells) != len(parts) or (
                            run and current.attributes.get("column") !=
                            run[0][0].attributes.get("column")):
                        break
                    run.append((current, cells))
                # A literal delimiter repeated on distinct baselines is the
                # only supported cell boundary; geometry never creates one.
                boxes = [item.provenance[0].bbox for item, _ in run]
                distinct_rows = (len(run) >= 2 and all(box is not None for box in boxes)
                                 and all(b[1] > a[3] for a, b in zip(boxes, boxes[1:]))
                                 and max(box[0] for box in boxes)
                                 - min(box[0] for box in boxes) <= 3)
                if distinct_rows:
                    locator = f"{page.locator}:table[{counts['tables'] + 1}]"
                    rows = []
                    for ri, (source, values) in enumerate(run, 1):
                        row_locator = f"{locator}:row[{ri}]"
                        cells = []
                        for ci, value in enumerate(values):
                            cell_locator = f"{row_locator}:cell[{ci + 1}]"
                            cells.append(Block(
                                stable_block_id(document_id, cell_locator),
                                "table_cell", value, source.provenance,
                                page=page.page, locator=cell_locator,
                                attributes={"column": ci,
                                            "source_line_id": source.block_id}))
                        rows.append(Block(
                            stable_block_id(document_id, row_locator),
                            "table_row", None, source.provenance, tuple(cells),
                            page=page.page, locator=row_locator,
                            attributes={"column_count": len(values),
                                        "source_line_id": source.block_id,
                                        "source_text": source.text}))
                    children.append(Block(
                        stable_block_id(document_id, locator), "table", None,
                        tuple(source.provenance[0] for source, _ in run),
                        tuple(rows), page=page.page, locator=locator,
                        attributes={"source_line_ids": [source.block_id for source, _ in run],
                                    "boundary": "literal_pipe"}))
                    counts["tables"] += 1
                    i += len(run)
                    continue
                marked, report = _uncertain(line, "table_rows_unverified")
                children.append(marked)
                uncertain.append(report)
                i += 1
                continue
            note = _NOTE.match(line.text or "")
            caption = _CAPTION.match(line.text or "")
            equation = _EQUATION.match(line.text or "")
            kind = None
            anchor = None
            if note:
                marker = f"[{note[1]}]"
                candidates = [other for other in lines
                              if marker in (other.text or "")
                              and not _NOTE.match(other.text or "")]
                if note_labels[note[1]] == 1 and len(candidates) == 1:
                    anchor = candidates[0].block_id
                kind = "footnote" if anchor else None
            elif caption:
                label = re.compile(r"(?<!\w)" + re.escape(caption[1]) +
                                   r"\s+" + caption[2] + r"(?!\w)", re.I)
                candidates = [other for other in lines
                              if other is not line and label.search(other.text or "")]
                if (caption_labels[(caption[1].casefold(), caption[2])] == 1
                        and len(candidates) == 1):
                    anchor = candidates[0].block_id
                kind = "caption" if anchor else None
            elif equation:
                kind = "equation"
            # A consumed table row has no line ID in the final page tree.
            # Abstain rather than inventing a location inside a cell.
            if anchor and _split_row(candidates[0]) is not None:
                anchor = kind = None
            if kind:
                children.append(Block(
                    line.block_id, kind, line.text, line.provenance,
                    page=page.page, locator=line.locator,
                    attributes={**line.attributes, "representation": "literal_text",
                                **({"anchor_block_id": anchor} if anchor else {})}))
                counts[{"footnote": "footnotes", "caption": "captions",
                        "equation": "equations"}[kind]] += 1
            elif note or caption or (line.text or "").startswith("$$"):
                marked, report = _uncertain(line, "anchor_or_formula_unverified")
                children.append(marked)
                uncertain.append(report)
            else:
                children.append(line)
            i += 1
        anchor_ids = {child.attributes["anchor_block_id"] for child in children
                      if "anchor_block_id" in child.attributes}
        children = [Block(child.block_id, child.kind, child.text,
                          child.provenance, child.children, child.partial,
                          page=child.page, locator=child.locator,
                          attributes={**child.attributes, "element_anchor": True})
                    if child.block_id in anchor_ids else child for child in children]
        output.append(Block(page.block_id, page.kind, page.text, page.provenance,
                            tuple(children), page=page.page, locator=page.locator,
                            attributes={**page.attributes,
                                        "elements_policy": POLICY_VERSION}))
    return ElementResult(tuple(output), processed, abstained,
                         counts["tables"], counts["footnotes"],
                         counts["captions"], counts["equations"], tuple(uncertain))


def validate_document_elements(document) -> None:
    """Check source line use and exact links in a stored elements snapshot."""
    def fail(code: str, message: str) -> None:
        raise ContractError(code, message)

    for page in document.blocks:
        if page.attributes.get("elements_policy") not in {"pdf-elements-1", POLICY_VERSION}:
            continue
        ids = {block.block_id for block in page.children}
        used: set[str] = set()
        for block in page.children:
            anchor = block.attributes.get("anchor_block_id")
            if anchor is not None and anchor not in ids:
                fail("INVALID_DOCUMENT", "PDF element anchor is missing")
            sources = block.attributes.get("source_line_ids", ())
            if block.kind == "table":
                if len(block.children) < 2 or not 2 <= len(block.children[0].children) <= MAX_COLUMNS:
                    fail("INVALID_DOCUMENT", "PDF table shape is invalid")
                if len(sources) != len(block.children):
                    fail("INVALID_DOCUMENT", "PDF table receipt count differs")
                for row, source_id in zip(block.children, sources):
                    if row.kind != "table_row" or row.attributes.get("source_line_id") != source_id:
                        fail("INVALID_DOCUMENT", "PDF table row receipt differs")
                    values = [cell.text for cell in row.children]
                    if (len(values) != row.attributes.get("column_count")
                            or any(cell.kind != "table_cell" or
                                   cell.attributes.get("source_line_id") != source_id or
                                   cell.attributes.get("column") != index
                                   for index, cell in enumerate(row.children))
                            or _split_row(Block(source_id, "pdf_line",
                                               row.attributes.get("source_text"),
                                               row.provenance)) != values):
                        fail("INVALID_DOCUMENT", "PDF table cells differ from source text")
            elif block.kind == "paragraph":
                sources = block.attributes.get("source_line_ids", ())
            elif block.kind == "pdf_line":
                sources = (block.block_id,)
            for source_id in sources:
                if source_id in used:
                    fail("INVALID_DOCUMENT", "PDF source line was consumed twice")
                used.add(source_id)
