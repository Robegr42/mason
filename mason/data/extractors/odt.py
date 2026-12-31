"""Local ODT content.xml reading in document order with bounded ZIP/XML."""
from __future__ import annotations

from dataclasses import dataclass

from mason.data.document import (Block, Diagnostic, ExtractionResult,
                                 ExtractionState, Provenance, Severity,
                                 stable_block_id)
from .archive import ArchiveError, ArchiveLimits, SafeArchive, make_document

OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
STYLE = "{urn:oasis:names:tc:opendocument:xmlns:style:1.0}"
DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
MATH = "{urn:oasis:names:tc:opendocument:xmlns:math:1.0}"
MATHML = "{http://www.w3.org/1998/Math/MathML}"

ODT_MIMETYPE = b"application/vnd.oasis.opendocument.text"
UNSUPPORTED_LOCAL = {
    "frame", "g", "rect", "line", "custom-shape", "object", "object-ole",
    "image", "math", "annotation", "annotation-end", "forms", "tracked-changes",
    "changed-region",
}


def _failure(code: str, message: str, details: dict | None = None) -> ExtractionResult:
    return ExtractionResult(ExtractionState.FAILED, diagnostics=(
        Diagnostic(code, message, Severity.ERROR, "extract", details=details or {}),))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class _LimitExceeded(Exception):
    pass


@dataclass(frozen=True, slots=True)
class OdtExtractor:
    limits: ArchiveLimits = ArchiveLimits()
    max_nodes: int = 100_000
    max_output_chars: int = 16 * 1024 * 1024
    name = "odt"
    version = "1.0"
    formats = ("odt",)

    def __post_init__(self) -> None:
        if type(self.max_nodes) is not int or self.max_nodes < 1:
            raise ValueError("max_nodes must be positive")
        if type(self.max_output_chars) is not int or self.max_output_chars < 1:
            raise ValueError("max_output_chars must be positive")

    def available(self) -> bool:
        return True

    def extract(self, source):
        record = source.record
        if record.document_id is None:
            return _failure("DOCUMENT_ID_REQUIRED", "Source requires a document ID")
        try:
            archive = SafeArchive(source.content, self.limits)
            if archive.read("mimetype") != ODT_MIMETYPE:
                raise ArchiveError("FORMAT_MISMATCH")
            root = archive.xml("content.xml")
            if root.tag != OFFICE + "document-content":
                raise ArchiveError("DOCUMENT_CORRUPTED")
            list_styles = {}
            for tree in [root]:
                self._collect_list_styles(tree, list_styles)
            if "styles.xml" in archive.names:
                styles_root = archive.xml("styles.xml")
                self._collect_list_styles(styles_root, list_styles)
            body = root.find(OFFICE + "body")
            text_root = body.find(OFFICE + "text") if body is not None else None
            if text_root is None:
                raise ArchiveError("DOCUMENT_CORRUPTED")
            builder = _OdtBuilder(record, self, list_styles)
            try:
                blocks = builder.walk_blocks(text_root, "odt:content.xml/body[1]")
                for index, (note_element, note_locator) in enumerate(builder.notes, 1):
                    note_body = note_element.find(TEXT + "note-body")
                    if note_body is None:
                        builder.diagnostics.append(Diagnostic(
                            "ODT_NOTE_MISSING", "ODT note has no body",
                            Severity.WARNING, "extract", locator=note_locator))
                        continue
                    blocks.extend(builder.walk_blocks(note_body, note_locator))
                if builder.unsupported:
                    builder.diagnostics.append(Diagnostic(
                        "ODT_UNSUPPORTED_ELEMENT",
                        "Unsupported ODT elements were omitted",
                        Severity.WARNING, "extract",
                        details={"kinds": sorted(builder.unsupported)}))
                if root.find(".//" + TEXT + "tracked-changes") is not None:
                    builder.diagnostics.append(Diagnostic(
                        "ODT_TRACKED_CHANGES", "Tracked changes were not reconstructed",
                        Severity.WARNING, "extract"))
                if any(name.startswith(("Basic/", "Scripts/")) for name in archive.names):
                    builder.diagnostics.append(Diagnostic(
                        "ODT_MACRO_PRESENT", "ODT script parts were ignored",
                        Severity.WARNING, "extract"))
                return make_document(record, self.name, blocks, builder.diagnostics, {
                    "format": "odt", "version": self.version,
                    "profile": "odt-1",
                    "limits": {k: getattr(self.limits, k)
                               for k in self.limits.__dataclass_fields__},
                    "max_nodes": self.max_nodes,
                    "max_output_chars": self.max_output_chars,
                    "policy": "order-content-xml-1",
                })
            except _LimitExceeded:
                return _failure("RESOURCE_LIMIT", "ODT extraction exceeded a configured limit")
        except ArchiveError as exc:
            return _failure(exc.code, "ODT archive cannot be extracted")

    @staticmethod
    def _collect_list_styles(root, output: dict[str, bool]) -> None:
        for style in root.iter(TEXT + "list-style"):
            name = style.get(STYLE + "name")
            if not name:
                continue
            ordered = False
            for child in style.iter():
                if child.tag == TEXT + "list-level-style-number":
                    ordered = True
                    break
                if child.tag == TEXT + "list-level-style-bullet":
                    ordered = False
                    break
            output[name] = ordered


