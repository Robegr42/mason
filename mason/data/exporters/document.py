"""Serializadores por documento TXT y Markdown desde DocumentIR."""
from __future__ import annotations

from dataclasses import dataclass
import re

from mason.contracts import ContractError, canonical_sha256, sha256_bytes
from mason.contracts.validation import require_hash, require_id
from mason.data.document import Block, Document

VIEW_SCHEMA_VERSION = "1.0"
TXT_VIEW_FORMAT = "txt"
TXT_VIEW_VERSION = "1"
MARKDOWN_VIEW_FORMAT = "markdown"
MARKDOWN_VIEW_VERSION = "1"
_VIEW_VERSIONS = {
    TXT_VIEW_FORMAT: TXT_VIEW_VERSION,
    MARKDOWN_VIEW_FORMAT: MARKDOWN_VIEW_VERSION,
}
_INLINE_CONTAINER_KINDS = {"paragraph", "heading", "table_cell"}
_INLINE_LEAF_KINDS = {"inline_text", "link", "code_span", "image", "math"}
_SAFE_LANGUAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$")


def _fail(code: str, message: str) -> None:
    raise ContractError(code, message)


@dataclass(frozen=True, slots=True)
class DocumentView:
    """Vista textual derivada de una revisión exacta de DocumentIR."""
    format: str
    version: str
    text: str
    view_sha256: str
    document_id: str
    revision_id: str
    derived_sha256: str
    snapshot_sha256: str
    schema_version: str = VIEW_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != VIEW_SCHEMA_VERSION:
            _fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported document view schema")
        if self.format not in _VIEW_VERSIONS:
            _fail("INVALID_VIEW", "unsupported view format")
        if self.version != _VIEW_VERSIONS[self.format]:
            _fail("INVALID_VIEW", "unsupported view serializer version")
        if type(self.text) is not str or not self.text.strip():
            _fail("EMPTY_VIEW", "document view text must be nonempty")
        try:
            self.text.encode("utf-8")
        except UnicodeEncodeError as exc:
            _fail("INVALID_UNICODE", f"document view is not valid UTF-8: {exc}")
        require_id(self.document_id, "document_id")
        require_id(self.revision_id, "revision_id")
        for name in ("view_sha256", "derived_sha256", "snapshot_sha256"):
            require_hash(getattr(self, name), name)
        if sha256_bytes(self.text.encode("utf-8")) != self.view_sha256:
            _fail("VIEW_HASH_MISMATCH", "view digest differs from text")

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "format": self.format,
            "version": self.version,
            "text": self.text,
            "sha256": self.view_sha256,
            "document_id": self.document_id,
            "revision_id": self.revision_id,
            "derived_sha256": self.derived_sha256,
            "snapshot_sha256": self.snapshot_sha256,
        }

    @classmethod
    def from_dict(cls, value: object) -> "DocumentView":
        keys = {
            "schema_version", "format", "version", "text", "sha256",
            "document_id", "revision_id", "derived_sha256", "snapshot_sha256",
        }
        if type(value) is not dict or set(value) != keys:
            _fail("INVALID_FIELDS", "view has missing or unknown fields")
        if type(value["format"]) is not str or type(value["version"]) is not str:
            _fail("INVALID_VIEW", "format and version must be strings")
        return cls(
            schema_version=value["schema_version"],
            format=value["format"],
            version=value["version"],
            text=value["text"],
            view_sha256=value["sha256"],
            document_id=value["document_id"],
            revision_id=value["revision_id"],
            derived_sha256=value["derived_sha256"],
            snapshot_sha256=value["snapshot_sha256"],
        )

    def record_ref(self) -> dict[str, str]:
        return {
            "format": self.format,
            "version": self.version,
            "sha256": self.view_sha256,
        }


