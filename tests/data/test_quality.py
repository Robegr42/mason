import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mason.contracts import (ContractError, DocumentRevision, PermissionPurpose,
                             PermissionStatus, SourcePermission, SourceRecord,
                             SourceStatus, canonical_sha256, sha256_bytes)
from mason.data import (Block, Diagnostic, Document, Provenance, Severity,
                        SnapshotStore, SplitAssignment, evaluate_quality,
                        iter_jsonl_records, load_config_data, load_config_yaml,
                        load_report_entries, load_training_corpus_manifest,
                        normalize_document, run_pipeline, run_pipeline_yaml,
                        stable_block_id, verify_run)
from mason.data.document import derived_digest


def _make_document(blocks, *, document_id="doc", diagnostics=(),
                   partial=False):
    built = []
    for index, item in enumerate(blocks):
        text, kind = item[0], item[1]
        page = item[2] if len(item) > 2 else None
        locator = f"text:{index}"
        provenance = Provenance(
            "s1", "v1", locator, page=page, extractor="test",
            extractor_version="1.0",
        )
        leaf_partial = partial if len(blocks) == 1 else False
        built.append(Block(
            stable_block_id(document_id, locator), kind, text, (provenance,),
            partial=leaf_partial, page=page, locator=locator,
        ))
    blocks_tuple = tuple(built)
    digest = derived_digest(blocks_tuple)
    revision = DocumentRevision(
        document_id=document_id,
        revision_id="r-" + canonical_sha256({
            "document_id": document_id, "derived": digest,
        }),
        source_id="s1",
        source_revision="v1",
        source_sha256="a" * 64,
        derived_sha256=digest,
        extractor_name="test",
        extractor_version="1.0",
        ir_schema_version="1.1",
    )
    return Document("p", revision, blocks_tuple, tuple(diagnostics),
                    partial=partial)


def _config_text(*, training_enabled=True):
    return f'''schema_version: "1.1"
project:
  id: "proj1"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: ["*.txt"]
data_curation:
  extraction:
    allow_partial_documents: false
  views:
    document_ir:
      enabled: true
    training_corpus:
      enabled: {str(training_enabled).lower()}
      output:
        format: "jsonl"
        text_format: "plain"
        compression: "gzip"
        include_metadata: true
        max_record_bytes: 33554432
'''


def _source(raw, document_id="doc"):
    return SourceRecord(
        project_id="proj1",
        source_id=f"s-{document_id}",
        source_revision="v1",
        source_type="text",
        source_sha256=sha256_bytes(raw),
        document_id=document_id,
        permissions=(SourcePermission(
            purpose=PermissionPurpose.TRAINING,
            status=PermissionStatus.ALLOWED,
        ),),
        status=SourceStatus.ACCEPTED,
    )


