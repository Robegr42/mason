import builtins
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.request

from mason.contracts import (ContractError, EvidenceSpan, PermissionPurpose,
                             PermissionStatus, SourcePermission, SourceRecord,
                             SourceStatus, SpanCoverage, exact_text_sha256,
                             sha256_bytes)
from mason.data import (Document, ExtractionState, HtmlExtractor, HtmlExtractionConfig,
                        InventoryRequest, MarkdownExtractor, PlaintextExtractor,
                        SnapshotStore, Source, SplitAssignment, XhtmlExtractor,
                        evaluate_quality, inventory, iter_jsonl_records,
                        load_config_data, load_config_yaml, load_report_entries,
                        render_document_markdown, render_document_txt,
                        resolve_span, run_pipeline, verify_document_view,
                        verify_run)


def make_record(raw: bytes, document_id: str = "doc-html", *,
                permissions=None, source_type: str = "text") -> SourceRecord:
    return SourceRecord(
        project_id="proj1",
        source_id=f"s-{document_id}",
        source_revision="v1",
        source_type=source_type,
        source_sha256=sha256_bytes(raw),
        document_id=document_id,
        permissions=permissions or (),
        status=SourceStatus.ACCEPTED,
    )


def training_permission():
    return (SourcePermission(purpose=PermissionPurpose.TRAINING,
                             status=PermissionStatus.ALLOWED),)


def extract(text: str, *, extractor=None, permissions=None,
            document_id="doc-html"):
    raw = text.encode("utf-8")
    record = make_record(raw, document_id, permissions=permissions)
    return (extractor or HtmlExtractor()).extract(Source(record, raw))


def find_blocks(blocks, kind):
    found = []
    for block in blocks:
        if block.kind == kind:
            found.append(block)
        found.extend(find_blocks(block.children, kind))
    return found


def leaf_texts(blocks):
    return [leaf.text for leaf in _leaves(blocks)]


def _leaves(blocks):
    result = []
    for block in blocks:
        if block.children:
            result.extend(_leaves(block.children))
        else:
            result.append(block)
    return result


BOOK_HTML = '''<!DOCTYPE html>
<html lang="es">
<head><title>Capítulo</title><style>p { color: red; }</style></head>
<body>
<article>
  <header><h1>Capítulo 😀</h1><p class="lead">Introducción &amp; prólogo.</p></header>
  <p>Párrafo con <a href="https://example.com/fuente">enlace</a>, <em>énfasis</em>,
  <code>x  =  1</code> y <img src="fig.png" alt="figura">.</p>
  <ol start="3"><li>Primero<ul><li>Anidado</li></ul></li><li>Segundo</li></ol>
  <blockquote><p>Cita con <strong>texto</strong>.</p></blockquote>
  <table><caption>Datos</caption><thead><tr><th>Col A</th><th align="right">Col B</th></tr></thead>
  <tbody><tr><td>1</td><td>2</td></tr></tbody></table>
  <pre><code class="language-python">def f():
    return 1
</code></pre>
  <aside class="footnote">Nota al pie: עברית 日本語 ✨</aside>
</article>
</body>
</html>'''

PAGE_HTML = '''<!DOCTYPE html>
<html><head><title>Portal</title><script>window.x = 1;</script><style>.x {}</style></head>
<body>
  <header><a href="/">Portal Logo</a><form><input type="search"><button>Buscar</button></form></header>
  <nav><ul><li>Inicio</li><li>Actualidad</li></ul></nav>
  <nav class="menu"><a href="/a">Repetido</a></nav>
  <main><article>
    <header><h1>Noticia real</h1></header>
    <p>Contenido <a href="https://example.org/nota">fuente</a>.</p>
    <aside class="footnote">Nota fiel.</aside>
  </article></main>
  <aside>Publicidad lateral</aside>
  <footer>Pie y cookies</footer>
  <div class="cookie-banner">Aceptar cookies</div>
  <script>alert('no')</script><style>body { color: black; }</style>
  <iframe src="https://example.net/frame">Marco</iframe>
  <template>Plantilla oculta</template>
  <button>Compartir</button><input value="campo">
</body></html>'''


def _config_yaml(*, formats='["html", "xhtml"]', profile="document",
                 include='["*.html", "*.htm", "*.xhtml"]',
                 text_format="markdown", training=True,
                 html_options=None) -> str:
    if html_options is None:
        html_options = ("html" in formats or "xhtml" in formats)
    html_block = ""
    if html_options:
        html_block = f"""    html:
      profile: "{profile}"
      max_nodes: 10000
      max_depth: 32
      max_attributes: 32
      max_attribute_chars: 2048
      max_entities: 10000
      max_output_chars: 1048576
      max_link_chars: 1024
"""
    return f'''schema_version: "1.1"
project:
  id: "proj1"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: {include}
data_curation:
  extraction:
    allow_partial_documents: false
    formats: {formats}
{html_block}  views:
    document_ir:
      enabled: true
    training_corpus:
      enabled: {str(training).lower()}
      output:
        format: "jsonl"
        text_format: "{text_format}"
        compression: "none"
        include_metadata: true
        max_record_bytes: 33554432
'''


