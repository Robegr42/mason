"""Synthetic opt-in structural PDF repair tests (CORPUS-16)."""
from io import BytesIO
import base64
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mason.contracts import ContractError, SourceRecord, SourceStatus, sha256_bytes
from mason.data import (Document, InventoryRequest, SnapshotStore, SplitAssignment,
                        inventory, load_config_yaml, load_report_entries,
                        render_document_markdown, render_document_txt, run_pipeline,
                        verify_document_view, verify_run)
from mason.data.config import ExtractionConfig, PdfExtractionConfig
from mason.data.document import ExtractionState, Source, thaw_json
from mason.data.extractors.pdf import PdfExtractor, preflight_pdf, PdfInspectionError
from mason.data.extractors.pdf_repair import (DerivedSource, POLICY_VERSION,
                                              RECEIPT_SCHEMA_VERSION, RepairLimits,
                                              RepairOutcome, limits, repair_limits_for,
                                              repair_pdf, validate_document_repair,
                                              validate_repair_diagnostic,
                                              validate_repair_lineage)
from pypdf import PdfReader, PdfWriter

from tests.data.test_pdf import (_config_yaml, _text_content, build_pdf,
                                 make_record, make_source, training_permission)
from tests.data.test_pdf_recovery import build_recovery_pdf, _identity_tu


def _damaged_pdf(raw: bytes) -> bytes:
    index = raw.rfind(b"startxref\n")
    end = raw.find(b"\n", index + 10)
    return raw[:index] + b"startxref\n1" + raw[end:]


def _valid_two_page_pdf(*, text: str = "Texto reparado") -> bytes:
    return build_pdf([
        {"content": _text_content(text)},
        {"content": _text_content("Segunda pagina")},
    ])


