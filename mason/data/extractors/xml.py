"""Local FB2 profile and explicit field-selected generic XML extraction."""
from __future__ import annotations

from dataclasses import dataclass
import re

from mason.data.document import (Block, Diagnostic, ExtractionResult,
                                 ExtractionState, Provenance, Severity,
                                 stable_block_id)
from .archive import ArchiveError, ArchiveLimits, parse_xml_bytes, make_document

_XML_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
FB2_PROFILE = "fb2-1"
XML_FIELD_PROFILE = "fields-1"


def _failure(code: str, message: str, details: dict | None = None) -> ExtractionResult:
    return ExtractionResult(ExtractionState.FAILED, diagnostics=(
        Diagnostic(code, message, Severity.ERROR, "extract", details=details or {}),))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class _LimitExceeded(Exception):
    pass


def _xml_text(element) -> str:
    parts = []
    for part in element.itertext():
        if part:
            cleaned = " ".join(part.split())
            if cleaned:
                parts.append(cleaned)
    return " ".join(parts)


def _fb2_inline(element, unsupported: set[str]) -> str:
    pieces: list[str] = []

    def walk(node) -> None:
        local = _local(node.tag)
        if local == "image":
            unsupported.add("image")
            return
        if node.text:
            pieces.append(node.text)
        for child in node:
            walk(child)
            if child.tail:
                pieces.append(child.tail)

    walk(element)
    return " ".join("".join(pieces).split())


@dataclass(frozen=True, slots=True)
class Fb2Extractor:
    limits: ArchiveLimits = ArchiveLimits()
    max_nodes: int = 100_000
    max_output_chars: int = 16 * 1024 * 1024
    name = "fb2"
    version = "1.0"
    formats = ("fb2",)

    def __post_init__(self) -> None:
        for name in ("max_nodes", "max_output_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be positive")

    def available(self) -> bool:
        return True

    def extract(self, source):
        record = source.record
        if record.document_id is None:
            return _failure("DOCUMENT_ID_REQUIRED", "Source requires a document ID")
        if len(source.content) > self.limits.max_bytes:
            return _failure("DOCUMENT_TOO_LARGE", "FB2 exceeds configured byte limit")
        try:
            root = parse_xml_bytes(
                source.content, max_bytes=self.limits.max_xml_bytes,
                max_depth=self.limits.max_xml_depth, max_nodes=self.max_nodes)
        except ArchiveError as exc:
            return _failure(exc.code, "FB2 XML cannot be parsed")
        if _local(root.tag) != "FictionBook":
            return _failure("FORMAT_MISMATCH", "Expected FB2 FictionBook root")
        builder = _Fb2Builder(record, self)
        try:
            blocks = builder.build(root)
            if builder.unsupported:
                if "binary" in builder.unsupported:
                    builder.diagnostics.append(Diagnostic(
                        "FB2_BINARY_OMITTED", "FB2 binary attachments were omitted",
                        Severity.INFO, "extract"))
                other = sorted(builder.unsupported - {"binary"})
                if other:
                    builder.diagnostics.append(Diagnostic(
                        "FB2_UNSUPPORTED_ELEMENT",
                        "Unsupported FB2 elements were omitted",
                        Severity.WARNING, "extract", details={"kinds": other}))
            return make_document(record, self.name, blocks, builder.diagnostics, {
                "format": "fb2", "version": self.version,
                "profile": FB2_PROFILE,
                "limits": {k: getattr(self.limits, k)
                           for k in self.limits.__dataclass_fields__},
                "max_nodes": self.max_nodes,
                "max_output_chars": self.max_output_chars,
                "policy": "fictionbook-ordered-blocks-1",
            })
        except _LimitExceeded:
            return _failure("RESOURCE_LIMIT", "FB2 extraction exceeded a configured limit")