class HtmlExtractorTests(unittest.TestCase):
    def assertCode(self, code, fn):
        with self.assertRaises(ContractError) as ctx:
            fn()
        self.assertEqual(ctx.exception.code, code)
        return ctx.exception

    def test_book_fixture_preserves_order_structure_and_views(self):
        record = make_record(BOOK_HTML.encode("utf-8"),
                             permissions=(SourcePermission(
                                 purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                                 status=PermissionStatus.ALLOWED),))
        source = Source(record, BOOK_HTML.encode("utf-8"))
        result = HtmlExtractor().extract(source)
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        document = result.document
        self.assertEqual([block.kind for block in document.blocks], [
            "heading", "paragraph", "paragraph", "list", "blockquote",
            "paragraph", "table", "code", "paragraph",
        ])
        self.assertEqual(document.blocks[0].text, "Capítulo 😀")
        self.assertEqual(document.blocks[0].attributes, {"level": 1})
        paragraph = document.blocks[2]
        children = [(child.kind, child.text) for child in paragraph.children]
        self.assertEqual(children, [
            ("inline_text", "Párrafo con "),
            ("link", "enlace"),
            ("inline_text", ", énfasis, "),
            ("code_span", "x  =  1"),
            ("inline_text", " y "),
            ("image", "figura"),
            ("inline_text", "."),
        ])
        self.assertEqual(paragraph.children[1].attributes["href"],
                         "https://example.com/fuente")
        self.assertEqual(paragraph.children[5].attributes["src"], "fig.png")
        ordered = document.blocks[3]
        self.assertEqual(ordered.attributes, {"ordered": True, "start": 3})
        self.assertEqual(leaf_texts(ordered.children), [
            "Primero", "Anidado", "Segundo",
        ])
        self.assertEqual(document.blocks[4].children[0].text, "Cita con texto.")
        caption = document.blocks[5]
        self.assertEqual(caption.text, "Datos")
        table = document.blocks[6]
        rows = table.children
        self.assertEqual(rows[0].attributes,
                         {"header": True, "column_count": 2})
        self.assertEqual([[cell.text for cell in row.children] for row in rows],
                         [["Col A", "Col B"], ["1", "2"]])
        self.assertEqual(rows[0].children[1].attributes["align"], "right")
        code = document.blocks[7]
        self.assertEqual(code.text, "def f():\n    return 1\n")
        self.assertEqual(code.attributes, {"language": "python"})
        note = document.blocks[8]
        self.assertEqual(note.text, "Nota al pie: עברית 日本語 ✨")
        # Cada bloque tiene localizador estable y procedencia del extractor.
        locators = []
        for leaf in document.leaves():
            locators.append(leaf.locator)
            provenance = leaf.provenance[0]
            self.assertEqual(provenance.locator, leaf.locator)
            self.assertEqual(provenance.extractor, "html")
            self.assertEqual(provenance.extractor_version, "1.0")
            self.assertTrue(provenance.locator.startswith("html:"))
        self.assertEqual(len(locators), len(set(locators)))
        codes = [diag.code for diag in document.diagnostics]
        self.assertIn("HTML_PARSED", codes)
        self.assertIn("HTML_EXCLUDED_CONTENT", codes)
        self.assertFalse(any(d.severity.value in {"error", "fatal"}
                             for d in document.diagnostics))
        # Snapshot y vistas derivadas del mismo IR, sin reextraer el original.
        snapshot = document.snapshot()
        restored = Document.from_snapshot(snapshot)
        self.assertEqual(restored, document)
        txt = render_document_txt(restored)
        md = render_document_markdown(restored)
        self.assertEqual(verify_document_view(restored, txt), txt)
        self.assertEqual(verify_document_view(restored, md), md)
        self.assertEqual(txt.revision_id, document.revision.revision_id)
        for marker in ("Capítulo 😀", "Párrafo con", "enlace", "figura",
                       "Cita con texto.", "Datos", "Col A", "def f():",
                       "return 1", "Nota al pie: עברית 日本語 ✨"):
            self.assertEqual(txt.text.count(marker), 1, (marker, txt.text))
            self.assertEqual(md.text.count(marker), 1, (marker, md.text))
        self.assertNotIn("https://example.com/fuente", txt.text)
        self.assertIn("https://example.com/fuente", md.text)
        self.assertIn("# Capítulo 😀", md.text)
        self.assertIn("```python\ndef f():\n    return 1\n```", md.text)
        # Un span resuelve sobre la hoja exacta del snapshot, no sobre HTML crudo.
        paragraph_leaf = find_blocks(restored.blocks, "paragraph")[0]
        self.assertEqual(paragraph_leaf.text, "Introducción & prólogo.")
        excerpt = "prólogo"
        start = paragraph_leaf.text.index(excerpt)
        span = EvidenceSpan(
            span_id="span-html", source_id=record.source_id,
            source_revision=record.source_revision,
            document_id=record.document_id,
            revision_id=restored.revision.revision_id,
            derived_sha256=restored.revision.derived_sha256,
            block_id=paragraph_leaf.block_id, offset_start=start,
            offset_end=start + len(excerpt),
            excerpt_sha256=exact_text_sha256(excerpt), excerpt=excerpt,
            coverage=SpanCoverage.PARTIAL_BLOCK,
            locator=paragraph_leaf.locator,
        )
        self.assertEqual(resolve_span(
            "proj1", record, restored, span,
            PermissionPurpose.CONSTITUTIONAL_SOURCES), excerpt)
        # Misma entrada y configuración -> misma revisión; cambio de perfil o
        # texto -> revisión y config distintos; el capítulo no pierde texto
        # bajo el perfil article opt-in.
        again = HtmlExtractor().extract(source).document
        self.assertEqual(again.revision, restored.revision)
        article = HtmlExtractor(profile="article").extract(source).document
        self.assertEqual(leaf_texts(article.blocks), leaf_texts(restored.blocks))
        self.assertNotEqual(article.revision.revision_id,
                            restored.revision.revision_id)
        self.assertNotEqual(article.revision.config_sha256,
                            restored.revision.config_sha256)
        changed_raw = BOOK_HTML.replace("Capítulo 😀", "Capítulo 😀!").encode()
        changed = HtmlExtractor().extract(Source(
            make_record(changed_raw), changed_raw)).document
        self.assertNotEqual(changed.revision.revision_id,
                            restored.revision.revision_id)

    def test_article_profile_is_opt_in_and_excludes_navigation_noise(self):
        page = PAGE_HTML.encode("utf-8")
        page_record = make_record(page, "page")
        page_source = Source(page_record, page)
        document = HtmlExtractor(profile="document").extract(page_source).document
        article = HtmlExtractor(profile="article").extract(page_source).document
        document_text = "\n".join(leaf_texts(document.blocks))
        article_text = "\n".join(leaf_texts(article.blocks))
        self.assertIn("Portal Logo", document_text)
        self.assertIn("Inicio", document_text)
        self.assertIn("Publicidad lateral", document_text)
        self.assertIn("Pie y cookies", document_text)
        self.assertIn("Aceptar cookies", document_text)
        for marker in ("Noticia real", "Contenido", "fuente", "Nota fiel."):
            self.assertIn(marker, document_text)
            self.assertEqual(article_text.count(marker), 1, article_text)
            self.assertIn(marker, article_text)
        for forbidden in ("Portal Logo", "Buscar", "Inicio", "Actualidad",
                          "Repetido", "Publicidad lateral", "Pie y cookies",
                          "Aceptar cookies", "alert('no')", "window.x",
                          "body {", "Marco", "Plantilla oculta", "Compartir",
                          "campo"):
            self.assertNotIn(forbidden, article_text, forbidden)
        article_view = render_document_txt(article)
        for forbidden in ("Inicio", "Actualidad", "Pie y cookies",
                          "Aceptar cookies"):
            self.assertNotIn(forbidden, article_view.text)
        excluded_diag = next(d for d in article.diagnostics
                             if d.code == "HTML_EXCLUDED_CONTENT")
        counts = excluded_diag.details["counts"]
        for category in ("article_nav", "article_chrome", "article_aside",
                         "article_class", "head", "script", "style",
                         "embedded", "template", "control"):
            self.assertGreaterEqual(counts.get(category, 0), 1, category)
        # No hay texto duplicado entre padres e hijos ni en el snapshot.
        self.assertEqual(article_text.count("Noticia real"), 1)
        self.assertEqual(article_text.count("Contenido"), 1)
        # El contenido excluido no aparece en el snapshot serializado.
        snapshot_text = json.dumps(article.to_dict(), ensure_ascii=False)
        for forbidden in ("Portal Logo", "Publicidad lateral",
                          "Aceptar cookies", "alert('no')"):
            self.assertNotIn(forbidden, snapshot_text)

    def test_hidden_visibility_ambiguous_and_malformed_recovery(self):
        hidden = (
            '<div><p>Visible <span hidden>H1</span> '
            '<span aria-hidden="true">H2</span> '
            '<span style="display: none">H3</span> '
            '<span style="visibility: hidden">H4</span> '
            '<span class="hidden">Ambig</span></p></div>'
        )
        result = extract(hidden)
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(leaf_texts(result.document.blocks), ["Visible Ambig"])
        diags = {d.code: d for d in result.diagnostics}
        self.assertEqual(diags["HTML_EXCLUDED_CONTENT"].details["counts"],
                         {"hidden": 4})
        self.assertEqual(diags["HTML_VISIBILITY_AMBIGUOUS"].severity.value,
                         "warning")
        self.assertEqual(diags["HTML_VISIBILITY_AMBIGUOUS"].details["count"], 1)
        self.assertEqual(evaluate_quality(result.document).decision, "review")

        broken = (
            '<html><body><h1>Título<h2>Sub</h2><p>uno<p>dos '
            '<b>negrita</i> &copy; &nbsp; &#x1F600; &bogus;'
            '<script>malo</script></body></html>'
        )
        recovered = extract(broken)
        self.assertEqual(recovered.state, ExtractionState.COMPLETE)
        self.assertEqual([b.kind for b in recovered.document.blocks], [
            "heading", "heading", "paragraph", "paragraph",
        ])
        self.assertEqual(leaf_texts(recovered.document.blocks), [
            "Título", "Sub", "uno", "dos negrita © \xa0 😀 &bogus;",
        ])
        codes = {d.code: d for d in recovered.diagnostics}
        self.assertIn("HTML_MALFORMED_RECOVERED", codes)
        self.assertEqual(codes["HTML_MALFORMED_RECOVERED"].severity.value,
                         "warning")
        self.assertEqual(codes["HTML_MALFORMED_RECOVERED"].details["stray_end_tags"], 1)
        self.assertNotIn("malo", "\n".join(leaf_texts(recovered.document.blocks)))

        invalid_ref = extract("<p>a &#0; b</p>")
        self.assertEqual(invalid_ref.state, ExtractionState.COMPLETE)
        self.assertIn("HTML_INVALID_CHARACTER_REFERENCE",
                      [d.code for d in invalid_ref.diagnostics])
        self.assertEqual(leaf_texts(invalid_ref.document.blocks), ["a \ufffd b"])
        partial = extract("<p>roto \ufffd</p>")
        self.assertEqual(partial.state, ExtractionState.PARTIAL)
        self.assertTrue(partial.document.partial)
        self.assertIn("REPLACEMENT_CHARACTER",
                      [d.code for d in partial.diagnostics])

        crlf = extract("<pre>a\r\n  b</pre>")
        self.assertEqual(crlf.document.blocks[0].text, "a\n  b")
        self.assertIn("NEWLINES_NORMALIZED", [d.code for d in crlf.diagnostics])
        bom = extract("\ufeff<p>ok</p>")
        self.assertEqual(bom.state, ExtractionState.COMPLETE)
        for raw, code in ((b"", "EMPTY_TEXT"), (b"   \n", "EMPTY_TEXT"),
                          (b"\xff", "DECODE_ERROR"),
                          (b"abc\x00def", "BINARY_CONTROL")):
            with self.subTest(code=code, raw=raw):
                failed = HtmlExtractor().extract(Source(
                    make_record(raw, "raw"), raw))
                self.assertEqual(failed.state, ExtractionState.FAILED)
                self.assertEqual(failed.diagnostics[0].code, code)

    def test_security_no_network_no_execution_and_inert_destinations(self):
        html = '''<!DOCTYPE html>
<html><head><base href="http://example.com/"><link rel="stylesheet" href="http://example.com/a.css">
<script>fetch('http://example.com/leak')</script></head>
<body onload="alert(1)">
<iframe src="file:///etc/passwd">IFRAME_SECRET</iframe>
<script>EVIL_SCRIPT</script><style>.x{background:url(http://example.com/x)}</style>
<p>Texto <a href="javascript:alert(1)">malo</a>
<a href="file:///etc/passwd">archivo</a>
<a href="https://example.com/x">ok</a></p>
<img src="http://example.com/pixel" alt="imagen">
<img src="x" onerror="alert(1)">
<object data="file:///etc/passwd">OBJ_SECRET</object>
<embed src="http://example.com/e"><svg><script>SVG_SECRET</script></svg>
</body></html>'''
        with patch.object(urllib.request, "urlopen",
                          side_effect=AssertionError("network disabled")), \
             patch.object(socket, "create_connection",
                          side_effect=AssertionError("network disabled")), \
             patch.object(builtins, "open",
                          side_effect=AssertionError("file access disabled")):
            result = HtmlExtractor().extract(Source(
                make_record(html.encode()), html.encode()))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        texts = leaf_texts(result.document.blocks)
        joined = "\n".join(texts)
        self.assertIn("Texto", joined)
        self.assertIn("malo", joined)
        self.assertIn("archivo", joined)
        self.assertIn("ok", joined)
        self.assertIn("imagen", joined)
        for forbidden in ("EVIL_SCRIPT", "IFRAME_SECRET", "OBJ_SECRET",
                          "SVG_SECRET", "javascript", "file://",
                          "http://", "onerror", "onload", "alert"):
            self.assertNotIn(forbidden, joined)
        links = find_blocks(result.document.blocks, "link")
        self.assertEqual([b.text for b in links], ["malo", "archivo", "ok"])
        self.assertNotIn("href", links[0].attributes)
        self.assertNotIn("href", links[1].attributes)
        self.assertEqual(links[2].attributes["href"],
                         "https://example.com/x")
        images = find_blocks(result.document.blocks, "image")
        self.assertEqual([b.text for b in images], ["imagen"])
        self.assertNotIn("onerror", json.dumps(result.document.to_dict()))
        diags = {d.code for d in result.diagnostics}
        self.assertIn("HTML_EXCLUDED_CONTENT", diags)
        self.assertIn("HTML_IMAGE_WITHOUT_ALT", diags)
        codes = {d.code: d for d in result.diagnostics}
        self.assertIn("HTML_UNSAFE_DESTINATION", codes)
        self.assertEqual(codes["HTML_UNSAFE_DESTINATION"].severity.value,
                         "warning")
        txt = render_document_txt(result.document)
        self.assertNotIn("https://example.com", txt.text)
        self.assertNotIn("javascript", txt.text)
        empty = HtmlExtractor().extract(Source(
            make_record(b"<html><body><script>only()</script></body></html>"),
            b"<html><body><script>only()</script></body></html>"))
        self.assertEqual(empty.state, ExtractionState.FAILED)
        self.assertEqual(empty.diagnostics[0].code, "EMPTY_TEXT")

    def test_xhtml_strict_xml_rejects_dtd_entities_and_malformed(self):
        valid = ('<?xml version="1.0" encoding="UTF-8"?>'
                 '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                 '<h1>Título</h1><p>Hola &amp; &#x1F600; '
                 '<a href="file:///etc/passwd">malo</a> '
                 '<a href="https://example.com/x">ok</a></p>'
                 '<script>malo()</script><iframe src="file:///etc/passwd">marco</iframe>'
                 '</body></html>')
        raw = valid.encode("utf-8")
        with patch.object(urllib.request, "urlopen",
                          side_effect=AssertionError("network disabled")), \
             patch.object(socket, "create_connection",
                          side_effect=AssertionError("network disabled")), \
             patch.object(builtins, "open",
                          side_effect=AssertionError("file access disabled")):
            result = XhtmlExtractor().extract(Source(
                make_record(raw), raw))
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual([b.kind for b in result.document.blocks],
                         ["heading", "paragraph"])
        self.assertEqual(result.document.blocks[0].text, "Título")
        paragraph = result.document.blocks[1]
        self.assertEqual(paragraph.children[0].text, "Hola & 😀 ")
        links = find_blocks(result.document.blocks, "link")
        self.assertEqual([b.text for b in links], ["malo", "ok"])
        self.assertNotIn("href", links[0].attributes)
        self.assertEqual(links[1].attributes["href"],
                         "https://example.com/x")
        joined = "\n".join(leaf_texts(result.document.blocks))
        for forbidden in ("malo()", "marco", "file://", "javascript"):
            self.assertNotIn(forbidden, joined)
        self.assertIn("HTML_UNSAFE_DESTINATION",
                      [d.code for d in result.diagnostics])
        parsed = next(d for d in result.diagnostics if d.code == "HTML_PARSED")
        self.assertEqual(parsed.details["parser"], "xml.parsers.expat")
        self.assertEqual(parsed.details["format"], "xhtml")
        self.assertEqual(result.document.revision.extractor_name, "xhtml")
        self.assertNotEqual(
            result.document.revision.config_sha256,
            HtmlExtractor().extract(Source(make_record(raw), raw)).document
            .revision.config_sha256,
        )

        forbidden_inputs = {
            "doctype": ('<!DOCTYPE html [<!ENTITY xxe SYSTEM '
                        '"file:///etc/passwd">]><html><body>&xxe;</body></html>'),
            "external_dtd": ('<!DOCTYPE html SYSTEM '
                             '"http://example.invalid/x.dtd"><html><body>x</body></html>'),
            "notation": ('<!DOCTYPE html [<!NOTATION n SYSTEM '
                         '"file:///etc/passwd">]><html><body>x</body></html>'),
            "xml_entity": ('<html><body>&nbsp;</body></html>'),
        }
        for label, text in forbidden_inputs.items():
            with self.subTest(label=label):
                payload = text.encode()
                failed = XhtmlExtractor().extract(Source(
                    make_record(payload), payload))
                self.assertEqual(failed.state, ExtractionState.FAILED)
                self.assertIn(failed.diagnostics[0].code,
                              {"XML_UNSAFE", "DOCUMENT_CORRUPTED"})
                self.assertNotIn("xxe", str(failed.diagnostics[0].details))
        malformed = b"<html><body><p>sin cerrar</body></html>"
        failed = XhtmlExtractor().extract(Source(
            make_record(malformed), malformed))
        self.assertEqual(failed.state, ExtractionState.FAILED)
        self.assertEqual(failed.diagnostics[0].code, "DOCUMENT_CORRUPTED")
        # No hay fallback silencioso a HTML tolerante.
        self.assertFalse(any(d.code == "HTML_PARSED" for d in failed.diagnostics))
        not_html = b"<root><p>texto</p></root>"
        failed = XhtmlExtractor().extract(Source(
            make_record(not_html), not_html))
        self.assertEqual(failed.state, ExtractionState.FAILED)
        self.assertEqual(failed.diagnostics[0].code, "DOCUMENT_CORRUPTED")
        wrong_decl = ('<?xml version="1.0" encoding="ISO-8859-1"?>'
                      '<html><body>x</body></html>').encode()
        failed = XhtmlExtractor().extract(Source(
            make_record(wrong_decl), wrong_decl))
        self.assertEqual(failed.state, ExtractionState.FAILED)

    def test_limits_and_registry_dispatch(self):
        cases = [
            ("TEXT_SIZE_LIMIT", {"max_bytes": 5}, "<p>hola mundo</p>"),
            ("RESOURCE_LIMIT", {"max_nodes": 2}, "<p>a</p><p>b</p>"),
            ("RESOURCE_LIMIT", {"max_depth": 2}, "<div><div><p>a</p></div></div>"),
            ("RESOURCE_LIMIT", {"max_attributes": 1}, '<p a="1" b="2">x</p>'),
            ("RESOURCE_LIMIT", {"max_attribute_chars": 2}, '<p title="largo">x</p>'),
            ("RESOURCE_LIMIT", {"max_entities": 1}, "<p>&amp;&amp;&amp;</p>"),
            ("RESOURCE_LIMIT", {"max_output_chars": 2}, "<p>hola</p>"),
        ]
        for code, options, html in cases:
            with self.subTest(code=code, options=options):
                result = extract(html, extractor=HtmlExtractor(**options))
                self.assertEqual(result.state, ExtractionState.FAILED)
                self.assertEqual(result.diagnostics[0].code, code)
        too_long = extract(
            '<p><a href="https://example.com/muy-largo">x</a></p>',
            extractor=HtmlExtractor(max_link_chars=10)).document
        link = find_blocks(too_long.blocks, "link")[0]
        self.assertNotIn("href", link.attributes)
        self.assertIn("HTML_UNSAFE_DESTINATION",
                      [d.code for d in too_long.diagnostics])

        from mason.data import ExtractorRegistry, dispatch
        raw = b"<p>x</p>"
        xhtml_raw = b"<html><body><p>x</p></body></html>"
        record = make_record(raw)
        source = Source(record, raw)
        xhtml_source = Source(make_record(xhtml_raw, "doc-x"), xhtml_raw)
        registry = ExtractorRegistry()
        registry.register(HtmlExtractor())
        registry.register(XhtmlExtractor())
        self.assertEqual(registry.extract("html", "html", source).state,
                         ExtractionState.COMPLETE)
        self.assertEqual(registry.extract("xhtml", "xhtml", xhtml_source).state,
                         ExtractionState.COMPLETE)
        self.assertEqual(registry.extract("html", "text", source)
                         .diagnostics[0].code, "EXTRACTOR_UNAVAILABLE")
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "doc.html").write_bytes(raw)
            Path(directory, "doc.xhtml").write_bytes(xhtml_raw)
            entries = {entry.path: entry for entry in inventory(
                InventoryRequest(Path(directory)))}
            self.assertEqual(entries["doc.html"].format, "text")
            self.assertEqual(entries["doc.xhtml"].format, "text")
            self.assertEqual(dispatch(entries["doc.html"], registry, "html",
                                      source, fmt="html").result.state,
                             ExtractionState.COMPLETE)

    def test_config_selection_validation_and_effective_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            for name, content in (
                ("doc.txt", b"txt\n"),
                ("doc.md", b"# md\n"),
                ("doc.html", b"<p>x</p>"),
                ("doc.xhtml", b"<html><body>x</body></html>"),
            ):
                (root / "docs" / name).write_bytes(content)
            cfg = root / "config.yaml"
            cfg.write_text(_config_yaml(), encoding="utf-8")
            html_config = load_config_yaml(cfg, authorized_root=root)
            self.assertEqual(html_config.extraction.formats, ("html", "xhtml"))
            self.assertIn("html", html_config.effective_dict()["data_curation"]
                          ["extraction"])
            article_cfg = root / "article.yaml"
            article_cfg.write_text(_config_yaml(profile="article"),
                                   encoding="utf-8")
            article_config = load_config_yaml(article_cfg, authorized_root=root)
            self.assertNotEqual(html_config.effective_sha256,
                                article_config.effective_sha256)

            legacy_cfg = root / "legacy.yaml"
            legacy_cfg.write_text(
                _config_yaml(formats='["txt"]', profile="document"),
                encoding="utf-8")
            legacy = load_config_yaml(legacy_cfg, authorized_root=root)
            extraction = legacy.effective_dict()["data_curation"]["extraction"]
            self.assertNotIn("html", extraction)
            self.assertNotIn("formats", extraction)
            markdown_cfg = root / "markdown.yaml"
            markdown_cfg.write_text(
                _config_yaml(formats='["markdown"]'), encoding="utf-8")
            markdown = load_config_yaml(markdown_cfg, authorized_root=root)
            extraction = markdown.effective_dict()["data_curation"]["extraction"]
            self.assertIn("markdown", extraction)
            self.assertNotIn("html", extraction)

            for bad_yaml in (
                _config_yaml(formats='["txt"]', html_options=True),
                _config_yaml(profile="web"),
                _config_yaml().replace('      profile: "document"',
                                       '      unknown: 1'),
                _config_yaml(formats='["html", "html"]'),
            ):
                bad_cfg = root / "bad.yaml"
                bad_cfg.write_text(bad_yaml, encoding="utf-8")
                with self.assertRaises(ContractError) as ctx:
                    load_config_yaml(bad_cfg, authorized_root=root)
                self.assertEqual(ctx.exception.code, "CONFIG_INVALID")
            from mason.data.config import ExtractionConfig
            with self.assertRaises(ContractError):
                ExtractionConfig(formats=("txt",),
                                 html=HtmlExtractionConfig(profile="article"))
            with self.assertRaises(ValueError):
                HtmlExtractor(profile="unknown")
            with self.assertRaises(ValueError):
                HtmlExtractor(max_nodes=0)

    def test_pipeline_html_xhtml_integration_views_permissions_and_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            book_raw = BOOK_HTML.encode("utf-8")
            page = ('<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                    '<h1>XHTML</h1><p>Contenido 🚀 &amp; más.</p></body></html>')
            page_raw = page.encode("utf-8")
            denied_raw = b"<html><body><p>No exportar.</p></body></html>"
            broken_raw = b"<html><body><p>Roto <b>x</i></p></body></html>"
            bad_xhtml = b"<html><body><p>malformado</body></html>"
            unsafe_xhtml = (b'<!DOCTYPE html [<!ENTITY xxe SYSTEM '
                            b'"file:///etc/passwd">]><html><body>&xxe;</body></html>')
            for name, raw in (
                ("book.html", book_raw),
                ("page.xhtml", page_raw),
                ("denied.htm", denied_raw),
                ("broken.html", broken_raw),
                ("bad.xhtml", bad_xhtml),
                ("unsafe.xhtml", unsafe_xhtml),
            ):
                (docs / name).write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(_config_yaml(), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            sources = {
                "book.html": make_record(book_raw, "doc-book",
                                         permissions=training_permission()),
                "page.xhtml": make_record(page_raw, "doc-xhtml",
                                          permissions=training_permission()),
                "denied.htm": make_record(
                    denied_raw, "doc-denied",
                    permissions=(SourcePermission(
                        purpose=PermissionPurpose.KNOWLEDGE,
                        status=PermissionStatus.ALLOWED),)),
                "broken.html": make_record(
                    broken_raw, "doc-broken",
                    permissions=training_permission()),
            }
            splits = {
                "book.html": SplitAssignment(split="train", split_group_id="g1"),
                "page.xhtml": SplitAssignment(split=None),
            }
            result = run_pipeline(config, run_id="run-html", sources=sources,
                                  splits=splits)
            report = result.report
            self.assertTrue(report.complete)
            self.assertEqual(report.schema_version, "1.1")
            self.assertEqual(report.pipeline_name, "document-corpus")
            self.assertEqual(report.extractor_name, "mixed")
            self.assertEqual(report.counts, {
                "discovered": 6, "accepted": 2, "not_assigned": 2,
                "rejected": 2, "error": 0, "omitted": 0, "alias": 0,
            })
            entries = {entry["path"]: entry for entry in load_report_entries(
                result.run_dir / "reports/documents.jsonl")}
            self.assertEqual(entries["book.html"]["status"], "accepted")
            self.assertEqual(entries["page.xhtml"]["status"], "accepted")
            self.assertEqual(entries["denied.htm"]["status"], "not_assigned")
            self.assertEqual(entries["denied.htm"]["reason_code"],
                             "TRAINING_NOT_AUTHORIZED")
            self.assertIsNone(entries["denied.htm"]["split"])
            self.assertEqual(entries["broken.html"]["status"], "not_assigned")
            self.assertEqual(entries["broken.html"]["reason_code"],
                             "QUALITY_REVIEW_REQUIRED")
            self.assertEqual(entries["bad.xhtml"]["status"], "rejected")
            self.assertEqual(entries["bad.xhtml"]["reason_code"], "XML_INVALID")
            self.assertEqual(entries["unsafe.xhtml"]["status"], "rejected")
            self.assertEqual(entries["unsafe.xhtml"]["reason_code"],
                             "XML_FORBIDDEN_DECLARATION")
            self.assertEqual(result.document_ir_manifest.schema_version, "1.1")
            self.assertEqual(result.document_ir_manifest.extractor_name, "mixed")
            self.assertEqual(len(result.document_ir_manifest.documents), 4)

            store = SnapshotStore(config.project.storage_root,
                                  project_id=config.project.id)
            snapshots = {entry.snapshot.document_id: entry.snapshot
                         for entry in result.document_ir_manifest.documents}
            self.assertEqual(snapshots["doc-book"].extractor_name, "html")
            self.assertEqual(snapshots["doc-xhtml"].extractor_name, "xhtml")
            book_doc = store.read(snapshots["doc-book"])
            html_doc = store.read(snapshots["doc-xhtml"])
            self.assertIn("Capítulo 😀", leaf_texts(book_doc.blocks))
            self.assertEqual(leaf_texts(html_doc.blocks),
                             ["XHTML", "Contenido 🚀 & más."])
            for doc in (book_doc, html_doc):
                verify_document_view(doc, render_document_txt(doc))
                verify_document_view(doc, render_document_markdown(doc))

            training = result.training_corpus_manifest
            self.assertEqual(training.schema_version, "1.1")
            self.assertEqual(len(training.shards), 1)
            shard = training.shards[0]
            self.assertEqual(shard.schema_version, "1.2")
            self.assertEqual(shard.text_format, "markdown")
            records = list(iter_jsonl_records(
                result.run_dir / "artifacts/training_corpus" / shard.path))
            self.assertEqual([record["id"] for record in records],
                             ["doc-book", "doc-xhtml"])
            self.assertEqual(records[0]["metadata"]["source_format"], "html")
            self.assertEqual(records[1]["metadata"]["source_format"], "xhtml")
            self.assertEqual(records[0]["split"], "train")
            self.assertIsNone(records[1]["split"])
            for record in records:
                doc = store.read(snapshots[record["id"]])
                view = render_document_markdown(doc)
                self.assertEqual(record["text"], view.text)
                self.assertEqual(record["text_view"], view.record_ref())
            self.assertNotIn("No exportar", records[0]["text"])
            self.assertNotIn("PUBLICIDAD", json.dumps(records))
            verify_run(result.run_dir, config.project.storage_root)

            # Alterar el texto del shard y recalcular hashes del manifiesto
            # sigue siendo detectado contra la vista regenerada del snapshot.
            import hashlib
            shard_path = (result.run_dir / "artifacts/training_corpus"
                          / shard.path)
            original_bytes = shard_path.read_bytes()
            tampered = [dict(record) for record in records]
            tampered[0]["text"] += "\ninyectado\n"
            from mason.data import encode_text_record
            tampered_bytes = b"".join(encode_text_record(r) for r in tampered)
            shard_path.write_bytes(tampered_bytes)
            manifest_path = (result.run_dir / "artifacts/training_corpus"
                             / "manifest.json")
            manifest_data = json.loads(manifest_path.read_text("utf-8"))
            manifest_data["shards"][0]["size_bytes"] = len(tampered_bytes)
            manifest_data["shards"][0]["file_sha256"] = hashlib.sha256(
                tampered_bytes).hexdigest()
            manifest_data["counts"]["size_bytes"] = len(tampered_bytes)
            manifest_path.write_text(json.dumps(manifest_data),
                                     encoding="utf-8")
            from mason.data import verify_training_corpus_manifest
            with self.assertRaises(ContractError) as ctx:
                verify_training_corpus_manifest(
                    manifest_path, config.project.storage_root)
            self.assertEqual(ctx.exception.code, "SOURCE_SPAN_MISMATCH")
            shard_path.write_bytes(original_bytes)

            # Sin html/xhtml explícito, un .html no cae a Plaintext.
            legacy_cfg = root / "legacy.yaml"
            legacy_cfg.write_text(_config_yaml(
                formats='["txt"]', include='["book.html"]',
            ), encoding="utf-8")
            legacy = load_config_yaml(legacy_cfg, authorized_root=root)
            rejected = run_pipeline(
                legacy, run_id="run-no-html",
                sources={"book.html": sources["book.html"]},
            )
            legacy_entries = {entry["path"]: entry for entry in load_report_entries(
                rejected.run_dir / "reports/documents.jsonl")}
            legacy_entry = legacy_entries["book.html"]
            self.assertEqual(legacy_entry["status"], "rejected")
            self.assertEqual(legacy_entry["reason_code"], "UNSUPPORTED_FORMAT")
            self.assertEqual(rejected.document_ir_manifest.documents, ())

            # El perfil article cambia configuración y contenido exportado,
            # sin filtrar navegación/ruido al JSONL autorizado.
            page_html = PAGE_HTML.encode("utf-8")
            (docs / "portal.html").write_bytes(page_html)
            article_cfg = root / "article.yaml"
            article_cfg.write_text(_config_yaml(
                formats='["html"]', profile="article", include='["portal.html"]'
            ), encoding="utf-8")
            article_config = load_config_yaml(article_cfg, authorized_root=root)
            article_run = run_pipeline(
                article_config, run_id="run-article",
                sources={"portal.html": make_record(
                    page_html, "doc-portal",
                    permissions=training_permission())},
                splits={"portal.html": SplitAssignment(split="train")},
            )
            self.assertTrue(article_run.report.complete)
            article_records = list(iter_jsonl_records(
                article_run.run_dir / "artifacts/training_corpus"
                / article_run.training_corpus_manifest.shards[0].path))
            self.assertEqual(len(article_records), 1)
            article_text = article_records[0]["text"]
            self.assertIn("Noticia real", article_text)
            self.assertIn("Nota fiel.", article_text)
            for forbidden in ("Portal Logo", "Inicio", "Pie y cookies",
                              "Aceptar cookies", "alert('no')"):
                self.assertNotIn(forbidden, article_text)
            verify_run(article_run.run_dir, article_config.project.storage_root)
            self.assertNotEqual(article_config.effective_sha256,
                                config.effective_sha256)

    def test_light_import_does_not_load_optional_html_parsers_or_models(self):
        code = (
            "import sys\n"
            "import mason.data as data\n"
            "forbidden = {'lxml', 'tinyhtml5', 'html5lib', 'selectolax',\n"
            "             'markdown_it', 'yaml', 'torch', 'transformers',\n"
            "             'peft', 'mason.cli', 'mason.constitution'}\n"
            "loaded = forbidden & set(sys.modules)\n"
            "assert not loaded, loaded\n"
            "assert data.HtmlExtractor and data.XhtmlExtractor\n"
            "print('html-light-ok')\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(Path(__file__).resolve().parents[2]),
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("html-light-ok", completed.stdout)


if __name__ == "__main__":
    unittest.main()
