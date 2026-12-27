from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from mason.contracts import (ContractError, DocumentRevision, PermissionPurpose,
                             PermissionStatus, SourcePermission, SourceRecord,
                             SourceStatus, canonical_sha256, sha256_bytes)
from mason.data import (Block, Document, DocumentView, MarkdownExtractor,
                        PlaintextExtractor, Provenance, SnapshotStore, Source,
                        SplitAssignment, derived_digest, document_plain_text,
                        encode_text_record, iter_jsonl_records,
                        load_config_yaml, load_document_ir_manifest,
                        load_report_entries, load_training_corpus_manifest,
                        render_document_markdown, render_document_txt,
                        render_document_view, run_pipeline,
                        verify_document_view, verify_run,
                        verify_training_corpus_manifest)


def make_record(raw: bytes, document_id: str = "doc-md", *,
                permissions=None) -> SourceRecord:
    return SourceRecord(
        project_id="proj1", source_id=f"s-{document_id}",
        source_revision="v1", source_type="text",
        source_sha256=sha256_bytes(raw), document_id=document_id,
        permissions=permissions or (SourcePermission(
            purpose=PermissionPurpose.TRAINING,
            status=PermissionStatus.ALLOWED),),
        status=SourceStatus.ACCEPTED,
    )


def fixture_text() -> str:
    return (
        "---\n"
        "title: Visita\n"
        "---\n"
        "\n"
        "# Título RTL ☃\n"
        "\n"
        "Texto con [enlace](https://example.com/a) y `inline` y "
        "![diagrama](img.png).\n"
        "\n"
        "- primero\n"
        "  - anidado\n"
        "\n"
        "> cita única\n"
        "\n"
        "| col-a | col-b |\n"
        "|:------|------:|\n"
        "| dato-1 | dato-2 |\n"
        "\n"
        "```python\n"
        "def suma():\n"
        "    return 1\n"
        "```\n"
        "\n"
        "עברית 日本語 😀\n"
    )


def markdown_document():
    raw = fixture_text().encode("utf-8")
    return MarkdownExtractor().extract(Source(make_record(raw), raw)).document


def _config_yaml(*, include='["*.md"]', formats='["markdown"]',
                 text_format="markdown", training=True) -> str:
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
  views:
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


