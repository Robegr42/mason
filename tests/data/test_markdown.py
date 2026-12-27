from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mason.contracts import (ContractError, PermissionPurpose, PermissionStatus,
                             SourcePermission, SourceRecord, SourceStatus,
                             sha256_bytes)
from mason.data import (Document, ExtractionState, ExtractorRegistry,
                        InventoryRequest, MarkdownExtractor, PlaintextExtractor,
                        SnapshotStore, Source, SplitAssignment, dispatch,
                        inventory, iter_jsonl_records, load_config_yaml,
                        load_report_entries, run_pipeline, verify_run)
from mason.data.document import thaw_json


def make_raw(text: str) -> bytes:
    return text.encode("utf-8")


def make_record(raw: bytes, document_id: str = "doc-md", *,
                project_id: str = "proj1",
                permissions=None) -> SourceRecord:
    return SourceRecord(
        project_id=project_id,
        source_id=f"s-{document_id}",
        source_revision="v1",
        source_type="text",
        source_sha256=sha256_bytes(raw),
        document_id=document_id,
        permissions=permissions or (),
        status=SourceStatus.ACCEPTED,
    )


def extract(text: str, **kwargs):
    raw = make_raw(text)
    return MarkdownExtractor(**kwargs).extract(Source(make_record(raw), raw))


def find_blocks(blocks, kind):
    found = []
    for block in blocks:
        if block.kind == kind:
            found.append(block)
        found.extend(find_blocks(block.children, kind))
    return found


def fixture_markdown() -> str:
    return (
        "---\n"
        "title: Demo\n"
        "tags: [uno, dos]\n"
        "---\n"
        "\n"
        "# Capítulo 😀\n"
        "\n"
        "Párrafo con [enlace](https://example.com/x \"título\") e `código` "
        "y ![alt](img.png).\n"
        "\n"
        "- uno\n"
        "  - dos\n"
        "- tres\n"
        "\n"
        "> cita\n"
        "> segunda\n"
        "\n"
        "| a | b |\n"
        "|---|:--:|\n"
        "| 1 | 2 |\n"
        "\n"
        "```python\n"
        "def f():\n"
        "    return 1\n"
        "```\n"
        "\n"
        "---\n"
        "\n"
        "<div>html literal</div>\n"
        "\n"
        "עברית 日本語 ✨\n"
    )