class QualityTests(unittest.TestCase):
    def test_extraction_and_content_quality_are_separate(self):
        document = _make_document([("Hola mundo \u65e5\u672c\u8a9e\n", "text")])
        report = evaluate_quality(document)
        self.assertEqual(report.decision, "accept")
        self.assertEqual(report.reason_codes, ())
        self.assertEqual(report.blockers, ())
        self.assertEqual(report.extraction_quality["status"], "ok")
        self.assertEqual(report.extraction_quality["characters"],
                         len("Hola mundo \u65e5\u672c\u8a9e\n"))
        self.assertEqual(report.extraction_quality["scripts"],
                         {"han": 3, "latin": 9})
        coverage = report.extraction_quality["coverage"]
        self.assertTrue(coverage["complete"])
        self.assertIsNone(coverage["page_coverage_ratio"])
        self.assertEqual(report.extraction_quality["normalization"]["changes"], None)
        content = report.content_quality
        self.assertFalse(content["evaluated"])
        self.assertEqual(content["decision"], "abstain")
        self.assertIn("CONTENT_QUALITY_NOT_CALIBRATED",
                      content["reason_codes"])
        for key in ("profile_fit", "linguistic_quality", "relevance",
                    "overall_quality"):
            self.assertIsNone(content["metrics"][key])
        self.assertIsNone(content["orientative_score"])
        self.assertFalse(content["score_calibrated"])
        data = report.to_dict()
        self.assertFalse(data["calibrated"])
        self.assertEqual(type(report).from_dict(data), report)
        diagnostic = report.diagnostic()
        self.assertEqual(diagnostic.code, "QUALITY_ACCEPTED")
        self.assertEqual(diagnostic.severity, Severity.INFO)
        serialized = json.dumps(diagnostic.to_dict(), ensure_ascii=False)
        self.assertNotIn("Hola", serialized)

        abstained = evaluate_quality(document, require_content_quality=True)
        self.assertEqual(abstained.decision, "abstain")
        self.assertEqual(abstained.reason_codes, ("CONTENT_QUALITY_ABSTAINED",))
        self.assertTrue(abstained.content_required)
        self.assertEqual(abstained.diagnostic().code, "QUALITY_ABSTAINED")

    def test_critical_failures_block_or_abstain(self):
        replacement = _make_document(
            [("texto \ufffd roto\n", "text")],
            diagnostics=(Diagnostic("REPLACEMENT_CHARACTER",
                                    "Source contains replacement character",
                                    Severity.WARNING),),
        )
        rejected = evaluate_quality(replacement)
        self.assertEqual(rejected.decision, "reject")
        self.assertIn("REPLACEMENT_CHARACTER", rejected.blockers)
        self.assertEqual(rejected.diagnostic().code, "QUALITY_REJECTED")
        self.assertGreater(
            rejected.extraction_quality["unicode"]["replacement_ratio"], 0)

        undetermined = _make_document([("texto \ufffd literal\n", "text")])
        abstained = evaluate_quality(undetermined)
        self.assertEqual(abstained.decision, "abstain")
        self.assertIn("REPLACEMENT_CHARACTER_ORIGIN_UNDETERMINED",
                      abstained.abstentions)

        controls = evaluate_quality(_make_document([("a\x00b\x7fc", "text")]))
        self.assertEqual(controls.decision, "reject")
        self.assertIn("NUL_CHARACTER", controls.blockers)
        self.assertIn("CONTROL_CHARACTER", controls.blockers)
        self.assertEqual(
            controls.extraction_quality["unicode"]["disallowed_control_chars"], 2)

        cid = evaluate_quality(_make_document([("texto (cid:12)\n", "text")]))
        self.assertEqual(cid.decision, "reject")
        self.assertIn("UNRESOLVED_CID", cid.blockers)
        self.assertEqual(cid.extraction_quality["unicode"]["cid_markers"], 1)

        partial = evaluate_quality(_make_document(
            [("texto parcial\n", "text")], partial=True))
        self.assertEqual(partial.decision, "reject")
        self.assertIn("INCOMPLETE_COVERAGE", partial.blockers)
        self.assertFalse(partial.extraction_quality["coverage"]["complete"])

        blank = evaluate_quality(_make_document([("   \n\t", "text")]))
        self.assertEqual(blank.decision, "reject")
        self.assertIn("TEXT_UNREADABLE", blank.blockers)

    def test_controls_removed_by_prose_normalization_still_block(self):
        original = _make_document([("a\x00b\x7fc\n", "paragraph")])
        normalized = normalize_document(original)
        self.assertTrue(normalized.report.changed)
        self.assertEqual(normalized.document.blocks[0].text, "abc\n")
        self.assertEqual(
            [change.rule for change in normalized.report.changes],
            ["control-cleanup"],
        )
        report = evaluate_quality(
            normalized.document,
            normalization_report=normalized.report,
        )
        self.assertEqual(report.decision, "reject")
        self.assertIn("CONTROL_CHARACTER", report.blockers)
        self.assertEqual(
            report.extraction_quality["unicode"]["disallowed_control_chars"],
            0,
        )
        report_without_argument = evaluate_quality(normalized.document)
        self.assertEqual(report_without_argument.decision, "reject")
        self.assertIn("CONTROL_CHARACTER",
                      report_without_argument.blockers)

    def test_warnings_review_and_scripts_are_not_penalized(self):
        pua = evaluate_quality(_make_document([("texto \ue000\n", "text")]))
        self.assertEqual(pua.decision, "review")
        self.assertEqual(pua.reason_codes, ("PUA_CHARACTERS_PRESENT",))
        self.assertEqual(
            pua.extraction_quality["unicode"]["private_use_chars"], 1)

        warning = _make_document(
            [("caf\u00c3\u00a9\n", "text")],
            diagnostics=(Diagnostic("SUSPECT_ENCODING", "Possible mojibake",
                                    Severity.WARNING),),
        )
        warned = evaluate_quality(warning)
        self.assertEqual(warned.decision, "review")
        self.assertIn("SUSPECT_ENCODING", warned.warnings)

        error = _make_document(
            [("texto\n", "text")],
            diagnostics=(Diagnostic("EXTRACTION_ERROR", "failed",
                                    Severity.ERROR),),
        )
        failed = evaluate_quality(error)
        self.assertEqual(failed.decision, "reject")
        self.assertIn("EXTRACTION_DIAGNOSTIC_ERROR", failed.blockers)

        for text, kind in (
            ("\u65e5\u672c\u8a9e \ud55c\uae00 \u0639\u0631\u0628\u064a\u0629\n", "text"),
            ("def f(x):\n    return x * 2  # \u03c0\n", "code"),
            ("x = \u221a(2) + \u03b1\n", "equation"),
        ):
            with self.subTest(kind=kind):
                report = evaluate_quality(_make_document([(text, kind)]))
                self.assertEqual(report.decision, "accept")
                self.assertEqual(report.reason_codes, ())

    def test_coverage_pages_and_missing_pages_are_explicit(self):
        document = _make_document([
            ("p\u00e1gina uno\n", "text", 1),
            ("p\u00e1gina dos\n", "text", 2),
        ])
        report = evaluate_quality(document)
        coverage = report.extraction_quality["coverage"]
        self.assertEqual(coverage["pages_observed"], (1, 2))
        self.assertEqual(coverage["blocks_without_page"], 0)
        self.assertIsNone(coverage["page_coverage_ratio"])
        self.assertEqual(
            report.to_dict()["extraction_quality"]["coverage"]
            ["pages_observed"], [1, 2])
        no_page = _make_document([("sin p\u00e1gina\n", "text")])
        coverage = evaluate_quality(no_page).extraction_quality["coverage"]
        self.assertEqual(coverage["pages_observed"], ())
        self.assertEqual(coverage["blocks_without_page"], 1)

        normalized = normalize_document(
            _make_document([("Cafe\u0301\n", "paragraph")]))
        other_report = normalize_document(
            _make_document([("otro\n", "text")])).report
        with self.assertRaises(ContractError) as ctx:
            evaluate_quality(normalized.document,
                             normalization_report=other_report)
        self.assertEqual(ctx.exception.code, "INVALID_QUALITY_INPUT")