class _TxtRenderer:
    def __init__(self) -> None:
        self._seen: set[str] = set()

    def _mark_leaf(self, block: Block) -> str:
        if block.block_id in self._seen:
            _fail("DUPLICATE_BLOCK", "leaf was rendered more than once")
        self._seen.add(block.block_id)
        return block.text or ""

    @staticmethod
    def _text_lines(text: str) -> list[str]:
        return text.splitlines()

    @staticmethod
    def _code_lines(text: str) -> list[str]:
        lines = text.split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        return lines

    def inline(self, block: Block) -> str:
        if block.text is not None and not block.children:
            return self._mark_leaf(block)
        if block.children:
            return "".join(self.inline(child) for child in block.children)
        return ""

    def _row_cells(self, row: Block) -> list[str]:
        cell_children = list(row.children)
        count = row.attributes.get("column_count")
        count = count if type(count) is int and count >= 0 else 0
        placed: dict[int, Block] = {}
        sequential = True
        for index, cell in enumerate(cell_children):
            if cell.kind != "table_cell":
                _fail("INVALID_VIEW_INPUT", "table_row children must be table_cell")
            column = cell.attributes.get("column")
            if type(column) is int and column >= 0:
                placed[column] = cell
                count = max(count, column + 1)
            else:
                sequential = False
                placed[index] = cell
        if sequential is False and cell_children:
            placed = {index: cell for index, cell in enumerate(cell_children)}
            count = max(count, len(cell_children))
        cells = []
        for column in range(count):
            cell = placed.get(column)
            if cell is None:
                cells.append("")
            else:
                value = self.inline(cell).replace("\n", " ")
                cells.append(value)
        return cells

    def block_lines(self, block: Block) -> list[str]:
        kind = block.kind
        if kind in _INLINE_CONTAINER_KINDS or kind in _INLINE_LEAF_KINDS:
            return self._text_lines(self.inline(block))
        if kind == "code":
            return self._code_lines(self._mark_leaf(block))
        if kind == "frontmatter":
            return self._code_lines(self._mark_leaf(block))
        if kind == "thematic_break":
            return [self._mark_leaf(block)]
        if kind == "list":
            ordered = bool(block.attributes.get("ordered", False))
            start = block.attributes.get("start", 1)
            start = start if type(start) is int else 1
            lines: list[str] = []
            for index, item in enumerate(block.children):
                if item.kind != "list_item":
                    _fail("INVALID_VIEW_INPUT", "list children must be list_item")
                item_lines = self.blocks_lines(item.children, blank=True)
                if not item_lines:
                    continue
                marker = f"{start + index}. " if ordered else "- "
                pad = " " * len(marker)
                lines.append(marker + item_lines[0])
                for line in item_lines[1:]:
                    lines.append((pad + line) if line else "")
            return lines
        if kind == "blockquote":
            child_lines = self.blocks_lines(block.children, blank=True)
            return [("  " + line) if line else "" for line in child_lines]
        if kind == "table":
            lines = []
            for row in block.children:
                if row.kind != "table_row":
                    continue
                lines.append(" | ".join(self._row_cells(row)))
            return lines
        if kind == "table_row":
            return [" | ".join(self._row_cells(block))]
        if kind in ("paragraph", "heading", "table_cell"):
            return self._text_lines(self.inline(block))
        if block.children:
            return self.blocks_lines(block.children, blank=True)
        if block.text is None:
            return []
        return self._text_lines(self._mark_leaf(block))

    def blocks_lines(self, blocks: tuple[Block, ...] | list[Block], *,
                     blank: bool = True) -> list[str]:
        groups: list[list[str]] = []
        for block in blocks:
            lines = self.block_lines(block)
            if lines:
                groups.append(lines)
        result: list[str] = []
        for index, group in enumerate(groups):
            if index and blank:
                result.append("")
            result.extend(group)
        return result

    def render(self, document: Document) -> str:
        lines = self.blocks_lines(document.blocks, blank=True)
        if not any(line.strip() for line in lines):
            _fail("EMPTY_TEXT", "document has no renderable text")
        return "\n".join(lines) + "\n"


def _escape_md_line(line: str) -> str:
    out: list[str] = []
    length = len(line)
    for index, ch in enumerate(line):
        if ch == "\\":
            out.append("\\\\")
        elif ch in "`*_[]<>~|&":
            out.append("\\" + ch)
        elif ch == "#":
            out.append("\\#")
        elif ch == "!" and index + 1 < length and line[index + 1] == "[":
            out.append("\\!")
        else:
            out.append(ch)
    escaped = "".join(out)
    if escaped:
        if escaped[0] in "#>+-=":
            escaped = "\\" + escaped
        ordered = re.match(r"^(\d+)([.)])", escaped)
        if ordered:
            escaped = ordered.group(1) + "\\" + ordered.group(2) + escaped[ordered.end():]
    return escaped


def _escape_md_text(text: str, *, in_table: bool = False) -> str:
    if in_table:
        text = text.replace("\n", " ")
    return "\n".join(_escape_md_line(line) for line in text.split("\n"))


def _md_destination(url: str) -> str:
    if not url or any(ch in "<>\n\r\t " or ord(ch) < 32 for ch in url):
        safe = "".join(ch for ch in url if ch not in "<>\n\r\t ")
        safe = safe.replace("<", "%3C").replace(">", "%3E")
        return "<" + safe + ">"
    if any(ch in "()" for ch in url):
        return "<" + url + ">"
    return url


