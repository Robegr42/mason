"""DOCX final-view text, tables and notes from local OOXML parts."""
from __future__ import annotations

from dataclasses import dataclass

from mason.data.document import (Block, Diagnostic, Provenance, Severity,
                                 stable_block_id)
from .archive import (ArchiveError, ArchiveLimits, SafeArchive, failure,
                      make_document, member_path)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


@dataclass(frozen=True)
class DocxExtractor:
    limits: ArchiveLimits = ArchiveLimits()
    include_headers: bool = False
    name = "docx"
    version = "1.0"
    formats = ("docx",)

    def available(self) -> bool:
        return True

    def extract(self, source):
        record = source.record
        if record.document_id is None:
            return failure("DOCUMENT_ID_REQUIRED")
        try:
            archive = SafeArchive(source.content, self.limits)
            content_types = archive.xml("[Content_Types].xml")
            if content_types is None:
                raise ArchiveError("FORMAT_MISMATCH")
            relations = archive.xml("_rels/.rels")
            office = [e for e in relations if e.get("Type", "").endswith("/officeDocument")]
            if len(office) != 1 or office[0].get("TargetMode") == "External":
                raise ArchiveError("FORMAT_MISMATCH")
            main_path = member_path("root.xml", office[0].get("Target", ""))
            main = archive.xml(main_path)
            if main.tag != W + "document":
                raise ArchiveError("DOCUMENT_CORRUPTED")
            body = main.find(W + "body")
            if body is None:
                raise ArchiveError("DOCUMENT_CORRUPTED")
            diagnostics = []
            unsupported = set()
            blocks = []
            note_refs = []
            counter = 0
            numbering = {}
            numbering_path = member_path(main_path, "numbering.xml")
            if numbering_path in archive.names:
                numbers = archive.xml(numbering_path)
                abstract = {}
                for item in numbers.findall(W + "abstractNum"):
                    value = item.find("./" + W + "lvl/" + W + "numFmt")
                    abstract[item.get(W + "abstractNumId")] = (
                        value.get(W + "val") if value is not None else "bullet")
                for item in numbers.findall(W + "num"):
                    value = item.find(W + "abstractNumId")
                    if value is not None:
                        numbering[item.get(W + "numId")] = abstract.get(value.get(W + "val"), "bullet")

            def block(kind, text, locator, children=(), attrs=None):
                provenance = (Provenance(record.source_id, record.source_revision,
                                         locator, extractor=self.name,
                                         extractor_version=self.version),)
                return Block(stable_block_id(record.document_id, locator), kind, text,
                             provenance, tuple(children), locator=locator,
                             attributes=attrs or {})

            def ptext(element):
                pieces = []
                def walk(node):
                    if node.tag in (W + "del", W + "moveFrom", W + "delText"):
                        return
                    if node.tag in (W + "t", W + "instrText"):
                        if node.tag == W + "t":
                            pieces.append(node.text or "")
                        return
                    if node.tag == W + "tab":
                        pieces.append("\t")
                    elif node.tag in (W + "br", W + "cr"):
                        pieces.append("\n")
                    elif node.tag in (W + "footnoteReference", W + "endnoteReference"):
                        if node.get(W + "id"):
                            note_refs.append(("footnote" if node.tag == W + "footnoteReference"
                                              else "endnote", node.get(W + "id")))
                    elif node.tag in (M + "oMath", M + "oMathPara"):
                        unsupported.add("OMML_mixed_or_unsupported")
                        return
                    elif node.tag in (W + "drawing", W + "pict", W + "object", W + "altChunk"):
                        unsupported.add(node.tag.rsplit("}", 1)[-1])
                    for child in node:
                        walk(child)
                walk(element)
                return "".join(pieces).strip()

            def paragraph(element, locator):
                math_nodes = [child for child in element
                              if child.tag in (M + "oMath", M + "oMathPara")]
                if math_nodes:
                    from .math_markup import omml_tokens
                    visible_others = [child for child in element
                                      if child.tag != W + "pPr" and child not in math_nodes]
                    if len(math_nodes) == 1 and not visible_others:
                        parsed = omml_tokens(math_nodes[0])
                        if parsed is not None:
                            value, tokens = parsed
                            return block("equation", value, locator,
                                         attrs={"representation": "omml_tokens_1",
                                                "tokens": tokens})
                    unsupported.add("OMML_mixed_or_unsupported")
                text = ptext(element)
                if not text:
                    return None
                style = element.find("./" + W + "pPr/" + W + "pStyle")
                style_id = style.get(W + "val", "") if style is not None else ""
                attrs = {}
                if style_id.lower().startswith("heading") and style_id[7:].isdigit():
                    kind = "heading"
                    attrs["level"] = min(6, max(1, int(style_id[7:])))
                else:
                    kind = "paragraph"
                num = element.find("./" + W + "pPr/" + W + "numPr/" + W + "numId")
                if num is not None and num.get(W + "val"):
                    attrs["numbering_id"] = num.get(W + "val")
                if style_id:
                    attrs["style_id"] = style_id
                return block(kind, text, locator, attrs=attrs)

            def table(element, locator):
                rows = []
                for ri, row in enumerate(element.findall(W + "tr"), 1):
                    cells = []
                    for ci, cell in enumerate(row.findall(W + "tc"), 1):
                        content = []
                        for child in cell:
                            if child.tag == W + "p":
                                value = ptext(child)
                                if value:
                                    content.append(value)
                            elif child.tag == W + "tbl":
                                unsupported.add("nested_table")
                        value = "\n".join(content) or " "
                        cells.append(block("table_cell", value,
                                           f"{locator}/row[{ri}]/cell[{ci}]",
                                           attrs={"column": ci - 1}))
                    if cells:
                        rows.append(block("table_row", None,
                                          f"{locator}/row[{ri}]", cells,
                                          {"column_count": len(cells)}))
                return block("table", None, locator, rows) if rows else None

            for child in body:
                if child.tag not in (W + "p", W + "tbl"):
                    if child.tag not in (W + "sectPr",):
                        unsupported.add(child.tag.rsplit("}", 1)[-1])
                    continue
                counter += 1
                locator = f"docx:{main_path}/body[{counter}]"
                item = paragraph(child, locator) if child.tag == W + "p" else table(child, locator)
                if item is not None:
                    num_id = item.attributes.get("numbering_id") if item.kind == "paragraph" else None
                    if num_id:
                        ordered = numbering.get(num_id, "bullet") not in ("bullet", "none")
                        if (blocks and blocks[-1].kind == "list" and
                            blocks[-1].attributes.get("numbering_id") == num_id):
                            previous = blocks.pop()
                            index = len(previous.children) + 1
                            list_item = block("list_item", None,
                                f"{locator}/list-item[{index}]", (item,))
                            blocks.append(block("list", None, previous.locator,
                                previous.children + (list_item,),
                                {"ordered": ordered, "numbering_id": num_id}))
                        else:
                            list_item = block("list_item", None,
                                f"{locator}/list-item[1]", (item,))
                            blocks.append(block("list", None,
                                f"{locator}/list", (list_item,),
                                {"ordered": ordered, "numbering_id": num_id}))
                    else:
                        blocks.append(item)
            # Notes are emitted once, in reference order, after the body.
            if note_refs:
                note_parts = {}
                for note_type, note_id in dict.fromkeys(note_refs):
                    notes_path = member_path(main_path, note_type + "s.xml")
                    if notes_path not in archive.names:
                        diagnostics.append(Diagnostic("DOCX_NOTE_MISSING",
                            "Referenced note part is absent", Severity.WARNING, "extract"))
                        continue
                    if note_type not in note_parts:
                        note_parts[note_type] = archive.xml(notes_path)
                    note = next((n for n in note_parts[note_type].findall(W + note_type)
                                 if n.get(W + "id") == note_id), None)
                    if note is None:
                        diagnostics.append(Diagnostic("DOCX_NOTE_MISSING",
                            "Referenced note is absent", Severity.WARNING, "extract"))
                        continue
                    text = " ".join(filter(None, (ptext(p) for p in note.findall(W + "p"))))
                    if text:
                        blocks.append(block("paragraph", text,
                            f"docx:{notes_path}/note[{note_id}]",
                            attrs={"role": note_type}))
            if self.include_headers:
                rels_path = main_path.rsplit("/", 1)
                rels_path = (rels_path[0] + "/_rels/" if len(rels_path) == 2 else "_rels/") + rels_path[-1] + ".rels"
                if rels_path in archive.names:
                    rels = archive.xml(rels_path)
                    for rel in rels:
                        if rel.get("Type", "").endswith(("/header", "/footer")) and rel.get("TargetMode") != "External":
                            path = member_path(main_path, rel.get("Target", ""))
                            root = archive.xml(path)
                            for i, p in enumerate(root.findall(W + "p"), 1):
                                value = ptext(p)
                                if value:
                                    blocks.append(block("paragraph", value,
                                        f"docx:{path}/paragraph[{i}]", attrs={"role": "header_footer"}))
            if unsupported:
                diagnostics.append(Diagnostic("DOCX_UNSUPPORTED_ELEMENT",
                    "Unsupported OOXML element omitted", Severity.WARNING, "extract",
                    details={"kinds": sorted(unsupported)}))
            if any(name.lower().endswith("vbaproject.bin") for name in archive.names):
                diagnostics.append(Diagnostic("DOCX_MACRO_PRESENT",
                    "Macro part was ignored and not executed", Severity.WARNING, "extract"))
            return make_document(record, self.name, blocks, diagnostics, {
                "format": "docx", "version": self.version,
                "include_headers": self.include_headers,
                "limits": {k: getattr(self.limits, k) for k in self.limits.__dataclass_fields__},
                "policy": "final-view-1"})
        except ArchiveError as exc:
            return failure(exc.code)