class _OdtBuilder:
    def __init__(self, record, extractor, list_styles):
        self.record = record
        self.extractor = extractor
        self.list_styles = list_styles
        self.diagnostics: list[Diagnostic] = []
        self.notes: list[tuple[object, str]] = []
        self.unsupported: set[str] = set()
        self.nodes = 0
        self.output_chars = 0

    def _node(self, count: int = 1) -> None:
        self.nodes += count
        if self.nodes > self.extractor.max_nodes:
            raise _LimitExceeded()

    def _text(self, value: str) -> str:
        self.output_chars += len(value)
        if self.output_chars > self.extractor.max_output_chars:
            raise _LimitExceeded()
        return value

    def block(self, kind, text, locator, children=(), attrs=None):
        provenance = (Provenance(self.record.source_id, self.record.source_revision,
                                 locator, extractor=self.extractor.name,
                                 extractor_version=self.extractor.version),)
        return Block(stable_block_id(self.record.document_id, locator),
                     kind, text, provenance, tuple(children), locator=locator,
                     attributes=attrs or {})

    def _unsupported(self, element) -> None:
        self.unsupported.add(_local(element.tag))

    def inline(self, element, locator: str) -> str:
        self._node()
        pieces: list[str] = []

        def walk(node) -> None:
            self._node()
            local = _local(node.tag)
            if node.tag in (DRAW + "frame", DRAW + "g", DRAW + "rect",
                            DRAW + "line", DRAW + "custom-shape",
                            DRAW + "object", DRAW + "object-ole",
                            DRAW + "image", MATH + "math", MATHML + "math",
                            OFFICE + "annotation", OFFICE + "annotation-end"):
                self._unsupported(node)
                return
            if node.tag == TEXT + "note":
                note_locator = (f"odt:content.xml/body[1]/"
                                f"note[{len(self.notes) + 1}]")
                self.notes.append((node, note_locator))
                citation = node.find(TEXT + "note-citation")
                if citation is not None:
                    text = self.inline(citation, note_locator + "/citation")
                    if text:
                        pieces.append(text)
                return
            if node.tag in (TEXT + "bookmark", TEXT + "bookmark-start",
                            TEXT + "bookmark-end", TEXT + "reference-mark",
                            TEXT + "reference-mark-start",
                            TEXT + "reference-mark-end", TEXT + "soft-page-break",
                            TEXT + "change", TEXT + "change-start",
                            TEXT + "change-end"):
                return
            if node.tag == TEXT + "s":
                try:
                    count = int(node.get(TEXT + "c", "1"))
                except ValueError:
                    count = 1
                pieces.append(" " * min(max(count, 1), 1024))
                return
            if node.tag == TEXT + "tab":
                pieces.append("\t")
                return
            if node.tag == TEXT + "line-break":
                pieces.append("\n")
                return
            if node.text:
                pieces.append(node.text)
            known_inline = {
                TEXT + "span", TEXT + "a", TEXT + "note-citation",
                TEXT + "ruby", TEXT + "ruby-base", TEXT + "ruby-text",
            }
            if node is not element and node.tag not in known_inline:
                self._unsupported(node)
            for child in node:
                walk(child)
                if child.tail:
                    pieces.append(child.tail)

        if element.text:
            pieces.append(element.text)
        for child in element:
            walk(child)
            if child.tail:
                pieces.append(child.tail)
        return "".join(pieces)

    def walk_blocks(self, container, prefix: str) -> list[Block]:
        blocks: list[Block] = []
        for index, child in enumerate(list(container), 1):
            self._node()
            local = _local(child.tag)
            locator = f"{prefix}/{local}[{index}]"
            if child.tag in (TEXT + "p", TEXT + "h"):
                math_nodes = [node for node in child if node.tag == MATHML + "math"]
                if (child.tag == TEXT + "p" and len(math_nodes) == 1
                        and len(child) == 1 and not (child.text or "").strip()
                        and not (math_nodes[0].tail or "").strip()):
                    from .math_markup import mathml_tokens
                    parsed = mathml_tokens(math_nodes[0])
                    if parsed is not None:
                        value, tokens = parsed
                        blocks.append(self.block(
                            "equation", self._text(value), locator,
                            attrs={"representation": "mathml_tokens_1",
                                   "tokens": tokens}))
                        continue
                text = self.inline(child, locator).strip()
                if not text:
                    self.diagnostics.append(Diagnostic(
                        "ODT_EMPTY_BLOCK_OMITTED", "Empty ODT paragraph omitted",
                        Severity.INFO, "extract", locator=locator))
                    continue
                attrs = {}
                if child.tag == TEXT + "h":
                    kind = "heading"
                    try:
                        level = int(child.get(TEXT + "outline-level", "1"))
                    except ValueError:
                        level = 1
                    attrs["level"] = min(6, max(1, level))
                else:
                    kind = "paragraph"
                style = child.get(TEXT + "style-name")
                if style:
                    attrs["style_name"] = style
                blocks.append(self.block(kind, self._text(text), locator, attrs=attrs))
            elif child.tag == TEXT + "list":
                item = self.list_block(child, locator)
                if item is not None:
                    blocks.append(item)
            elif child.tag == TABLE + "table":
                item = self.table_block(child, locator)
                if item is not None:
                    blocks.append(item)
            elif child.tag == TEXT + "section":
                blocks.extend(self.walk_blocks(child, locator))
            elif child.tag == TEXT + "tracked-changes":
                continue
            elif child.tag in (TEXT + "table-of-content", TEXT + "index-body",
                               TEXT + "illustration-index", TEXT + "alphabetical-index"):
                self._unsupported(child)
            else:
                if local in UNSUPPORTED_LOCAL:
                    self._unsupported(child)
                else:
                    self._unsupported(child)
        return blocks

    def list_block(self, element, locator: str) -> Block | None:
        style_name = element.get(TEXT + "style-name")
        ordered = bool(self.list_styles.get(style_name, False))
        items: list[Block] = []
        index = 0
        for child in list(element):
            self._node()
            if child.tag not in (TEXT + "list-item", TEXT + "list-header"):
                if _local(child.tag) in {"list-item", "list-header"}:
                    pass
                else:
                    self._unsupported(child)
                    continue
            index += 1
            item_locator = f"{locator}/list-item[{index}]"
            children = self.walk_blocks(child, item_locator)
            if children:
                items.append(self.block("list_item", None, item_locator,
                                        children=children))
        if not items:
            return None
        attrs = {"ordered": ordered}
        if style_name:
            attrs["style_name"] = style_name
        return self.block("list", None, locator, children=items, attrs=attrs)

    def _table_rows(self, container, prefix: str, header: bool = False):
        rows = []
        for index, child in enumerate(list(container), 1):
            self._node()
            locator = f"{prefix}/{_local(child.tag)}[{index}]"
            if child.tag == TABLE + "table-row":
                rows.append((child, locator, header))
            elif child.tag == TABLE + "table-header-rows":
                rows.extend(self._table_rows(child, locator, True))
            elif child.tag in (TABLE + "table-row-group", TABLE + "table-rows"):
                rows.extend(self._table_rows(child, locator, header))
            elif child.tag in (TABLE + "table-columns", TABLE + "table-column",
                               TABLE + "table-header-columns",
                               TABLE + "table-column-group"):
                continue
            else:
                self._unsupported(child)
        return rows

    def _cell_text(self, cell, cell_locator: str) -> tuple[str, list]:
        blocks = self.walk_blocks(cell, cell_locator)
        pieces = []
        for block in blocks:
            if block.children:
                inner = []
                for item in block.children:
                    if item.children:
                        inner.append(" ".join(
                            child.text or "" for child in item.leaves() if child.text))
                    elif item.text:
                        inner.append(item.text)
                text = " ".join(piece for piece in inner if piece)
            else:
                text = block.text or ""
            if text.strip():
                pieces.append(text.strip())
        return " ".join(pieces), blocks

    def table_block(self, element, locator: str) -> Block | None:
        rows = []
        table_rows = self._table_rows(element, locator)
        for row_index, (row, row_locator, header) in enumerate(table_rows, 1):
            cells = []
            column = 0
            for cell in list(row):
                self._node()
                if cell.tag == TABLE + "covered-table-cell":
                    column += 1
                    continue
                if cell.tag != TABLE + "table-cell":
                    if _local(cell.tag) in {"table-cell", "covered-table-cell"}:
                        pass
                    else:
                        self._unsupported(cell)
                    continue
                column += 1
                cell_locator = f"{row_locator}/cell[{column}]"
                text, _ = self._cell_text(cell, cell_locator)
                text = text.strip()
                if not text:
                    continue
                cells.append(self.block("table_cell", self._text(text), cell_locator,
                                        attrs={"column": column - 1}))
            if not cells:
                continue
            row_attrs = {"column_count": column}
            if header:
                row_attrs["header"] = True
            cells_tuple = tuple(cells)
            rows.append(self.block("table_row", None,
                                   f"{locator}/row[{row_index}]", cells_tuple,
                                   row_attrs))
        if not rows:
            return None
        return self.block("table", None, locator, children=rows)