def _md_title(title: object) -> str:
    if type(title) is not str or not title:
        return ""
    clean = "".join(ch if ch not in "\n\r\t" else " " for ch in title)
    clean = clean.replace("\\", "\\\\").replace('"', '\\"')
    return f' "{clean}"'


def _md_code_span(text: str) -> str:
    text = text.replace("\n", " ").replace("\r", " ")
    longest = 0
    run = 0
    for ch in text:
        if ch == "`":
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    fence = "`" * (longest + 1)
    needs_padding = (
        text.startswith("`") or text.endswith("`")
        or (text.startswith(" ") and text.endswith(" ") and text.strip(" ") != "")
    )
    if needs_padding:
        return fence + " " + text + " " + fence
    return fence + text + fence


class _MarkdownRenderer:
    def __init__(self) -> None:
        self._seen: set[str] = set()

    def _mark_leaf(self, block: Block) -> str:
        if block.block_id in self._seen:
            _fail("DUPLICATE_BLOCK", "leaf was rendered more than once")
        self._seen.add(block.block_id)
        return block.text or ""

    def inline(self, block: Block, *, in_table: bool = False) -> str:
        kind = block.kind
        if kind == "link":
            label = _escape_md_text(self._mark_leaf(block), in_table=in_table)
            href = block.attributes.get("href")
            if type(href) is str and href:
                return f"[{label}]({_md_destination(href)}{_md_title(block.attributes.get('title'))})"
            return label
        if kind == "image":
            alt = _escape_md_text(self._mark_leaf(block), in_table=in_table)
            src = block.attributes.get("src")
            if type(src) is str and src:
                return f"![{alt}]({_md_destination(src)}{_md_title(block.attributes.get('title'))})"
            return alt
        if kind == "code_span":
            return _md_code_span(self._mark_leaf(block))
        if block.text is not None and not block.children:
            return _escape_md_text(self._mark_leaf(block), in_table=in_table)
        if block.children:
            return "".join(self.inline(child, in_table=in_table)
                           for child in block.children)
        return ""

    def _row_matrix(self, row: Block) -> tuple[list[Block | None], list[str]]:
        cell_children = list(row.children)
        count = row.attributes.get("column_count")
        count = count if type(count) is int and count >= 0 else 0
        placed: dict[int, Block] = {}
        sequential = True
        for index, cell in enumerate(cell_children):
            if cell.kind != "table_cell":
                _fail("INVALID_VIEW_INPUT", "table_row children must be table_cell")
            column = cell.attributes.get("column")
            if type(column) is int and column >= 0:
                placed[column] = cell
                count = max(count, column + 1)
            else:
                sequential = False
                placed[index] = cell
        if sequential is False and cell_children:
            placed = {index: cell for index, cell in enumerate(cell_children)}
            count = max(count, len(cell_children))
        if count == 0 and cell_children:
            count = len(cell_children)
        cells: list[Block | None] = [placed.get(column) for column in range(count)]
        rendered = []
        for cell in cells:
            if cell is None:
                rendered.append("")
            else:
                rendered.append(self.inline(cell, in_table=True))
        return cells, rendered

    def _table_lines(self, block: Block) -> list[str]:
        rows = [row for row in block.children if row.kind == "table_row"]
        if not rows:
            return []
        matrices = [(row, *self._row_matrix(row)) for row in rows]
        width = max((len(rendered) for _, _, rendered in matrices), default=0)
        if width == 0:
            return []
        header_index = next((i for i, (row, _, _) in enumerate(matrices)
                             if row.attributes.get("header") is True), None)
        if header_index is None:
            lines = []
            for _, _, rendered in matrices:
                padded = rendered + [""] * (width - len(rendered))
                lines.append(" | ".join(padded))
            return lines
        header_row, header_cells, header_rendered = matrices[header_index]
        header_rendered = header_rendered + [""] * (width - len(header_rendered))
        aligns = []
        for column in range(width):
            cell = header_cells[column] if column < len(header_cells) else None
            align = cell.attributes.get("align") if cell is not None else None
            if align == "center":
                aligns.append(":---:")
            elif align == "right":
                aligns.append("---:")
            elif align == "left":
                aligns.append(":---")
            else:
                aligns.append("---")
        lines = [
            "| " + " | ".join(header_rendered) + " |",
            "| " + " | ".join(aligns) + " |",
        ]
        for index, (_, _, rendered) in enumerate(matrices):
            if index == header_index:
                continue
            padded = rendered + [""] * (width - len(rendered))
            lines.append("| " + " | ".join(padded) + " |")
        return lines

    def block_lines(self, block: Block) -> list[str]:
        kind = block.kind
        if kind == "heading":
            inline = self.inline(block).replace("\n", " ")
            if not inline:
                return []
            level = block.attributes.get("level")
            level = level if type(level) is int and 1 <= level <= 6 else 1
            return ["#" * level + " " + inline]
        if kind in ("paragraph", "table_cell") or kind in _INLINE_LEAF_KINDS:
            inline = self.inline(block)
            return inline.splitlines() if inline else []
        if kind == "code":
            text = self._mark_leaf(block)
            lines = text.split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            longest = max((len(match.group(0)) for match in re.finditer(r"`+", text)),
                          default=0)
            fence = "`" * max(3, longest + 1)
            language = block.attributes.get("language")
            info = language if type(language) is str and _SAFE_LANGUAGE.fullmatch(language) else ""
            return [fence + info, *lines, fence]
        if kind == "frontmatter":
            text = self._mark_leaf(block)
            lines = text.split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            return ["---", *lines, "---"]
        if kind == "thematic_break":
            return [self._mark_leaf(block) or "---"]
        if kind == "unknown":
            text = self._mark_leaf(block)
            return _escape_md_text(text).splitlines() if text else []
        if kind == "list":
            ordered = bool(block.attributes.get("ordered", False))
            start = block.attributes.get("start", 1)
            start = start if type(start) is int else 1
            lines: list[str] = []
            for index, item in enumerate(block.children):
                if item.kind != "list_item":
                    _fail("INVALID_VIEW_INPUT", "list children must be list_item")
                item_lines = self.blocks_lines(item.children, blank=True)
                if not item_lines:
                    continue
                marker = f"{start + index}. " if ordered else "- "
                pad = " " * len(marker)
                lines.append(marker + item_lines[0])
                for line in item_lines[1:]:
                    lines.append((pad + line) if line else "")
            return lines
        if kind == "blockquote":
            child_lines = self.blocks_lines(block.children, blank=True)
            return [("> " + line) if line else ">" for line in child_lines]
        if kind == "table":
            return self._table_lines(block)
        if kind == "table_row":
            _, rendered = self._row_matrix(block)
            return [" | ".join(rendered)] if rendered else []
        if block.children:
            return self.blocks_lines(block.children, blank=True)
        if block.text is None:
            return []
        text = self._mark_leaf(block)
        return _escape_md_text(text).splitlines() if text else []

    def blocks_lines(self, blocks: tuple[Block, ...] | list[Block], *,
                     blank: bool = True) -> list[str]:
        groups: list[list[str]] = []
        for block in blocks:
            lines = self.block_lines(block)
            if lines:
                groups.append(lines)
        result: list[str] = []
        for index, group in enumerate(groups):
            if index and blank:
                result.append("")
            result.extend(group)
        return result

    def render(self, document: Document) -> str:
        lines = self.blocks_lines(document.blocks, blank=True)
        if not any(line.strip() for line in lines):
            _fail("EMPTY_TEXT", "document has no renderable text")
        return "\n".join(lines) + "\n"


