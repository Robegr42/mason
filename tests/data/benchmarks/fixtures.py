"""Synthetic inputs. ZIP metadata must not depend on the wall clock."""
from io import BytesIO
from zipfile import ZipFile, ZipInfo

from tests.data.curation_benchmark import legacy_cases
from tests.data.test_odt import CONTENT, odt_parts
from tests.data.test_pdf import build_pdf
from tests.data.test_pdf_layout import _columns
from tests.data.test_pdf_recovery import build_recovery_pdf, make_truetype_font
from tests.data.test_pdf_structure import _ops
from tests.data.test_structured_archives import DOCX, EPUB


def archive(parts):
    output = BytesIO()
    with ZipFile(output, "w") as z:
        for name, data in parts.items():
            member = ZipInfo(name)
            member.create_system = 3
            z.writestr(member, data)
    return output.getvalue()


def inputs():
    odt = CONTENT.split("<office:text>")[0] + (
        "<office:text><text:p>Луна</text:p><text:p>星</text:p>"
        "</office:text></office:body></office:document-content>")
    rows = {
        "verse.txt": "Luna  llena\n  sobre el río".encode(),
        "code.md": b"# Code\n\n```py\nif ok:\n    go()\n```\n",
        "active.html": b"<body><script>hidden()</script><p>Visible</p></body>",
        "mixed.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>東京 y Lima</p></body></html>'.encode(),
        "spine.epub": archive(EPUB),
        "edits.docx": archive(DOCX),
        "mixed.odt": archive(odt_parts(odt, styles=None)),
        "fields.xml": b"<catalog><book><body>Uno</body><other>Dos</other></book></catalog>",
        "fields.json": b'{"body":"Uno","other":"Dos"}',
        "fields.jsonl": b'{"body":"Uno"}\n{"body":"Tres"}',
        "fields.csv": b'body,other\n"Uno, dos",x\n',
        "fields.tsv": b"body\tother\nUno\tx\n",
        "columns.pdf": build_pdf([{"content": _columns()}]),
        "rotated.pdf": build_pdf([{"content": _columns(), "rotate": 90}]),
        "table.pdf": build_pdf([{"content": _ops((20, 220, "A | B"), (20, 198, "1 | 2"))}]),
        "note.pdf": build_pdf([{"content": _ops((20, 220, "See [1]"),
            (20, 180, "[1] Source note"), (20, 100, "$$x + y = z$$"))}]),
        "cid.pdf": build_recovery_pdf([{
            "fonts": {"F1": {"kind": "type0", "encoding": "/Identity-H",
                             "to_unicode": None,
                             "font_file": make_truetype_font([(0x41, 5), (0x4E2D, 6)])}},
            "content": b"BT /F1 12 Tf <00050006> Tj ET"}]),
        "image.pdf": build_pdf([{"image": True, "content": b"/Im0 Do"}]),
        "truncated.epub": archive(EPUB)[:-22],
    }
    for name, (pages, _) in legacy_cases().items():
        rows[name + ".pdf"] = build_pdf([{"content": _ops(*lines)} for lines in pages])
    return rows


