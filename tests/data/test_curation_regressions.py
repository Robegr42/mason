"""Synthetic corpus regression cases. No external engines or private data."""
from pathlib import Path
import tempfile
import unittest

from mason.contracts import ContractError
from mason.data import (PdfExtractor, SplitAssignment, load_config_yaml,
                        load_report_entries, render_document_txt, run_pipeline,
                        verify_run)
from tests.data.test_pipeline_txt import config_text, make_source
from tests.data.test_pdf_structure import (_ops, build_pdf, make_source as pdf_source,
                                         _config_yaml, make_record, training_permission)


class CurationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "docs"
        self.docs.mkdir()

    def execute(self, files, *, splits=None, sources=None, yaml=None, run_id="sample"):
        for name, raw in files.items():
            (self.docs / name).write_bytes(raw)
        if sources is None:
            sources = {k: make_source(v, document_id=k) for k, v in files.items()}
        path = self.root / "config.yaml"
        path.write_text(yaml or config_text(), encoding="utf-8")
        config = load_config_yaml(path, authorized_root=self.root)
        result = run_pipeline(config, run_id=run_id, sources=sources, splits=splits)
        verify_run(result.run_dir, config.project.storage_root)
        return load_report_entries(result.run_dir / "reports/documents.jsonl")

    def test_group_or_normalized_text_cannot_cross_splits(self):
        for raw, group in [(b"Other", "g"), (b"\xef\xbb\xbfSame", "h"), (b"Same", "h")]:
            with self.subTest(raw=raw), self.assertRaises(ContractError) as ctx:
                self.execute({"a.txt": b"Same", "b.txt": raw}, splits={
                    "a.txt": SplitAssignment("train", "g"),
                    "b.txt": SplitAssignment("test", group)})
            self.assertEqual(ctx.exception.code, "SPLIT_CONFLICT")
            self.assertFalse(list(self.root.rglob("sample")))

    def test_representative_must_be_eligible(self):
        raw = b"Authorized copy"
        rows = self.execute({"a.txt": raw, "b.txt": raw}, sources={
            "b.txt": make_source(raw, document_id="registered")})
        self.assertEqual(rows[1]["status"], "accepted")

    def test_same_text_keeps_both_revisions(self):
        rows = self.execute({"a.txt": b"Same", "b.txt": b"\xef\xbb\xbfSame"})
        self.assertEqual([row["status"] for row in rows], ["accepted", "not_assigned"])
        self.assertEqual(rows[1]["reason_code"], "DUPLICATE_CONTENT")
        self.assertTrue(all(row["revision_id"] for row in rows))

    def extract(self, pages):
        raw = build_pdf([{"content": _ops(*page)} for page in pages])
        return PdfExtractor(layout=True, structure=True, elements=True).extract(
            pdf_source(raw)).document

    def test_titles_and_lexical_hyphens(self):
        doc = self.extract([[(20, 275, f"Artículo {i}"), (215, 180, "teórico-"),
                             (20, 164, "práctico")] for i in range(1, 4)])
        text = render_document_txt(doc).text
        for i in range(1, 4):
            self.assertIn(f"Artículo {i}", text)
        self.assertIn("teórico-práctico", text)

    def test_ambiguous_note_and_prefix_caption(self):
        doc = self.extract([[(20, 210, "See Figure 10 and [1]"),
                             (20, 180, "Again [1]"), (20, 140, "[1] Note"),
                             (20, 100, "Figure 1: Caption")]])
        self.assertFalse(any(b.kind in {"footnote", "caption"} for b in doc.leaves()))
        self.assertEqual(sum("element_uncertain" in b.attributes for b in doc.leaves()), 2)

    def test_table_note_does_not_break_other_documents(self):
        files = {"a.pdf": build_pdf([{"content": _ops((20, 170, "Good page"))}]),
                 "b.pdf": build_pdf([{"content": _ops((20, 190, "A [1] | B"),
                                                       (20, 165, "C | D"),
                                                       (20, 130, "[1] Note"))}])}
        yaml = _config_yaml(training=True).replace("      max_pages: 100",
            "      layout: true\n      structure: true\n      elements: true\n      max_pages: 100")
        rows = self.execute(files, yaml=yaml, sources={
            k: make_record(v, k, training_permission()) for k, v in files.items()})
        self.assertEqual(rows[0]["status"], "accepted")
        self.assertTrue(rows[1]["revision_id"])

    def test_privacy_exclusion_before_retention(self):
        raw = b"contact@example.invalid"
        other = b"password=" + b"x" * 12
        rows = self.execute({"email.txt": raw, "secret.txt": other, "good.txt": b"Public"},
                            yaml=config_text().replace("  views:", "  privacy: {}\n  views:"))
        self.assertEqual([r["reason_code"] for r in rows],
                         ["POSSIBLE_EMAIL", None, "POSSIBLE_SECRET"])
        for path in (self.root / "storage").rglob("*"):
            if path.is_file():
                self.assertNotIn(raw, path.read_bytes())
                self.assertNotIn(other, path.read_bytes())

    def test_license_restriction_does_not_transfer_permissions(self):
        from dataclasses import replace
        raw = b"Same bytes"
        sources = {k: make_source(raw, document_id=k) for k in ("a.txt", "b.txt")}
        sources["b.txt"] = replace(sources["b.txt"], license="CC0")
        yaml = config_text().replace("  views:", "  privacy:\n    allowed_licenses: [CC0]\n  views:")
        rows = self.execute({k: raw for k in sources}, sources=sources, yaml=yaml)
        self.assertEqual(rows[1]["status"], "accepted")
        self.assertEqual(rows[0]["status"], "alias")

    def test_repeated_word_is_insufficient(self):
        from mason.data.quality.language import LocalLexiconDetector
        from tests.data.test_quality_profiles import MODEL
        detector = LocalLexiconDetector(MODEL, "sample")
        self.assertFalse(detector.detect("the the the", "a").labels)
        self.assertEqual(detector.detect("the and with", "a").labels, ("en",))

    def test_resume_reuses_verified_extraction_after_interrupt(self):
        from unittest.mock import patch
        from mason.data.pipelines import txt
        yaml = config_text().replace("  views:", "  checkpoints: true\n  views:")
        files = {"a.txt": b"Alpha", "b.txt": b"Beta"}
        original = txt.dispatch
        def interrupt(entry, *args, **kwargs):
            if entry.path == "b.txt":
                raise KeyboardInterrupt
            return original(entry, *args, **kwargs)
        with patch.object(txt, "dispatch", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            self.execute(files, yaml=yaml)
        with patch.object(txt, "dispatch", wraps=original) as dispatch:
            rows = self.execute(files, yaml=yaml)
            self.assertEqual(dispatch.call_count, 1)
        self.assertEqual([row["status"] for row in rows], ["accepted", "accepted"])
        with patch.object(txt, "dispatch", wraps=original) as dispatch:
            self.execute({**files, "a.txt": b"Changed"}, yaml=yaml, run_id="changed")
            self.assertEqual(dispatch.call_count, 1)

    def test_constitution_reader_requires_own_permission(self):
        from dataclasses import replace
        from mason.contracts import SourceStatus
        from mason.constitution.sources.curated import SnapshotReader, SourceError
        from mason.data import SnapshotStore
        from tests.data.test_document_ir import fixture
        document, source = fixture()
        store = SnapshotStore(self.root, project_id=source.project_id)
        reader = SnapshotReader(store, replace(source, status=SourceStatus.ACCEPTED),
                                store.write(document))
        self.assertIsNone(reader.get_document("other", "doc", "rev1"))
        result = reader.get_document("project", "doc", "rev1")
        self.assertEqual(result.revision, document.revision)
        self.assertEqual([b.text for b in result.leaves()], [b.text for b in document.leaves()])
        denied = replace(reader, source=replace(reader.source, permissions=()))
        with self.assertRaises(SourceError):
            denied.get_document("project", "doc", "rev1")

    def test_unicode_evidence_through_sqlite_and_snapshot(self):
        from mason.contracts import (PermissionPurpose, SourcePermission, PermissionStatus,
                                     EvidenceSpan, exact_text_sha256)
        from mason.constitution.persistence import SQLiteStore
        from mason.constitution.sources import register, verify_span
        from mason.constitution.sources.curated import SnapshotReader
        from mason.data import SnapshotStore, PlaintextExtractor, Source
        from tests.constitution.fixtures import PROJECT_ID, make_project
        raw = "Árbol 🌱 y paz".encode()
        source = make_source(raw, project_id=PROJECT_ID, document_id="doc",
            permissions=(SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                                          status=PermissionStatus.ALLOWED),))
        doc = PlaintextExtractor().extract(Source(source, raw)).document
        store = SnapshotStore(self.root, project_id=PROJECT_ID)
        reader = SnapshotReader(store, source, store.write(doc))
        repo = SQLiteStore(":memory:")
        self.addCleanup(repo.close)
        state = repo.create_project(make_project())
        rev = doc.revision
        register(repo, source, reader.get_document(PROJECT_ID, "doc", rev.revision_id),
                 expected_revision=state.revision)
        span = EvidenceSpan(span_id="span", source_id=source.source_id,
                            source_revision=source.source_revision, document_id="doc",
                            revision_id=rev.revision_id, derived_sha256=rev.derived_sha256,
                            block_id=doc.leaves()[0].block_id, offset_start=6, offset_end=7,
                            excerpt_sha256=exact_text_sha256("🌱"))
        self.assertEqual(verify_span(repo, reader, PROJECT_ID, span), "🌱")

    def test_unassigned_copy_cannot_bridge_two_splits(self):
        for raw in (b"Same", b"\xef\xbb\xbfSame"):
            with self.subTest(raw=raw), self.assertRaises(ContractError) as ctx:
                self.execute({"a.txt": b"Train", "b.txt": b"Same", "c.txt": raw},
                    splits={"a.txt": SplitAssignment("train", "work"),
                            "b.txt": SplitAssignment(None, "work"),
                            "c.txt": SplitAssignment("test", "other")})
            self.assertEqual(ctx.exception.code, "SPLIT_CONFLICT")

    def test_duplicate_receipt_must_point_to_selected_revision(self):
        from mason.data.reports.run_report import _verify_selection
        from mason.data import load_document_ir_manifest
        rows = self.execute({"a.txt": b"Same", "b.txt": b"\xef\xbb\xbfSame"})
        manifest = load_document_ir_manifest(next(
            self.root.rglob("document_ir/manifest.json")))
        refs = {item.path: item.snapshot for item in manifest.documents}
        rows[1]["diagnostics"][-1]["details"]["representative"] = "b.txt"
        with self.assertRaises(ContractError):
            _verify_selection(rows, refs, self.root / "storage", "proj1")

    def test_denied_binary_copy_cannot_hide_allowed_source(self):
        from dataclasses import replace
        raw = b"Training text"
        sources = {k: make_source(raw, document_id=k) for k in ("a.txt", "b.txt")}
        sources["a.txt"] = replace(sources["a.txt"], permissions=())
        rows = self.execute({k: raw for k in sources}, sources=sources)
        self.assertEqual([row["status"] for row in rows], ["alias", "accepted"])
        self.assertEqual(rows[1]["source_id"], sources["b.txt"].source_id)

    def test_checkpoint_corruption_and_permission_change(self):
        from dataclasses import replace
        from unittest.mock import patch
        from mason.data.pipelines import txt
        yaml = config_text().replace("  views:", "  checkpoints: true\n  views:")
        files = {"a.txt": b"Example"}
        self.execute(files, yaml=yaml)
        next(self.root.rglob("checkpoints/*.json")).write_bytes(b"{}")
        with patch.object(txt, "dispatch", wraps=txt.dispatch) as dispatch:
            self.execute(files, yaml=yaml, run_id="repaired")
            self.assertEqual(dispatch.call_count, 1)
        denied = replace(make_source(files["a.txt"], document_id="a.txt"), permissions=())
        rows = self.execute(files, yaml=yaml, sources={"a.txt": denied}, run_id="denied")
        self.assertEqual(rows[0]["reason_code"], "TRAINING_NOT_AUTHORIZED")