def render_document_view(document: Document, view_format: str) -> DocumentView:
    if not isinstance(document, Document):
        _fail("INVALID_DOCUMENT", "expected Document")
    if view_format not in _VIEW_VERSIONS:
        _fail("INVALID_VIEW_FORMAT", "unsupported document view format")
    if view_format == TXT_VIEW_FORMAT:
        text = _TxtRenderer().render(document)
        version = TXT_VIEW_VERSION
    else:
        text = _MarkdownRenderer().render(document)
        version = MARKDOWN_VIEW_VERSION
    revision = document.revision
    return DocumentView(
        format=view_format,
        version=version,
        text=text,
        view_sha256=sha256_bytes(text.encode("utf-8")),
        document_id=revision.document_id,
        revision_id=revision.revision_id,
        derived_sha256=revision.derived_sha256,
        snapshot_sha256=canonical_sha256(document.to_dict()),
    )


def render_document_txt(document: Document) -> DocumentView:
    return render_document_view(document, TXT_VIEW_FORMAT)


def render_document_markdown(document: Document) -> DocumentView:
    return render_document_view(document, MARKDOWN_VIEW_FORMAT)


def verify_document_view(document: Document, view: DocumentView) -> DocumentView:
    if not isinstance(view, DocumentView):
        _fail("INVALID_VIEW", "expected DocumentView")
    expected = render_document_view(document, view.format)
    if expected.to_dict() != view.to_dict():
        _fail("VIEW_HASH_MISMATCH", "document view differs from its snapshot")
    return view