def _encrypted_pdf(raw: bytes) -> bytes:
    writer = PdfWriter()
    writer.clone_document_from_reader(PdfReader(BytesIO(raw)))
    writer.encrypt("secreto")
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _write_fake_qpdf(directory: Path, mode: str = "repair",
                     payload: bytes | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "qpdf"
    encoded = base64.b64encode(payload or b"").decode("ascii")
    body = f'''#!/usr/bin/env python3
import base64, sys, time
mode = {mode!r}
payload = base64.b64decode({encoded!r})
if "--version" in sys.argv:
    print("qpdf version 11.9.1")
    raise SystemExit(0)
inp, outp = sys.argv[-2], sys.argv[-1]
if mode == "sleep":
    time.sleep(5)
    raise SystemExit(0)
if mode == "nonzero":
    raise SystemExit(3)
if mode == "malloc":
    allocation = bytearray(2 * 1024 ** 3)
    raise SystemExit(0)
data = open(inp, "rb").read()
if mode == "repair":
    idx = data.rfind(b"startxref\\n")
    end = data.find(b"\\n", idx + 10)
    xref = data.rfind(b"\\nxref\\n")
    if xref >= 0:
        xref += 1
    if idx >= 0 and xref >= 0:
        data = data[:idx] + b"startxref\\n" + str(xref).encode() + data[end:]
elif mode == "unchanged":
    pass
elif mode == "invalid":
    data = b"%PDF-1.4\\nnot a valid pdf body\\n"
elif mode == "replace":
    data = payload
elif mode == "oversize":
    data = b"%PDF-1.4\\n" + b"A" * 4096
elif mode == "missing":
    raise SystemExit(0)
open(outp, "wb").write(data)
'''
    script.write_text(body, encoding="utf-8")
    script.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    return script


def _repair_config(tmp: Path, *, repair: bool = True,
                   extra: str = "") -> object:
    root = tmp / "project"
    (root / "docs").mkdir(parents=True, exist_ok=True)
    cfg = root / "config.yaml"
    text = _config_yaml()
    if repair:
        text = text.replace("      max_pages: 100",
                            "      max_pages: 100\n      repair: true")
    if extra:
        text = text.replace("      max_pages: 100",
                            "      max_pages: 100\n" + extra)
    cfg.write_text(text, encoding="utf-8")
    return root, load_config_yaml(cfg, authorized_root=root)


def _path_with(bin_dir: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    return env


class PdfStructuralRepairTests(unittest.TestCase):
    def test_inventory_selects_repair_pending_without_repairing(self):
        valid = _valid_two_page_pdf()
        damaged = _damaged_pdf(valid)
        encrypted = _encrypted_pdf(valid)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = root / "docs"
            files.mkdir()
            (files / "good.pdf").write_bytes(valid)
            (files / "damaged.pdf").write_bytes(damaged)
            (files / "encrypted.pdf").write_bytes(encrypted)
            (files / "wrong.pdf").write_bytes(b"not a pdf")
            outside = root / "outside.pdf"
            outside.write_bytes(valid)
            (files / "link.pdf").symlink_to(outside)

            with patch("mason.data.extractors.pdf_repair.qpdf_executable",
                       side_effect=AssertionError("inventory must not repair")):
                historical = {item.path: item for item in inventory(
                    InventoryRequest(files))}
                enabled = {item.path: item for item in inventory(
                    InventoryRequest(files, pdf_repair=True))}
            self.assertEqual(historical["damaged.pdf"].state, "rejected")
            self.assertEqual(historical["damaged.pdf"].diagnostics[0].code,
                             "DOCUMENT_CORRUPTED")
            entry = enabled["damaged.pdf"]
            self.assertEqual(entry.state, "repair_pending")
            self.assertEqual(entry.format, "pdf")
            self.assertEqual(entry.sha256, sha256_bytes(damaged))
            self.assertEqual(entry.size, len(damaged))
            self.assertEqual(entry.diagnostics[0].code, "DOCUMENT_CORRUPTED")
            self.assertEqual(enabled["good.pdf"].state, "admissible")
            self.assertEqual(enabled["encrypted.pdf"].state, "rejected")
            self.assertEqual(enabled["encrypted.pdf"].diagnostics[0].code,
                             "DOCUMENT_ENCRYPTED")
            self.assertEqual(enabled["wrong.pdf"].state, "rejected")
            self.assertEqual(enabled["link.pdf"].state, "rejected")
            self.assertEqual(enabled["link.pdf"].diagnostics[0].code,
                             "SYMLINK_REJECTED")
            # Page/byte quotas are never eligible for repair.
            too_few = {item.path: item for item in inventory(
                InventoryRequest(files, include=("good.pdf",),
                                 max_pdf_pages=1, pdf_repair=True))}
            self.assertEqual(too_few["good.pdf"].state, "rejected")
            self.assertEqual(too_few["good.pdf"].diagnostics[0].code,
                             "RESOURCE_LIMIT")
            too_small = {item.path: item for item in inventory(
                InventoryRequest(files, include=("damaged.pdf",),
                                 max_file_bytes=len(damaged) - 1,
                                 pdf_repair=True))}
            self.assertEqual(too_small["damaged.pdf"].state, "rejected")
            self.assertEqual(too_small["damaged.pdf"].diagnostics[0].code,
                             "QUOTA_EXCEEDED")
            with self.assertRaises(ValueError):
                InventoryRequest(files, pdf_repair="yes")

    def test_opt_in_pipeline_success_receipt_lineage_views_and_verify(self):
        original = _damaged_pdf(_valid_two_page_pdf())
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            bin_dir = work / "bin"
            _write_fake_qpdf(bin_dir, "repair")
            project_root, config = _repair_config(work)
            docs = project_root / "docs"
            (docs / "damaged.pdf").write_bytes(original)
            temp_parent = work / "temp"
            temp_parent.mkdir()
            with (patch.dict(os.environ, _path_with(bin_dir)),
                  patch("tempfile.tempdir", str(temp_parent))):
                result = run_pipeline(
                    config, run_id="repair-success",
                    sources={"damaged.pdf": make_record(
                        original, "doc-repaired", training_permission())},
                    splits={"damaged.pdf": SplitAssignment(
                        split="train", split_group_id="g1")},
                )
            self.assertEqual(list(temp_parent.iterdir()), [])
            self.assertEqual((docs / "damaged.pdf").read_bytes(), original)
            entries = {item["path"]: item for item in load_report_entries(
                result.run_dir / "reports/documents.jsonl")}
            entry = entries["damaged.pdf"]
            self.assertEqual(entry["status"], "accepted")
            self.assertEqual(entry["inventory_state"], "repair_pending")
            self.assertEqual(entry["split"], "train")
            codes = [diag["code"] for diag in entry["diagnostics"]]
            self.assertIn("DOCUMENT_CORRUPTED", codes)
            self.assertIn("PDF_STRUCTURAL_REPAIR", codes)
            repair_diag = next(diag for diag in entry["diagnostics"]
                               if diag["code"] == "PDF_STRUCTURAL_REPAIR")
            details = repair_diag["details"]
            receipt = details["receipt"]
            self.assertEqual(receipt["schema_version"], RECEIPT_SCHEMA_VERSION)
            self.assertEqual(receipt["policy_version"], POLICY_VERSION)
            self.assertEqual(receipt["status"], "repaired")
            self.assertIsNone(receipt["reason"])
            self.assertEqual(receipt["backend"], "qpdf")
            self.assertEqual(receipt["backend_version"], "11.9.1")
            self.assertEqual(receipt["original"]["sha256"],
                             sha256_bytes(original))
            self.assertNotEqual(receipt["repaired"]["sha256"],
                                receipt["original"]["sha256"])
            self.assertTrue(receipt["temporary_cleaned"])
            self.assertEqual(receipt["preflight"], {
                "state": "passed", "code": None, "pages": 2,
                "original_pages": 2,
            })
            self.assertGreater(receipt["limits"]["timeout_seconds"], 0)
            self.assertGreater(receipt["limits"]["memory_bytes"], 0)
            serialized_repair = json.dumps(repair_diag, ensure_ascii=False)
            self.assertNotIn("Texto reparado", serialized_repair)
            self.assertNotIn("%PDF-", serialized_repair)
            verify_run(result.run_dir, config.project.storage_root)
            manifest = result.document_ir_manifest.documents[0]
            store = SnapshotStore(config.project.storage_root,
                                  project_id="proj1")
            document = store.read(manifest.snapshot)
            self.assertEqual(document.revision.source_sha256,
                             sha256_bytes(original))
            self.assertEqual([block.text for block in document.blocks],
                             ["Texto reparado", "Segunda pagina"])
            provenance = document.blocks[0].provenance[0].attributes
            lineage = provenance["source_repair"]
            self.assertEqual(lineage["original_sha256"],
                             sha256_bytes(original))
            self.assertEqual(lineage["repaired_sha256"],
                             receipt["repaired"]["sha256"])
            self.assertEqual(lineage["receipt_sha256"],
                             details["receipt_sha256"])
            self.assertEqual(lineage["policy_version"], POLICY_VERSION)
            self.assertEqual(document.blocks[1].provenance[0].attributes[
                "source_repair"], lineage)
            verify_document_view(document, render_document_txt(document))
            verify_document_view(document, render_document_markdown(document))
            restored = Document.from_snapshot(document.snapshot())
            self.assertEqual(restored, document)
            validate_document_repair(document)
            training = result.training_corpus_manifest
            self.assertIsNotNone(training)
            verify_run(result.run_dir, config.project.storage_root)

            # With the option inactive, the same file keeps historical rejection.
            project_root_off, config_off = _repair_config(
                work / "off", repair=False)
            (project_root_off / "docs" / "damaged.pdf").write_bytes(original)
            with patch.dict(os.environ, _path_with(bin_dir)):
                off_result = run_pipeline(
                    config_off, run_id="repair-off",
                    sources={"damaged.pdf": make_record(
                        original, "doc-repaired-off", training_permission())},
                )
            off_entries = {item["path"]: item for item in load_report_entries(
                off_result.run_dir / "reports/documents.jsonl")}
            self.assertEqual(off_entries["damaged.pdf"]["status"], "rejected")
            self.assertEqual(off_entries["damaged.pdf"]["reason_code"],
                             "DOCUMENT_CORRUPTED")
            self.assertEqual(off_entries["damaged.pdf"]["inventory_state"],
                             "rejected")
            self.assertNotIn("PDF_STRUCTURAL_REPAIR",
                             [d["code"] for d in
                              off_entries["damaged.pdf"]["diagnostics"]])
            self.assertEqual(off_result.document_ir_manifest.documents, ())
            verify_run(off_result.run_dir, config_off.project.storage_root)

    def test_missing_dependency_and_failure_receipts_are_bounded(self):
        original = _damaged_pdf(_valid_two_page_pdf())
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            project_root, config = _repair_config(work)
            (project_root / "docs" / "damaged.pdf").write_bytes(original)
            with patch("mason.data.extractors.pdf_repair.qpdf_executable",
                       return_value=None):
                missing_result = run_pipeline(
                    config, run_id="repair-missing",
                    sources={"damaged.pdf": make_record(
                        original, "doc-repair-missing", training_permission())},
                )
            missing_entries = {item["path"]: item for item in
                               load_report_entries(
                                   missing_result.run_dir /
                                   "reports/documents.jsonl")}
            entry = missing_entries["damaged.pdf"]
            self.assertEqual(entry["status"], "rejected")
            self.assertEqual(entry["reason_code"], "DOCUMENT_CORRUPTED")
            repair_diag = next(d for d in entry["diagnostics"]
                               if d["code"] == "PDF_STRUCTURAL_REPAIR")
            receipt = repair_diag["details"]["receipt"]
            self.assertEqual(receipt["status"], "abstained")
            self.assertEqual(receipt["reason"], "dependency_missing")
            self.assertIsNone(receipt["backend_version"])
            self.assertFalse(receipt["attempt"]["executed"])
            verify_run(missing_result.run_dir,
                       config.project.storage_root)

            # Direct failure modes never publish repaired bytes.
            limits_value = repair_limits_for(
                max_bytes=1 << 20, max_file_bytes=1 << 20,
                max_pages=100, max_stream_bytes=1 << 20)

            def run_mode(mode: str, *, limits_override=None,
                         payload=None) -> RepairOutcome:
                mode_dir = work / ("bin-" + mode + str(len(list(work.iterdir()))))
                _write_fake_qpdf(mode_dir, mode, payload)
                temp_parent = work / ("temp-" + mode + str(len(list(work.iterdir()))))
                temp_parent.mkdir()
                with (patch.dict(os.environ, _path_with(mode_dir)),
                      patch("tempfile.tempdir", str(temp_parent))):
                    outcome = repair_pdf(
                        original, limits=limits_override or limits_value)
                self.assertEqual(list(temp_parent.iterdir()), [])
                self.assertTrue(outcome.receipt["temporary_cleaned"])
                self.assertIsNone(outcome.content)
                return outcome

            self.assertEqual(run_mode("nonzero").reason, "process_failed")
            self.assertEqual(run_mode("nonzero").receipt["attempt"]["exit_code"], 3)
            invalid = run_mode("invalid")
            self.assertEqual(invalid.reason, "output_preflight_failed")
            self.assertEqual(invalid.receipt["preflight"]["state"], "failed")
            replacement = build_pdf([{"content": _text_content("Una")}])
            changed = run_mode("replace", payload=replacement)
            self.assertEqual(changed.reason, "page_count_changed")
            self.assertEqual(changed.receipt["preflight"]["pages"], 1)
            self.assertEqual(changed.receipt["preflight"]["original_pages"], 2)
            unchanged = run_mode("unchanged")
            self.assertEqual(unchanged.reason, "unchanged_output")
            missing = run_mode("missing")
            self.assertEqual(missing.reason, "output_missing")
            with patch("mason.data.extractors.pdf_repair.REPAIR_TIMEOUT_SECONDS", 0.2):
                timeout_limits = RepairLimits(
                    max_input_bytes=1 << 20, max_output_bytes=1 << 20,
                    max_pages=100, max_stream_bytes=1 << 20)
                timed = run_mode("sleep", limits_override=timeout_limits)
            self.assertEqual(timed.reason, "timeout")
            self.assertIsNone(timed.receipt["attempt"]["exit_code"])
            oversized_limits = RepairLimits(
                max_input_bytes=1 << 20, max_output_bytes=1000,
                max_pages=100, max_stream_bytes=1 << 20)
            oversized = run_mode("oversize", limits_override=oversized_limits)
            self.assertEqual(oversized.reason, "output_too_large")
            # Memory exhaustion in the child is a bounded failure.
            exhausted = run_mode("malloc")
            self.assertIn(exhausted.reason, {"process_failed", "output_missing",
                                             "output_preflight_failed"})

    def test_repair_boundary_rechecks_eligibility_and_blocks_unsafe_records(self):
        valid = _valid_two_page_pdf()
        damaged = _damaged_pdf(valid)
        encrypted = _encrypted_pdf(valid)
        limits_value = repair_limits_for(
            max_bytes=1 << 20, max_file_bytes=1 << 20,
            max_pages=100, max_stream_bytes=1 << 20)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            bin_dir = work / "bin"
            _write_fake_qpdf(bin_dir, "repair")
            with (patch.dict(os.environ, _path_with(bin_dir)),
                  patch("mason.data.extractors.pdf_repair._execute_qpdf",
                        side_effect=AssertionError("must not execute"))):
                not_corrupt = repair_pdf(valid, limits=limits_value)
                encrypted_result = repair_pdf(encrypted, limits=limits_value)
                wrong_initial = repair_pdf(
                    damaged, initial_code="DOCUMENT_ENCRYPTED",
                    limits=limits_value)
                not_pdf = repair_pdf(b"not pdf", limits=limits_value)
            self.assertEqual(not_corrupt.reason, "input_not_corrupted")
            self.assertEqual(encrypted_result.reason, "input_encrypted")
            self.assertEqual(wrong_initial.reason,
                             "not_eligible_initial_diagnostic")
            self.assertEqual(not_pdf.reason, "format_mismatch")

            # Valid repair for lineage tests.
            project_root, config = _repair_config(work)
            (project_root / "docs" / "damaged.pdf").write_bytes(damaged)
            # Missing/rejected/mismatched SourceRecord never invokes repair.
            with patch("mason.data.pipelines.txt.repair_pdf",
                       side_effect=AssertionError("repair called too early")):
                missing = run_pipeline(
                    config, run_id="no-record",
                    sources={})
                bad_record = SourceRecord(
                    project_id="proj1", source_id="s-bad",
                    source_revision="v1", source_type="application",
                    source_sha256=sha256_bytes(damaged),
                    document_id="doc-bad",
                    status=SourceStatus.REJECTED)
                rejected = run_pipeline(
                    config, run_id="rejected-record",
                    sources={"damaged.pdf": bad_record})
                mismatch = run_pipeline(
                    config, run_id="mismatch-record",
                    sources={"damaged.pdf": make_record(
                        valid, "doc-mismatch", training_permission())})
            for result, expected in (
                    (missing, "SOURCE_RECORD_MISSING"),
                    (rejected, "SOURCE_REJECTED"),
                    (mismatch, "SOURCE_HASH_MISMATCH")):
                entries = {item["path"]: item for item in load_report_entries(
                    result.run_dir / "reports/documents.jsonl")}
                entry = entries["damaged.pdf"]
                self.assertEqual(entry["status"], "rejected")
                self.assertEqual(entry["reason_code"], expected)
                codes = [d["code"] for d in entry["diagnostics"]]
                self.assertIn("DOCUMENT_CORRUPTED", codes)
                self.assertNotIn("PDF_STRUCTURAL_REPAIR", codes)
                verify_run(result.run_dir, config.project.storage_root)

            # Repaired copy does not grant training permission.
            with (patch.dict(os.environ, _path_with(bin_dir)),
                  patch("tempfile.tempdir", str(work))):
                denied_root, denied_config = _repair_config(work / "denied")
                (denied_root / "docs" / "damaged.pdf").write_bytes(damaged)
                denied = run_pipeline(
                    denied_config, run_id="repair-denied",
                    sources={"damaged.pdf": make_record(
                        damaged, "doc-repair-denied")},
                )
            denied_entries = {item["path"]: item for item in
                              load_report_entries(
                                  denied.run_dir / "reports/documents.jsonl")}
            self.assertEqual(denied_entries["damaged.pdf"]["status"],
                             "not_assigned")
            self.assertEqual(denied_entries["damaged.pdf"]["reason_code"],
                             "TRAINING_NOT_AUTHORIZED")
            self.assertEqual(denied.training_corpus_manifest.shards, ())
            verify_run(denied.run_dir, denied_config.project.storage_root)

            # Tampered receipts/lineage are rejected by validators.
            # Use a fake qpdf result to obtain a valid receipt/content pair.
            with patch.dict(os.environ, _path_with(bin_dir)):
                good = repair_pdf(
                    damaged,
                    limits=repair_limits_for(
                        max_bytes=1 << 20, max_file_bytes=1 << 20,
                        max_pages=100, max_stream_bytes=1 << 20),
                )
            self.assertEqual(good.status, "repaired")
            derivation = {"kind": "pdf_repair", "receipt": good.receipt,
                          "receipt_sha256": good.receipt_sha256}
            receipt, digest = validate_repair_lineage(
                sha256_bytes(damaged), good.content, derivation)
            self.assertEqual(digest, good.receipt_sha256)
            with self.assertRaises(ContractError):
                validate_repair_lineage(sha256_bytes(valid), good.content,
                                        derivation)
            different = build_pdf([{"content": _text_content("Otro")}])
            with self.assertRaises(ContractError):
                validate_repair_lineage(sha256_bytes(damaged), different,
                                        derivation)
            tampered = thaw_json(good.receipt)
            tampered["repaired"]["sha256"] = "0" * 64
            with self.assertRaises(ContractError):
                validate_repair_diagnostic({
                    "receipt": tampered,
                    "receipt_sha256": good.receipt_sha256,
                })

            # Public dispatch rejects a plain Source for repair_pending.
            from mason.data.ingestion import dispatch, InventoryEntry
            entry = InventoryEntry("damaged.pdf", "repair_pending", "pdf",
                                   sha256_bytes(damaged), len(damaged))
            from mason.data.registry import ExtractorRegistry
            registry = ExtractorRegistry()
            with self.assertRaises(ValueError):
                dispatch(entry, registry, "pdf",
                         Source(make_record(damaged), damaged))

    def test_repair_integrates_with_recovery_and_pipeline_manifest(self):
        # Repaired output is the actual bytes inspected by CORPUS-14/15.
        raw = build_recovery_pdf([{
            "fonts": {"F1": {
                "kind": "type0", "encoding": "/Identity-H",
                "to_unicode": _identity_tu({1: "中"}),
            }},
            "content": b"BT /F1 12 Tf <0001> Tj ET",
        }])
        damaged = _damaged_pdf(raw)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            bin_dir = work / "bin"
            _write_fake_qpdf(bin_dir, "repair")
            root, config = _repair_config(
                work, repair=True,
                extra="      character_diagnostics: true\n"
                      "      character_recovery: true")
            (root / "docs" / "damaged.pdf").write_bytes(damaged)
            from pypdf._page import PageObject
            with (patch.dict(os.environ, _path_with(bin_dir)),
                  patch.object(PageObject, "extract_text",
                               return_value="(cid:1)")):
                result = run_pipeline(
                    config, run_id="repair-recovery",
                    sources={"damaged.pdf": make_record(
                        damaged, "doc-repair-recovery", training_permission())},
                    splits={"damaged.pdf": SplitAssignment(
                        split="train", split_group_id="g2")},
                )
            entries = {item["path"]: item for item in load_report_entries(
                result.run_dir / "reports/documents.jsonl")}
            self.assertEqual(entries["damaged.pdf"]["status"], "accepted")
            verify_run(result.run_dir, config.project.storage_root)
            manifest = result.document_ir_manifest.documents[0]
            store = SnapshotStore(config.project.storage_root,
                                  project_id="proj1")
            document = store.read(manifest.snapshot)
            self.assertEqual(document.blocks[0].text, "中")
            attributes = document.blocks[0].provenance[0].attributes
            self.assertIn("source_repair", attributes)
            self.assertIn("recovery", attributes)
            self.assertEqual(attributes["recovery"]["policy_version"],
                             "pdf-recovery-1")
            codes = [diag.code for diag in document.diagnostics]
            self.assertIn("PDF_STRUCTURAL_REPAIR", codes)
            self.assertIn("PDF_CHARACTER_RECOVERY", codes)
            validate_document_repair(document)

    def test_config_validation_digest_light_import_and_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            base = _config_yaml()
            cfg = work / "config.yaml"
            cfg.write_text(base, encoding="utf-8")
            old = load_config_yaml(cfg, authorized_root=work)
            cfg.write_text(base.replace(
                "      max_pages: 100",
                "      max_pages: 100\n      repair: true",
            ), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=work)
            self.assertNotEqual(old.effective_sha256,
                                config.effective_sha256)
            extraction = config.effective_dict()[
                "data_curation"]["extraction"]
            self.assertTrue(extraction["pdf"]["repair"])
            self.assertNotIn("repair",
                             old.effective_dict()["data_curation"][
                                 "extraction"]["pdf"])
            cfg.write_text(base.replace(
                "      max_pages: 100",
                "      max_pages: 100\n      repair: \"yes\"",
            ), encoding="utf-8")
            with self.assertRaises(ContractError) as ctx:
                load_config_yaml(cfg, authorized_root=work)
            self.assertEqual(ctx.exception.code, "CONFIG_INVALID")
            with self.assertRaises(ContractError):
                PdfExtractionConfig(repair="yes")
            with self.assertRaises(ContractError):
                ExtractionConfig(formats=("txt",),
                                 pdf=PdfExtractionConfig(repair=True))
        self.assertEqual(limits()["policy_version"], POLICY_VERSION)
        self.assertIn("qpdf", limits()["supported_backends"])
        self.assertIn("pikepdf", limits()["deferred_backends"])
        completed = subprocess.run(
            [sys.executable, "-c",
             "import sys\n"
             "import mason.data\n"
             "import mason.data.extractors.pdf_repair as pr\n"
             "assert 'pypdf' not in sys.modules, 'pypdf imported eagerly'\n"
             "assert 'pikepdf' not in sys.modules, 'pikepdf imported eagerly'\n"
             "assert pr.POLICY_VERSION == 'pdf-structural-repair-1'\n"
             "assert 'qpdf' not in sys.modules\n"],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