class MarkdownExtractorTests(unittest.TestCase):
    def test_ast_to_ir_preserves_order_structure_and_hashes(self):
        result = extract(fixture_markdown())
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        document = result.document
        self.assertIsNotNone(document)
        doc = Document.from_snapshot(document.snapshot())
        self.assertEqual(doc, document)
        self.assertEqual([block.kind for block in doc.blocks], [
            "frontmatter", "heading", "paragraph", "list", "blockquote",
            "table", "code", "thematic_break", "unknown", "paragraph",
        ])
        frontmatter = doc.blocks[0]
        self.assertEqual(thaw_json(frontmatter.attributes["metadata"]), {
            "title": "Demo", "tags": ["uno", "dos"],
        })
        self.assertEqual(frontmatter.attributes["format"], "yaml")
        heading = doc.blocks[1]
        self.assertEqual(heading.text, "Capítulo 😀")
        self.assertEqual(heading.attributes["level"], 1)
        paragraph = doc.blocks[2]
        self.assertIsNone(paragraph.text)
        children = [(child.kind, child.text) for child in paragraph.children]
        self.assertEqual(children, [
            ("inline_text", "Párrafo con "),
            ("link", "enlace"),
            ("inline_text", " e "),
            ("code_span", "código"),
            ("inline_text", " y "),
            ("image", "alt"),
            ("inline_text", "."),
        ])
        self.assertEqual(paragraph.children[1].attributes["href"],
                         "https://example.com/x")
        self.assertEqual(paragraph.children[1].attributes["title"], "título")
        self.assertEqual(paragraph.children[5].attributes["src"], "img.png")
        self.assertEqual([leaf.text for leaf in doc.blocks[3].leaves()],
                         ["uno", "dos", "tres"])
        self.assertEqual(doc.blocks[4].children[0].text, "cita\nsegunda")
        table = doc.blocks[5]
        rows = table.children
        self.assertEqual(rows[0].attributes, {"header": True, "column_count": 2})
        self.assertEqual(rows[1].attributes, {"header": False, "column_count": 2})
        self.assertEqual([[cell.text for cell in row.children] for row in rows],
                         [["a", "b"], ["1", "2"]])
        self.assertEqual(rows[0].children[1].attributes["align"], "center")
        code = doc.blocks[6]
        self.assertEqual(code.text, "def f():\n    return 1\n")
        self.assertEqual(code.attributes, {"fenced": True, "language": "python"})
        self.assertEqual(doc.blocks[7].text, "---")
        html_block = doc.blocks[8]
        self.assertEqual(html_block.kind, "unknown")
        self.assertEqual(html_block.text, "<div>html literal</div>")
        self.assertEqual(doc.blocks[9].text, "עברית 日本語 ✨")
        codes = {diag.code for diag in doc.diagnostics}
        self.assertIn("MARKDOWN_PARSED", codes)
        self.assertIn("MARKDOWN_HTML_AS_TEXT", codes)
        self.assertIn("MARKDOWN_FRONTMATTER", codes)
        self.assertFalse(any(d.severity.value in {"error", "fatal"}
                             for d in doc.diagnostics))
        # Each block has a stable, unique locator and extractor provenance.
        locators = []
        for leaf in doc.leaves():
            locators.append(leaf.locator)
            provenance = leaf.provenance[0]
            self.assertEqual(provenance.locator, leaf.locator)
            self.assertEqual(provenance.extractor, "markdown")
            self.assertEqual(provenance.extractor_version, "1.0")
            self.assertIn("line_start", provenance.attributes)
        self.assertEqual(len(locators), len(set(locators)))
        second = extract(fixture_markdown()).document
        self.assertEqual(second.revision, doc.revision)
        self.assertEqual([b.block_id for b in second.blocks],
                         [b.block_id for b in doc.blocks])

    def test_frontmatter_profile_and_hostile_input(self):
        text = "---\ntitle: Demo\n---\n\n# Hola\n"
        with_frontmatter = extract(text).document
        self.assertEqual(with_frontmatter.blocks[0].kind, "frontmatter")
        without = extract(text, frontmatter="none").document
        self.assertNotIn("frontmatter", [b.kind for b in without.blocks])
        self.assertTrue(any("title: Demo" in (leaf.text or "")
                            for leaf in without.leaves()))
        for hostile in (
            "---\na: &anchor foo\n---\n\n# H\n",
            "---\na: 1\na: 2\n---\n\n# H\n",
            "---\nx: !!python/object/apply:os.system [\"echo\"]\n---\n\n# H\n",
            "---\n1: otro\n---\n\n# H\n",
        ):
            with self.subTest(hostile=hostile):
                result = extract(hostile)
                self.assertEqual(result.state, ExtractionState.COMPLETE)
                codes = {d.code: d for d in result.diagnostics}
                self.assertIn("MARKDOWN_FRONTMATTER_INVALID", codes)
                self.assertEqual(
                    codes["MARKDOWN_FRONTMATTER_INVALID"].severity.value,
                    "warning")
                block = result.document.blocks[0]
                self.assertEqual(block.kind, "frontmatter")
                self.assertFalse(block.attributes["valid"])
                self.assertNotIn("metadata", block.attributes)
                # El frontmatter nunca sustituye identidad del registro.
                self.assertEqual(result.document.revision.document_id, "doc-md")
        oversized = extract("---\ntitle: " + ("x" * 40) + "\n---\n\n# H\n",
                            max_frontmatter_bytes=16)
        self.assertEqual(oversized.state, ExtractionState.FAILED)
        self.assertEqual(oversized.diagnostics[0].code, "RESOURCE_LIMIT")
        self.assertEqual(oversized.diagnostics[0].details["limit"],
                         "max_frontmatter_bytes")

    def test_decode_controls_newlines_and_partial_character(self):
        record = make_record(b"\xff\xfe")
        failed = MarkdownExtractor().extract(Source(record, b"\xff\xfe"))
        self.assertEqual(failed.state, ExtractionState.FAILED)
        self.assertEqual(failed.diagnostics[0].code, "DECODE_ERROR")
        raw = b"abc\x00def"
        record = make_record(raw)
        binary = MarkdownExtractor().extract(Source(record, raw))
        self.assertEqual(binary.state, ExtractionState.FAILED)
        self.assertEqual(binary.diagnostics[0].code, "BINARY_CONTROL")
        for empty in (b"", b"   \n\n"):
            record = make_record(empty)
            result = MarkdownExtractor().extract(Source(record, empty))
            self.assertEqual(result.state, ExtractionState.FAILED)
            self.assertEqual(result.diagnostics[0].code, "EMPTY_TEXT")
        crlf = extract("# T\r\n\r\n```\r\ncode\r\n```\r\n").document
        self.assertEqual(crlf.blocks[0].text, "T")
        self.assertIn("NEWLINES_NORMALIZED",
                      [d.code for d in crlf.diagnostics])
        partial = extract("texto \ufffd pendiente\n")
        self.assertEqual(partial.state, ExtractionState.PARTIAL)
        self.assertTrue(partial.document.partial)
        self.assertIn("REPLACEMENT_CHARACTER",
                      [d.code for d in partial.diagnostics])

    def test_limits_size_nodes_depth_output_and_link_length(self):
        raw = b"a" * 20
        record = make_record(raw)
        result = MarkdownExtractor(max_bytes=10).extract(Source(record, raw))
        self.assertEqual(result.diagnostics[0].code, "TEXT_SIZE_LIMIT")
        result = extract("# a\n\n# b\n\n# c\n", max_nodes=5)
        self.assertEqual(result.diagnostics[0].code, "RESOURCE_LIMIT")
        self.assertEqual(result.diagnostics[0].details["limit"], "max_nodes")
        nested = "".join("  " * index + "- item\n" for index in range(5))
        result = extract(nested, max_depth=2)
        self.assertEqual(result.diagnostics[0].code, "RESOURCE_LIMIT")
        self.assertEqual(result.diagnostics[0].details["limit"], "max_depth")
        result = extract("abcdefghij\n", max_output_chars=5)
        self.assertEqual(result.diagnostics[0].code, "RESOURCE_LIMIT")
        self.assertEqual(result.diagnostics[0].details["limit"],
                         "max_output_chars")
        result = extract("[x](https://example.com/long-path)\n",
                         max_link_chars=10)
        self.assertIn("MARKDOWN_UNSAFE_DESTINATION",
                      [d.code for d in result.diagnostics])
        link = find_blocks(result.document.blocks, "link")[0]
        self.assertNotIn("href", link.attributes)
        self.assertEqual(link.text, "x")

    def test_links_images_html_and_unsafe_schemes_are_inert(self):
        text = (
            "[externo](https://example.com/a) [ftp](ftp://example.com/b) "
            "![alt](data:image/png;base64,AAAA) ![](sin-alt.png)\n\n"
            "<script>window.comprometido = true</script>\n\n"
            "<img src=\"x\" onerror=\"alert(1)\">\n"
        )
        with patch("urllib.request.urlopen",
                   side_effect=AssertionError("network disabled")), \
             patch("socket.create_connection",
                   side_effect=AssertionError("network disabled")):
            result = extract(text)
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        codes = {d.code: d for d in result.diagnostics}
        self.assertIn("MARKDOWN_HTML_AS_TEXT", codes)
        self.assertIn("MARKDOWN_UNSAFE_DESTINATION", codes)
        self.assertIn("MARKDOWN_IMAGE_WITHOUT_ALT", codes)
        links = find_blocks(result.document.blocks, "link")
        self.assertEqual([link.text for link in links], ["externo", "ftp"])
        self.assertEqual(links[0].attributes["href"], "https://example.com/a")
        self.assertNotIn("href", links[1].attributes)
        images = find_blocks(result.document.blocks, "image")
        self.assertEqual(images[0].text, "alt")
        self.assertNotIn("src", images[0].attributes)
        unknown = find_blocks(result.document.blocks, "unknown")
        self.assertEqual([block.text for block in unknown], [
            "<script>window.comprometido = true</script>",
            "<img src=\"x\" onerror=\"alert(1)\">",
        ])
        # Los destinos existentes pueden ser remotos, pero no se recuperan.
        self.assertIn("example.com", links[0].attributes["href"])
        self.assertNotIn("javascript", json_safe_dump(result.document))

    def test_registry_and_stable_inventory_routing(self):
        raw = make_raw("# Hola\n\nMundo\n")
        record = make_record(raw)
        source = Source(record, raw)
        registry = ExtractorRegistry()
        registry.register(MarkdownExtractor())
        result = registry.extract("markdown", "markdown", source)
        self.assertEqual(result.state, ExtractionState.COMPLETE)
        self.assertEqual(
            registry.extract("markdown", "text", source).diagnostics[0].code,
            "EXTRACTOR_UNAVAILABLE",
        )
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "doc.md").write_bytes(raw)
            entry = inventory(InventoryRequest(Path(directory)))[0]
            self.assertEqual(entry.state, "admissible")
            self.assertEqual(entry.format, "text")
            dispatched = dispatch(entry, registry, "markdown", source,
                                  fmt="markdown")
            self.assertEqual(dispatched.result.document.blocks[0].text, "Hola")
        # Cambiar texto, estructura o configuración crea una revisión nueva.
        unchanged = extract("# Hola\n\nMundo\n").document
        self.assertEqual(unchanged.revision.revision_id,
                         result.document.revision.revision_id)
        changed = extract("# Hola\n\nMundo!\n").document
        self.assertNotEqual(changed.revision.revision_id,
                            result.document.revision.revision_id)
        self.assertNotEqual(changed.revision.derived_sha256,
                            result.document.revision.derived_sha256)
        reconfigured = extract("# Hola\n\nMundo\n", max_nodes=100).document
        self.assertNotEqual(reconfigured.revision.revision_id,
                            result.document.revision.revision_id)
        self.assertNotEqual(reconfigured.revision.config_sha256,
                            result.document.revision.config_sha256)

    def test_pipeline_markdown_routing_requires_explicit_configuration(self):
        raw = make_raw(fixture_markdown())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            (docs / "doc.md").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(_config_yaml(formats=None, text_format="plain"),
                           encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            sources = {"doc.md": make_record(
                raw, permissions=(SourcePermission(
                    purpose=PermissionPurpose.TRAINING,
                    status=PermissionStatus.ALLOWED),),
            )}
            result = run_pipeline(config, run_id="run-no-md", sources=sources)
            entry = load_report_entries(result.run_dir / "reports/documents.jsonl")[0]
            self.assertEqual(entry["status"], "rejected")
            self.assertEqual(entry["reason_code"], "UNSUPPORTED_FORMAT")
            self.assertEqual(result.report.schema_version, "1.0")
            self.assertEqual(result.document_ir_manifest.documents, ())
            verify_run(result.run_dir, config.project.storage_root)

            cfg.write_text(_config_yaml(formats=["txt", "markdown"],
                                        text_format="plain"),
                           encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            result = run_pipeline(config, run_id="run-md", sources=sources)
            entry = load_report_entries(result.run_dir / "reports/documents.jsonl")[0]
            self.assertEqual(entry["status"], "accepted")
            self.assertEqual(entry["reason_code"], None)
            self.assertEqual(result.report.schema_version, "1.1")
            self.assertEqual(result.report.extractor_name, "mixed")
            store = SnapshotStore(config.project.storage_root,
                                  project_id=config.project.id)
            snapshot = result.document_ir_manifest.documents[0].snapshot
            self.assertEqual(snapshot.extractor_name, "markdown")
            stored = store.read(snapshot)
            self.assertEqual(stored.blocks[1].text, "Capítulo 😀")
            verify_run(result.run_dir, config.project.storage_root)

            # Configuración inválida de Markdown y extensión falsa.
            cfg.write_text(_config_yaml(formats=["txt"], text_format="plain",
                                        markdown_options=True),
                           encoding="utf-8")
            with self.assertRaises(ContractError) as ctx:
                load_config_yaml(cfg, authorized_root=root)
            self.assertEqual(ctx.exception.code, "CONFIG_INVALID")
            cfg.write_text(_config_yaml(formats=["txt", "markdown"],
                                        text_format="other"),
                           encoding="utf-8")
            with self.assertRaises(ContractError) as ctx:
                load_config_yaml(cfg, authorized_root=root)
            self.assertEqual(ctx.exception.code, "CONFIG_INVALID")


def json_safe_dump(document: Document) -> str:
    import json
    return json.dumps(document.to_dict(), ensure_ascii=False)


def _config_yaml(*, formats=None, text_format="plain",
                 markdown_options=False) -> str:
    lines = [
        'schema_version: "1.1"',
        'project:',
        '  id: "proj1"',
        '  storage_root: "storage"',
        'knowledge_source:',
        '  type: "local"',
        '  path: "docs"',
        '  include: ["*.md", "*.txt"]',
        'data_curation:',
        '  extraction:',
        '    allow_partial_documents: false',
    ]
    if formats is not None:
        lines.append(f'    formats: {formats!r}'.replace("'", '"'))
    if markdown_options:
        lines.extend([
            '    markdown:',
            '      max_nodes: 1000',
        ])
    lines.extend([
        '  views:',
        '    document_ir:',
        '      enabled: true',
        '    training_corpus:',
        '      enabled: true',
        '      output:',
        '        format: "jsonl"',
        f'        text_format: "{text_format}"',
        '        compression: "none"',
        '        include_metadata: true',
        '        max_record_bytes: 33554432',
    ])
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    unittest.main()