class _Fb2Builder:
    def __init__(self, record, extractor):
        self.record = record
        self.extractor = extractor
        self.diagnostics: list[Diagnostic] = []
        self.unsupported: set[str] = set()
        self.nodes = 0
        self.output_chars = 0

    def _node(self) -> None:
        self.nodes += 1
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

    def _attrs(self, role, extra=None):
        attrs = dict(extra or {})
        if role:
            attrs["role"] = role
        return attrs

    def build(self, root) -> list[Block]:
        blocks: list[Block] = []
        title = None
        for child in root:
            if _local(child.tag) == "description":
                for part in child:
                    if _local(part.tag) != "title-info":
                        continue
                    for item in part:
                        if _local(item.tag) == "book-title":
                            title = item
                            break
                    if title is not None:
                        break
            if title is not None:
                break
        if title is not None:
            value = _fb2_inline(title, self.unsupported)
            if value:
                blocks.append(self.block("heading", self._text(value),
                                         "fb2:book-title[1]",
                                         attrs={"level": 1}))
        body_index = 0
        for child in root:
            local = _local(child.tag)
            if local == "binary":
                self.unsupported.add("binary")
                continue
            if local != "body":
                continue
            body_index += 1
            name = (child.get("name") or "").lower()
            role = "notes" if "notes" in name else None
            locator = f"fb2:body[{body_index}]"
            blocks.extend(self._body(child, locator, role))
        return blocks

    def _body(self, body, locator: str, role) -> list[Block]:
        blocks: list[Block] = []
        for index, child in enumerate(list(body), 1):
            self._node()
            blocks.extend(self._child(child, f"{locator}/{_local(child.tag)}[{index}]",
                                      1, role))
        return blocks

    def _title(self, title, locator: str, level: int, role) -> list[Block]:
        blocks: list[Block] = []
        for index, child in enumerate(list(title), 1):
            self._node()
            text = _fb2_inline(child, self.unsupported)
            if not text:
                continue
            child_locator = f"{locator}/{_local(child.tag)}[{index}]"
            blocks.append(self.block("heading", self._text(text), child_locator,
                                     attrs=self._attrs(role, {"level": min(6, level)})))
        return blocks

    def _section(self, section, locator: str, depth: int, role) -> list[Block]:
        blocks: list[Block] = []
        for index, child in enumerate(list(section), 1):
            self._node()
            local = _local(child.tag)
            child_locator = f"{locator}/{local}[{index}]"
            if local == "title":
                blocks.extend(self._title(child, child_locator, depth + 1, role))
            else:
                blocks.extend(self._child(child, child_locator, depth, role))
        return blocks

    def _table(self, element, locator: str, role) -> list[Block] | None:
        rows = []
        row_elements = [child for child in element if _local(child.tag) == "tr"]
        for row_index, row in enumerate(row_elements, 1):
            self._node()
            cells = []
            column = 0
            for cell in row:
                self._node()
                if _local(cell.tag) not in {"td", "th"}:
                    self.unsupported.add(_local(cell.tag))
                    continue
                column += 1
                text = _fb2_inline(cell, self.unsupported)
                if not text:
                    continue
                cell_locator = f"{locator}/row[{row_index}]/cell[{column}]"
                cells.append(self.block(
                    "table_cell", self._text(text), cell_locator,
                    attrs={"column": column - 1}))
            if not cells:
                continue
            attrs = {"column_count": column}
            if any(_local(c.tag) == "th" for c in row):
                attrs["header"] = True
            rows.append(self.block("table_row", None,
                                   f"{locator}/row[{row_index}]", cells, attrs))
        if not rows:
            return None
        return [self.block("table", None, locator, children=rows)]

    def _child(self, child, locator: str, section_depth: int, role) -> list[Block]:
        local = _local(child.tag)
        if local == "section":
            return self._section(child, locator, section_depth + 1, role)
        if local == "title":
            return self._title(child, locator, section_depth + 1, role)
        if local in {"p", "v", "text-author", "date"}:
            text = _fb2_inline(child, self.unsupported)
            if not text:
                return []
            return [self.block("paragraph", self._text(text), locator,
                               attrs=self._attrs(role))]
        if local == "subtitle":
            text = _fb2_inline(child, self.unsupported)
            if not text:
                return []
            return [self.block("heading", self._text(text), locator,
                               attrs=self._attrs(role, {
                                   "level": min(6, section_depth + 2)}))]
        if local in {"epigraph", "cite"}:
            children = []
            for index, item in enumerate(list(child), 1):
                self._node()
                children.extend(self._child(
                    item, f"{locator}/{_local(item.tag)}[{index}]",
                    section_depth, role))
            if not children:
                text = _fb2_inline(child, self.unsupported)
                if not text:
                    return []
                return [self.block("blockquote", self._text(text), locator,
                                   attrs=self._attrs(role))]
            return [self.block("blockquote", None, locator,
                               children=children, attrs=self._attrs(role))]
        if local in {"poem", "stanza", "annotation"}:
            children = []
            for index, item in enumerate(list(child), 1):
                self._node()
                child_local = _local(item.tag)
                item_locator = f"{locator}/{child_local}[{index}]"
                if child_local == "title":
                    children.extend(self._title(item, item_locator,
                                                section_depth + 1, role))
                else:
                    children.extend(self._child(item, item_locator,
                                                section_depth, role))
            return children
        if local == "table":
            table = self._table(child, locator, role)
            return table or []
        if local == "empty-line":
            return []
        if local == "image":
            self.unsupported.add("image")
            return []
        if local == "binary":
            self.unsupported.add("binary")
            return []
        self.unsupported.add(local)
        return []