class PipelineQualityIntegrationTests(unittest.TestCase):
    def assertCode(self, code, fn):
        with self.assertRaises(ContractError) as ctx:
            fn()
        self.assertEqual(ctx.exception.code, code)
        return ctx.exception

    def test_generic_txt_preserves_code_and_verse_without_derivation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = "x =  1\npoema  con pausa\n".encode("utf-8")
            (docs / "doc.txt").write_bytes(raw)
            config_path = root / "config.yaml"
            config_path.write_text(_config_text(), encoding="utf-8")
            config = load_config_yaml(config_path, authorized_root=root)
            result = run_pipeline(
                config, run_id="run-generic-txt",
                sources={"doc.txt": _source(raw, "doc-txt")},
                splits={"doc.txt": SplitAssignment(split="train",
                                                   split_group_id="g1")},
            )
            self.assertTrue(result.report.complete)
            self.assertEqual(result.report.counts["accepted"], 1)
            record = list(iter_jsonl_records(
                result.run_dir / "artifacts" / "training_corpus"
                / result.training_corpus_manifest.shards[0].path))[0]
            self.assertEqual(record["text"], "x =  1\npoema  con pausa\n")
            selected_ref = result.document_ir_manifest.documents[0].snapshot
            self.assertEqual(selected_ref.extractor_name, "plaintext")
            store = SnapshotStore(config.project.storage_root,
                                  project_id=config.project.id)
            selected = store.read(selected_ref)
            self.assertEqual(selected.blocks[0].kind, "text")
            self.assertEqual(selected.blocks[0].text,
                             "x =  1\npoema  con pausa\n")
            self.assertIsNone(selected.revision.parent_revision_id)
            self.assertNotIn("NORMALIZATION_APPLIED",
                             [item.code for item in selected.diagnostics])
            rows = [json.loads(line) for line in (
                result.run_dir / "reports" / "diagnostics.jsonl"
            ).read_text("utf-8").splitlines()]
            quality_rows = [
                row["diagnostic"] for row in rows
                if row["diagnostic"]["code"].startswith("QUALITY_")
            ]
            self.assertEqual(len(quality_rows), 1)
            self.assertEqual(quality_rows[0]["code"], "QUALITY_ACCEPTED")
            normalization = quality_rows[0]["details"]["quality"][
                "extraction_quality"]["normalization"]
            self.assertTrue(normalization["report_available"])
            self.assertFalse(normalization["changed"])
            self.assertEqual(normalization["changes"], 0)
            self.assertEqual(normalization["abstained_blocks"], 1)
            self.assertNotIn("poema", json.dumps(quality_rows[0],
                                                 ensure_ascii=False))
            verify_run(result.run_dir, config.project.storage_root)

    def test_typed_prose_normalization_lineage_quality_and_export(self):
        from dataclasses import replace
        from mason.data.ingestion import dispatch as real_dispatch

        def typed_prose_dispatch(entry, registry, name, source):
            dispatched = real_dispatch(entry, registry, name, source)
            document = dispatched.result.document
            if document is None:
                return dispatched
            blocks = tuple(replace(block, kind="paragraph")
                           for block in document.blocks)
            digest = derived_digest(blocks)
            revision = replace(
                document.revision,
                revision_id="r-" + canonical_sha256({
                    "document_id": document.revision.document_id,
                    "derived_sha256": digest,
                    "source_sha256": document.revision.source_sha256,
                }),
                derived_sha256=digest,
            )
            typed_document = replace(document, revision=revision,
                                     blocks=blocks)
            return replace(
                dispatched,
                result=replace(dispatched.result,
                               document=typed_document),
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = "Cafe\u0301  con  espacio  \n".encode("utf-8")
            (docs / "doc.txt").write_bytes(raw)
            config_path = root / "config.yaml"
            config_path.write_text(_config_text(), encoding="utf-8")
            config = load_config_yaml(config_path, authorized_root=root)
            with patch("mason.data.pipelines.txt.dispatch",
                       side_effect=typed_prose_dispatch):
                result = run_pipeline(
                    config, run_id="run-norm",
                    sources={"doc.txt": _source(raw, "doc-norm")},
                    splits={"doc.txt": SplitAssignment(
                        split="train", split_group_id="g1")},
                )
            self.assertTrue(result.report.complete)
            self.assertEqual(result.report.counts["accepted"], 1)
            record = list(iter_jsonl_records(
                result.run_dir / "artifacts" / "training_corpus"
                / result.training_corpus_manifest.shards[0].path))[0]
            self.assertEqual(record["text"], "Caf\u00e9 con espacio\n")
            selected_ref = result.document_ir_manifest.documents[0].snapshot
            self.assertEqual(selected_ref.extractor_name, "normalization")
            store = SnapshotStore(config.project.storage_root,
                                  project_id=config.project.id)
            selected = store.read(selected_ref)
            self.assertEqual(selected.blocks[0].text,
                             "Caf\u00e9 con espacio\n")
            parent_id = selected.revision.parent_revision_id
            self.assertIsNotNone(parent_id)
            self.assertNotEqual(parent_id, selected.revision.revision_id)
            parent = store.load(parent_id)
            self.assertEqual(parent.blocks[0].kind, "paragraph")
            self.assertEqual(parent.blocks[0].text,
                             "Cafe\u0301  con  espacio  \n")
            self.assertIsNone(parent.revision.parent_revision_id)
            self.assertIn("NORMALIZATION_APPLIED",
                          [item.code for item in selected.diagnostics])
            second = normalize_document(selected)
            self.assertFalse(second.report.changed)
            self.assertIs(second.document, selected)
            rows = [json.loads(line) for line in (
                result.run_dir / "reports" / "diagnostics.jsonl"
            ).read_text("utf-8").splitlines()]
            quality_rows = [
                row["diagnostic"] for row in rows
                if row["diagnostic"]["code"].startswith("QUALITY_")
            ]
            self.assertEqual(len(quality_rows), 1)
            self.assertEqual(quality_rows[0]["code"], "QUALITY_ACCEPTED")
            self.assertEqual(
                quality_rows[0]["details"]["quality"]["extraction_quality"]
                ["normalization"]["changes"], 3)
            self.assertNotIn("Caf\u00e9",
                             json.dumps(quality_rows[0], ensure_ascii=False))
            verify_run(result.run_dir, config.project.storage_root)

    def test_quality_review_and_reject_gate_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            review_raw = "caf\u00c3\u00a9\n".encode("utf-8")
            (docs / "review.txt").write_bytes(review_raw)
            config_path = root / "config.yaml"
            config_path.write_text(_config_text(), encoding="utf-8")
            config = load_config_yaml(config_path, authorized_root=root)
            reviewed = run_pipeline(
                config, run_id="run-review",
                sources={"review.txt": _source(review_raw, "doc-review")},
            )
            self.assertEqual(reviewed.report.counts["not_assigned"], 1)
            self.assertEqual(reviewed.report.reasons,
                             {"QUALITY_REVIEW_REQUIRED": 1})
            self.assertTrue(reviewed.report.complete)
            self.assertEqual(reviewed.training_corpus_manifest.shards, ())
            entry = load_report_entries(
                reviewed.run_dir / "reports" / "documents.jsonl")[0]
            self.assertEqual(entry["status"], "not_assigned")
            self.assertEqual(entry["reason_code"], "QUALITY_REVIEW_REQUIRED")
            self.assertIsNotNone(entry["revision_id"])
            verify_run(reviewed.run_dir, config.project.storage_root)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            reject_raw = "texto (cid:12)\n".encode("utf-8")
            (docs / "reject.txt").write_bytes(reject_raw)
            config_path = root / "config.yaml"
            config_path.write_text(_config_text(), encoding="utf-8")
            config = load_config_yaml(config_path, authorized_root=root)
            rejected = run_pipeline(
                config, run_id="run-reject",
                sources={"reject.txt": _source(reject_raw, "doc-reject")},
            )
            self.assertEqual(rejected.report.counts["rejected"], 1)
            self.assertEqual(rejected.report.reasons, {"QUALITY_REJECTED": 1})
            self.assertTrue(rejected.report.complete)
            self.assertEqual(len(rejected.document_ir_manifest.documents), 0)
            self.assertEqual(rejected.training_corpus_manifest.shards, ())
            entry = load_report_entries(
                rejected.run_dir / "reports" / "documents.jsonl")[0]
            self.assertEqual(entry["status"], "rejected")
            self.assertEqual(entry["reason_code"], "QUALITY_REJECTED")
            self.assertIsNone(entry["revision_id"])
            quality_diag = next(
                item for item in entry["diagnostics"]
                if item["code"] == "QUALITY_REJECTED"
            )
            self.assertIn("UNRESOLVED_CID",
                          quality_diag["details"]["quality"]["blockers"])
            verify_run(rejected.run_dir, config.project.storage_root)

    def test_ocr_configuration_is_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            base_yaml = _config_text()
            variants = [
                base_yaml.replace("data_curation:\n",
                                  "data_curation:\n  ocr: true\n"),
                base_yaml.replace("data_curation:\n",
                                  "data_curation:\n  ocr_enabled: true\n"),
                base_yaml.replace("data_curation:\n",
                                  "data_curation:\n  use_ocr: false\n"),
                base_yaml.replace("data_curation:\n",
                                  "data_curation:\n  backend: \"pytesseract\"\n"),
                base_yaml.replace("data_curation:\n",
                                  "data_curation:\n  adapter: \"text_recognition\"\n"),
            ]
            with patch("mason.data.pipelines.txt.dispatch") as dispatch_mock:
                for index, text in enumerate(variants):
                    with self.subTest(index=index):
                        config_path = root / f"ocr-{index}.yaml"
                        config_path.write_text(text, encoding="utf-8")
                        self.assertCode(
                            "OCR_FORBIDDEN",
                            lambda config_path=config_path: load_config_yaml(
                                config_path, authorized_root=root),
                        )
                        self.assertCode(
                            "OCR_FORBIDDEN",
                            lambda config_path=config_path: run_pipeline_yaml(
                                config_path, run_id=f"run-ocr-{index}",
                                sources={}, authorized_root=root),
                        )
                dispatch_mock.assert_not_called()

            base = {
                "schema_version": "1.1",
                "project": {"id": "proj1", "storage_root": "storage"},
                "knowledge_source": {"type": "local", "path": "docs"},
                "data_curation": {
                    "views": {
                        "document_ir": {"enabled": True},
                        "training_corpus": {"enabled": False},
                    }
                },
            }
            for key, value in (("ocr", True), ("ocr_enabled", True),
                               ("use_ocr", True)):
                data = json.loads(json.dumps(base))
                data["data_curation"][key] = value
                self.assertCode(
                    "OCR_FORBIDDEN",
                    lambda data=data: load_config_data(
                        data, base_dir=root, authorized_root=root),
                )
            data = json.loads(json.dumps(base))
            data["data_curation"]["views"]["training_corpus"]["output"] = {
                "format": "jsonl", "text_format": "plain",
                "compression": "gzip", "include_metadata": True,
                "max_record_bytes": 1024, "ocr_engine": "easyocr",
            }
            self.assertCode(
                "OCR_FORBIDDEN",
                lambda data=data: load_config_data(
                    data, base_dir=root, authorized_root=root),
            )


if __name__ == "__main__":
    unittest.main()