def references(rows):
    from mason.contracts import (PermissionPurpose, PermissionStatus, SourcePermission,
                                 SourceRecord, SourceStatus, sha256_bytes)
    from .references import Leaf, Reference

    refs = []

    def add(key, profile, language, *blocks, text=None, rejection=None, group=None):
        token = f"r{len(refs) + 1:03d}"
        source = SourceRecord(
            project_id="synthetic", source_id=token, source_revision="v1",
            source_type="synthetic", source_sha256=sha256_bytes(rows[key]),
            document_id=token, status=SourceStatus.ACCEPTED, license="synthetic-fixture",
            permissions=(SourcePermission(purpose=PermissionPurpose.EVALUATION, status=PermissionStatus.ALLOWED),))
        if text is None:
            text = "\n\n".join(b.text for b in blocks).rstrip("\n") + "\n" if blocks else ""
        refs.append(Reference(key, source, key.split(".")[-1], profile, language,
                              group or token, "test", text, blocks, rejection, key == "cid.pdf"))

    add("verse.txt", "verse", "es", Leaf("Luna  llena\n  sobre el río", "text", "text:0"))
    add("code.md", "code", "en", Leaf("Code", "heading", "md:0"),
        Leaf("if ok:\n    go()\n", "code", "md:1"))
    add("active.html", "prose", "en", Leaf("Visible", "paragraph", "html:0.1"))
    add("mixed.xhtml", "prose", "mul", Leaf("東京 y Lima", "paragraph", "html:0.0.0"))
    add("spine.epub", "prose", "es",
        Leaf("Primero", "paragraph", "OPS/z.xhtml!html:0.0.0"),
        Leaf("Segundo", "paragraph", "OPS/a.xhtml!html:0.0.0"), group="book")
    add("truncated.epub", "negative", "es", rejection="DOCUMENT_CORRUPTED", group="book")
    add("edits.docx", "table", "es",
        Leaf("Antes", "paragraph", "docx:word/document.xml/body[1]"),
        Leaf("Celda", "table_cell", "docx:word/document.xml/body[2]/row[1]/cell[1]"),
        Leaf("Nuevo", "paragraph", "docx:word/document.xml/body[3]"))
    add("mixed.odt", "prose", "mul",
        Leaf("Луна", "paragraph", "odt:content.xml/body[1]/p[1]"),
        Leaf("星", "paragraph", "odt:content.xml/body[1]/p[2]"))
    add("fields.xml", "records", "es", Leaf("Uno", "xml_field", "xml:field[1]/match[1]"),
        group="records")
    for fmt, values in (("json", ["Uno"]), ("jsonl", ["Uno", "Tres"]),
                        ("csv", ["Uno, dos"]), ("tsv", ["Uno"])):
        add("fields." + fmt, "records", "es",
            *(Leaf(v, "record_field", f"records:{fmt}/record[{i}]/field[1]")
              for i, v in enumerate(values, 1)), group="records")

    def paragraphs(*texts, page=1, line=False):
        unit = "line" if line else "paragraph"
        return [Leaf(t, "pdf_line" if line else unit, f"pdf:page[{page}]:{unit}[{i}]", page)
                for i, t in enumerate(texts, 1)]

    for key in ("columns", "rotated"):
        add(key + ".pdf", "columns", "und",
            *paragraphs("I1", "I2", "D1", "D2", line=key == "rotated"), group="columns")
    add("table.pdf", "table", "und",
        *(Leaf(t, "table_cell", f"pdf:page[1]:table[1]:row[{i//2+1}]:cell[{i%2+1}]", 1)
          for i, t in enumerate("AB12")), text="A | B\n1 | 2\n")
    add("note.pdf", "technical", "en",
        Leaf("See [1]", "pdf_line", "pdf:page[1]:line[1]", 1),
        Leaf("[1] Source note", "footnote", "pdf:page[1]:line[2]", 1),
        Leaf("$$x + y = z$$", "equation", "pdf:page[1]:line[3]", 1))
    add("cid.pdf", "recovery", "mul", Leaf("A中", "pdf_page", "pdf:page[1]", 1))
    add("image.pdf", "negative", "und", rejection="PDF_NO_TEXT_LAYER")
    add("numbered_titles.pdf", "legal", "es",
        *(b for p in range(1, 4) for b in paragraphs(f"Artículo {p}", "Texto", page=p)))
    add("compound.pdf", "prose", "es", *paragraphs("teórico-práctico"))
    add("word_break.pdf", "prose", "es", *paragraphs("recuperación"))
    add("duplicate_layer.pdf", "prose", "es", *paragraphs("Texto"))
    add("bilingual.pdf", "prose", "mul", *paragraphs("Hola", "Hello"))
    return refs