@dataclass(frozen=True, slots=True)
class XmlExtractor:
    fields: tuple[tuple[str, tuple[str, ...]], ...] = ()
    root: str | None = None
    limits: ArchiveLimits = ArchiveLimits()
    max_nodes: int = 100_000
    max_output_chars: int = 16 * 1024 * 1024
    name = "xml"
    version = "1.0"
    formats = ("xml",)

    def __post_init__(self) -> None:
        if type(self.fields) is not tuple or not self.fields:
            raise ValueError("xml extractor requires explicit fields")
        seen = set()
        for name, path in self.fields:
            if type(name) is not str or not _XML_NAME.fullmatch(name) or name in seen:
                raise ValueError("xml field names must be unique local tokens")
            seen.add(name)
            if (type(path) is not tuple or not path
                    or any(type(part) is not str or not _XML_NAME.fullmatch(part)
                           for part in path)):
                raise ValueError("xml field path must contain local element names")
        if self.root is not None and (type(self.root) is not str
                                      or not _XML_NAME.fullmatch(self.root)):
            raise ValueError("xml root must be a local element name")
        for name in ("max_nodes", "max_output_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be positive")

    def available(self) -> bool:
        return True

    def configuration(self) -> dict[str, object]:
        return {
            "format": "xml", "profile": XML_FIELD_PROFILE,
            "root": self.root,
            "fields": [{"name": name, "path": "/".join(path)}
                       for name, path in self.fields],
            "limits": {k: getattr(self.limits, k)
                       for k in self.limits.__dataclass_fields__},
            "max_nodes": self.max_nodes,
            "max_output_chars": self.max_output_chars,
            "policy": "explicit-fields-1",
        }

    def extract(self, source):
        record = source.record
        if record.document_id is None:
            return _failure("DOCUMENT_ID_REQUIRED", "Source requires a document ID")
        if len(source.content) > self.limits.max_bytes:
            return _failure("DOCUMENT_TOO_LARGE", "XML exceeds configured byte limit")
        try:
            root = parse_xml_bytes(
                source.content, max_bytes=self.limits.max_xml_bytes,
                max_depth=self.limits.max_xml_depth, max_nodes=self.max_nodes)
        except ArchiveError as exc:
            return _failure(exc.code, "XML cannot be parsed")
        if self.root is not None and _local(root.tag) != self.root:
            return _failure("XML_PROFILE_MISMATCH",
                            "XML root does not match the configured profile")
        diagnostics: list[Diagnostic] = []
        matches: list[list[object]] = [[] for _ in self.fields]
        nodes = 0
        order = 0

        def walk(element, path: tuple[str, ...]) -> None:
            nonlocal nodes, order
            nodes += 1
            if nodes > self.max_nodes:
                raise _LimitExceeded()
            order += 1
            if path:
                for index, (_name, expected) in enumerate(self.fields):
                    if path == expected:
                        matches[index].append((order, element))
            for child in element:
                walk(child, path + (_local(child.tag),))

        try:
            walk(root, ())
        except _LimitExceeded:
            return _failure("RESOURCE_LIMIT", "XML extraction exceeded a configured limit")
        events = []
        for index, (name, path) in enumerate(self.fields):
            if not matches[index]:
                diagnostics.append(Diagnostic(
                    "XML_FIELD_MISSING", "Configured XML field matched no element",
                    Severity.WARNING, "extract",
                    details={"field": name, "path": "/".join(path)}))
            for match_index, (order, element) in enumerate(matches[index], 1):
                events.append((order, index, match_index, name, path, element))
        events.sort(key=lambda item: (item[0], item[1]))
        blocks: list[Block] = []
        output_chars = 0
        for _order, field_index, match_index, name, path, element in events:
            text = _xml_text(element)
            if not text:
                diagnostics.append(Diagnostic(
                    "XML_EMPTY_FIELD_OMITTED", "Selected XML field had no text",
                    Severity.INFO, "extract",
                    details={"field": name}))
                continue
            output_chars += len(text)
            if output_chars > self.max_output_chars:
                return _failure("RESOURCE_LIMIT",
                                "XML extraction exceeded a configured limit")
            locator = f"xml:field[{field_index + 1}]/match[{match_index}]"
            provenance = (Provenance(record.source_id, record.source_revision,
                                     locator, extractor=self.name,
                                     extractor_version=self.version),)
            blocks.append(Block(
                stable_block_id(record.document_id, locator), "xml_field", text,
                provenance, (), locator=locator,
                attributes={"field": name, "path": "/".join(path)}))
        return make_document(record, self.name, blocks, diagnostics,
                             self.configuration())