class DocumentExportTests(unittest.TestCase):
    def assertCode(self, code, fn):
        with self.assertRaises(ContractError) as ctx:
            fn()
        self.assertEqual(ctx.exception.code, code)
        return ctx.exception

    def test_views_are_deterministic_labeled_and_visit_each_leaf_once(self):
        original = markdown_document()
        snapshot = original.snapshot()
        document = Document.from_snapshot(snapshot)
        txt_first = render_document_txt(document)
        txt_second = render_document_txt(document)
        md_first = render_document_markdown(document)
        md_second = render_document_markdown(document)
        self.assertEqual(txt_first, txt_second)
        self.assertEqual(md_first, md_second)
        self.assertEqual(txt_first.format, "txt")
        self.assertEqual(txt_first.version, "1")
        self.assertEqual(md_first.format, "markdown")
        self.assertEqual(md_first.version, "1")
        for view in (txt_first, md_first):
            self.assertEqual(view.document_id, document.revision.document_id)
            self.assertEqual(view.revision_id, document.revision.revision_id)
            self.assertEqual(view.derived_sha256,
                             document.revision.derived_sha256)
            self.assertEqual(view.snapshot_sha256,
                             canonical_sha256(document.to_dict()))
            self.assertEqual(view.view_sha256,
                             sha256_bytes(view.text.encode("utf-8")))
            self.assertNotEqual(view.view_sha256, view.snapshot_sha256)
            self.assertEqual(DocumentView.from_dict(view.to_dict()), view)
            self.assertEqual(verify_document_view(document, view), view)
        # Cada hoja aparece exactamente una vez en cada vista.
        unique_markers = (
            "title: Visita", "Título RTL", "enlace", "inline", "diagrama",
            "primero", "anidado", "cita única", "col-a", "col-b",
            "dato-1", "dato-2", "def suma():", "return 1", "עברית 日本語 😀",
        )
        for view in (txt_first, md_first):
            for marker in unique_markers:
                self.assertEqual(view.text.count(marker), 1,
                                 (view.format, marker, view.text))
        # Vistas tipadas: TXT no conserva sintaxis Markdown; Markdown sí.
        self.assertIn("enlace", txt_first.text)
        self.assertNotIn("https://example.com/a", txt_first.text)
        self.assertIn("[enlace](https://example.com/a)", md_first.text)
        self.assertIn("# Título RTL ☃", md_first.text)
        self.assertIn("`inline`", md_first.text)
        self.assertIn("![diagrama](img.png)", md_first.text)
        self.assertIn("\n  - anidado\n", md_first.text)
        self.assertIn("\n> cita única\n", md_first.text)
        self.assertIn("| col-a | col-b |", md_first.text)
        self.assertIn("def suma():\n    return 1", md_first.text)
        self.assertIn("```python", md_first.text)
        self.assertIn("עברית 日本語 😀", txt_first.text)
        self.assertIn("עברית 日本語 😀", md_first.text)
        self.assertIn("col-a | col-b", txt_first.text)
        self.assertEqual(md_first.text.count("def suma():"), 1)
        self.assertEqual(txt_first.text.count("def suma():"), 1)

    def test_views_do_not_reextract_source_and_reject_tampering(self):
        original = markdown_document()
        view = render_document_markdown(original)
        tampered = view.to_dict()
        tampered["text"] += "\ninyectado\n"
        self.assertCode("VIEW_HASH_MISMATCH",
                        lambda: DocumentView.from_dict(tampered))
        # Una revisión distinta con el mismo árbol no coincide con la vista.
        changed = replace(original, revision=replace(
            original.revision, revision_id="r-" + "e" * 64))
        self.assertCode("VIEW_HASH_MISMATCH",
                        lambda: verify_document_view(changed, view))
        # document_plain_text sigue siendo estricto para TXT de una hoja.
        raw = b"Solo una hoja\n"
        record = make_record(raw, "doc-txt")
        txt_doc = PlaintextExtractor().extract(Source(record, raw)).document
        self.assertEqual(document_plain_text(txt_doc), "Solo una hoja\n")
        self.assertCode("TEXT_VIEW_UNAVAILABLE",
                        lambda: document_plain_text(original))
        # Las vistas no conceden permiso: el mismo snapshot sin permiso training
        # no entra en corpus (se comprueba en el pipeline de abajo).

    def test_markdown_training_corpus_export_and_verification(self):
        raw = fixture_text().encode("utf-8")
        raw_other = b"# Otro\n\nTexto sin asignar.\n"
        raw_denied = b"# Privado\n\nNo exportar.\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            (docs / "doc.md").write_bytes(raw)
            (docs / "nullsplit.md").write_bytes(raw_other)
            (docs / "denied.md").write_bytes(raw_denied)
            cfg = root / "config.yaml"
            cfg.write_text(_config_yaml(), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            sources = {
                "doc.md": make_record(raw, "doc-md"),
                "nullsplit.md": make_record(raw_other, "doc-null"),
                "denied.md": make_record(
                    raw_denied, "doc-denied",
                    permissions=(SourcePermission(
                        purpose=PermissionPurpose.KNOWLEDGE,
                        status=PermissionStatus.ALLOWED),),
                ),
            }
            splits = {
                "doc.md": SplitAssignment(split="train", split_group_id="g1"),
                "nullsplit.md": SplitAssignment(split=None),
            }
            result = run_pipeline(config, run_id="run-md", sources=sources,
                                  splits=splits)
            self.assertTrue(result.report.complete)
            self.assertEqual(result.report.schema_version, "1.1")
            self.assertEqual(result.report.counts["accepted"], 2)
            self.assertEqual(result.report.counts["not_assigned"], 1)
            self.assertEqual(result.report.splits, {
                "train": 1, "validation": 0, "test": 0, "unassigned": 1,
            })
            self.assertEqual(result.report.reasons,
                             {"TRAINING_NOT_AUTHORIZED": 1})
            entries = {e["path"]: e for e in load_report_entries(
                result.run_dir / "reports/documents.jsonl")}
            self.assertEqual(entries["denied.md"]["status"], "not_assigned")
            self.assertIsNotNone(entries["denied.md"]["revision_id"])
            self.assertIsNone(entries["denied.md"]["split"])
            self.assertEqual(entries["nullsplit.md"]["status"], "accepted")
            self.assertIsNone(entries["nullsplit.md"]["split"])
            doc_manifest = load_document_ir_manifest(
                result.run_dir / "artifacts/document_ir/manifest.json")
            self.assertEqual(doc_manifest.schema_version, "1.1")
            self.assertEqual(doc_manifest.extractor_name, "markdown")
            self.assertEqual(len(doc_manifest.documents), 3)
            training = load_training_corpus_manifest(
                result.run_dir / "artifacts/training_corpus/manifest.json")
            self.assertEqual(training.schema_version, "1.1")
            self.assertEqual(training.pipeline_name, "document-corpus")
            self.assertEqual(len(training.shards), 1)
            shard = training.shards[0]
            self.assertEqual(shard.schema_version, "1.2")
            self.assertEqual(shard.text_format, "markdown")
            shard_path = (result.run_dir / "artifacts/training_corpus"
                          / shard.path)
            records = list(iter_jsonl_records(shard_path))
            self.assertEqual([r["id"] for r in records], ["doc-md", "doc-null"])
            self.assertEqual(records[0]["schema_version"], "1.2")
            self.assertEqual(records[0]["text_format"], "markdown")
            self.assertEqual(records[0]["split"], "train")
            self.assertIsNone(records[1]["split"])
            store = SnapshotStore(config.project.storage_root,
                                  project_id=config.project.id)
            snapshots = {e.snapshot.document_id: e.snapshot
                         for e in doc_manifest.documents}
            for record in records:
                snapshot = snapshots[record["id"]]
                expected = render_document_markdown(store.read(snapshot))
                self.assertEqual(record["text"], expected.text)
                self.assertEqual(record["text_view"], expected.record_ref())
            self.assertNotIn("No exportar", shard_path.read_text("utf-8"))
            verify_run(result.run_dir, config.project.storage_root)

            # Alterar el texto del shard sin actualizar hashes falla.
            original_bytes = shard_path.read_bytes()
            tampered_records = [dict(record) for record in records]
            tampered_records[0]["text"] += "\nalterado\n"
            tampered_bytes = b"".join(
                encode_text_record(record) for record in tampered_records)
            shard_path.write_bytes(tampered_bytes)
            self.assertCode("SHARD_HASH_MISMATCH",
                            lambda: verify_run(result.run_dir,
                                               config.project.storage_root))
            # Con hashes de manifiesto recalculados, el verificador multibloque
            # sigue detectando la divergencia contra el snapshot.
            manifest_path = (result.run_dir / "artifacts/training_corpus"
                             / "manifest.json")
            manifest_data = json.loads(manifest_path.read_text("utf-8"))
            shard_data = manifest_data["shards"][0]
            shard_data["size_bytes"] = len(tampered_bytes)
            shard_data["file_sha256"] = hashlib.sha256(tampered_bytes).hexdigest()
            manifest_data["counts"]["size_bytes"] = len(tampered_bytes)
            manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")
            self.assertCode("SOURCE_SPAN_MISMATCH",
                            lambda: verify_training_corpus_manifest(
                                manifest_path, config.project.storage_root))
            shard_path.write_bytes(original_bytes)

    def test_plain_multiblock_export_and_legacy_txt_compatibility(self):
        raw = fixture_text().encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            (docs / "doc.md").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(_config_yaml(text_format="plain"),
                           encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            result = run_pipeline(
                config, run_id="run-md-plain",
                sources={"doc.md": make_record(raw, "doc-md")},
                splits={"doc.md": SplitAssignment(split="validation")},
            )
            shard = result.training_corpus_manifest.shards[0]
            self.assertEqual(shard.schema_version, "1.2")
            self.assertEqual(shard.text_format, "plain")
            record = list(iter_jsonl_records(
                result.run_dir / "artifacts/training_corpus"
                / shard.path))[0]
            store = SnapshotStore(config.project.storage_root,
                                  project_id=config.project.id)
            snapshot = result.document_ir_manifest.documents[0].snapshot
            expected = render_document_txt(store.read(snapshot))
            self.assertEqual(record["text"], expected.text)
            self.assertEqual(record["text_view"], expected.record_ref())
            self.assertEqual(record["split"], "validation")
            verify_run(result.run_dir, config.project.storage_root)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw_txt = b"Texto TXT heredado\n"
            (docs / "doc.txt").write_bytes(raw_txt)
            cfg = root / "config.yaml"
            cfg.write_text('''schema_version: "1.1"
project:
  id: "proj1"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: ["*.txt"]
data_curation:
  views:
    document_ir:
      enabled: true
    training_corpus:
      enabled: true
      output:
        format: "jsonl"
        text_format: "plain"
        compression: "gzip"
        include_metadata: true
        max_record_bytes: 33554432
''', encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            result = run_pipeline(
                config, run_id="run-legacy",
                sources={"doc.txt": make_record(raw_txt, "doc-txt")},
                splits={"doc.txt": SplitAssignment(split=None)},
            )
            self.assertEqual(result.report.schema_version, "1.0")
            self.assertEqual(result.document_ir_manifest.schema_version, "1.0")
            self.assertEqual(
                result.training_corpus_manifest.schema_version, "1.0")
            shard = result.training_corpus_manifest.shards[0]
            self.assertEqual(shard.schema_version, "1.1")
            self.assertEqual(shard.text_format, "plain")
            record = list(iter_jsonl_records(
                result.run_dir / "artifacts/training_corpus"
                / shard.path))[0]
            self.assertEqual(record["schema_version"], "1.1")
            self.assertNotIn("text_view", record)
            self.assertEqual(record["text"], "Texto TXT heredado\n")
            verify_run(result.run_dir, config.project.storage_root)

    def test_markdown_view_escapes_markup_and_omits_unsafe_destinations(self):
        raw = (b"# Hola\n\n[malo](ftp://example.com/x) y <script>x</script>\n")
        doc = MarkdownExtractor().extract(
            Source(make_record(raw), raw)).document
        view = render_document_markdown(doc)
        self.assertNotIn("ftp://", view.text)
        self.assertNotIn("<script>", view.text)
        self.assertIn("\\<script\\>", view.text)
        self.assertIn("malo", view.text)


if __name__ == "__main__":
    unittest.main()
