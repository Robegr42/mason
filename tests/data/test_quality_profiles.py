"""CORPUS-20 opt-in policy, bounded units and local language evidence."""
import json
from pathlib import Path
import tempfile
import unittest

from mason.contracts import ContractError, sha256_bytes
from mason.data import (SnapshotStore, SplitAssignment, load_config_yaml,
                        load_report_entries, run_pipeline, verify_run)
from mason.data.quality import (Detection, FakeDetector, LanguagePolicy,
                                QualityPolicy, TechnicalThreshold,
                                evaluate_quality)
from tests.data.test_quality import _config_text, _make_document, _source


MODEL = {"schema_version": "1", "languages": {
    "en": ["the", "and", "this", "with"],
    "es": ["los", "las", "este", "para"],
}}


class QualityProfilesTests(unittest.TestCase):
    def test_default_legacy_output_and_explicit_profile(self):
        document = _make_document([("Texto breve", "paragraph")])
        legacy = evaluate_quality(document)
        self.assertNotIn("units", legacy.extraction_quality)
        report = evaluate_quality(document, policy=QualityPolicy("literary"))
        self.assertEqual(report.profile, "literary")
        self.assertEqual(report.decision, "accept")
        self.assertEqual(report.extraction_quality["language"]["status"], "und")
        self.assertEqual(report.content_quality["metrics"]["overall_quality"], None)
        self.assertEqual(report.extraction_quality["units"]["blocks"][0]
                         ["prose_applicable"], True)

    def test_protected_blocks_and_mixed_fake_language(self):
        document = _make_document([
            ("the and this", "paragraph", 1),
            ("los las este", "paragraph", 2),
            ("x =  2\n", "code", 2),
            ("$$x+y$$", "equation", 2),
            ("haiku\nline", "verse", 3),
            ("表 | 格", "table_cell", 3),
        ])
        leaves = document.leaves()
        fake = FakeDetector({leaves[0].block_id: Detection(("en",), 3, 3),
                             leaves[1].block_id: Detection(("es",), 3, 3)})
        report = evaluate_quality(document,
                                  policy=QualityPolicy("multilingual"),
                                  source_language="fr", detector=fake)
        language = report.extraction_quality["language"]
        self.assertEqual(language["status"], "mixed")
        self.assertEqual(language["labels"], ("en", "es"))
        self.assertEqual(language["coverage"]["eligible_blocks"], 2)
        self.assertTrue(language["declared_disagrees"])
        self.assertEqual(report.decision, "review")
        self.assertEqual(report.extraction_quality["units"]["pages"][0]["page"], 1)
        self.assertFalse(report.extraction_quality["units"]["blocks"][2]
                         ["prose_applicable"])

    def test_explicit_threshold_with_denominator_and_no_global_score(self):
        document = _make_document([("abc\u200fdef", "paragraph")])
        policy = QualityPolicy("technical", (
            TechnicalThreshold("bidi_mark_ratio", "reject", 0.1),))
        report = evaluate_quality(document, policy=policy)
        self.assertEqual(report.decision, "reject")
        self.assertIn("TECHNICAL_THRESHOLD_REJECT", report.blockers)
        receipt = report.extraction_quality["policy"]["thresholds"][0]
        self.assertEqual((receipt["numerator"], receipt["denominator"]), (1, 7))
        self.assertTrue(receipt["triggered"])
        self.assertIsNone(report.content_quality["metrics"]["overall_quality"])

    def test_threshold_separates_bidi_from_non_latin_script(self):
        policy = QualityPolicy("technical", (
            TechnicalThreshold("bidi_mark_ratio", "reject", 0.1),))
        for text in ("مرحبا بالعالم", "東京の月", "Добрый день"):
            with self.subTest(text=text):
                doc = _make_document([(text, "paragraph")])
                report = evaluate_quality(doc, policy=policy)
                receipt = report.extraction_quality["policy"]["thresholds"][0]
                self.assertEqual((receipt["numerator"], receipt["denominator"]), (0, len(text)))
                self.assertFalse(receipt["triggered"])
                self.assertEqual(report.decision, "accept")
                self.assertIsNone(report.content_quality["metrics"]["overall_quality"])

    def test_local_lexicon_missing_hash_and_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "language.json"
            raw = json.dumps(MODEL, sort_keys=True).encode("utf-8")
            document = _make_document([("the and this with", "paragraph")])
            language = LanguagePolicy("local_lexicon", path,
                                      sha256_bytes(raw), "fixture-1", "local-test")
            policy = QualityPolicy("general", language=language)
            missing = evaluate_quality(document, policy=policy)
            self.assertEqual(missing.extraction_quality["language"]["status"], "und")
            self.assertEqual(missing.decision, "review")
            path.write_bytes(b"wrong")
            mismatch = evaluate_quality(document, policy=policy)
            self.assertEqual(mismatch.extraction_quality["language"]["reason"],
                             "model_hash_mismatch")
            path.write_bytes(raw)
            detected = evaluate_quality(document, policy=policy)
            self.assertEqual(detected.extraction_quality["language"]["labels"], ("en",))
            self.assertEqual(detected.decision, "accept")
            self.assertNotIn(str(path), str(detected.to_dict()))

    def test_pipeline_config_roundtrip_and_invalid_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            raw = b"the and this with the and this with"
            (root / "docs/doc.txt").write_bytes(raw)
            model = json.dumps(MODEL, sort_keys=True).encode("utf-8")
            (root / "language.json").write_bytes(model)
            base = _config_text(training_enabled=False)
            base_path = root / "base.yaml"
            base_path.write_text(base, encoding="utf-8")
            legacy = load_config_yaml(base_path, authorized_root=root)
            quality_yaml = (
                "  quality:\n    profile: general\n    language:\n"
                "      backend: local_lexicon\n"
                "      model_path: language.json\n"
                f"      model_sha256: {sha256_bytes(model)}\n"
                "      model_version: fixture-1\n"
                "      license_id: local-test\n")
            path = root / "quality.yaml"
            path.write_text(base.replace("  views:\n", quality_yaml + "  views:\n"),
                            encoding="utf-8")
            config = load_config_yaml(path, authorized_root=root)
            self.assertNotEqual(legacy.effective_sha256, config.effective_sha256)
            self.assertNotIn("quality", legacy.effective_dict()["data_curation"])
            result = run_pipeline(config, run_id="quality-profile-run",
                                  sources={"doc.txt": _source(raw, "profile-doc")})
            self.assertEqual(result.report.counts["not_assigned"], 1)
            snapshot = result.document_ir_manifest.documents[0].snapshot
            stored = SnapshotStore(config.project.storage_root,
                                   project_id="proj1").read(snapshot)
            self.assertEqual(stored.blocks[0].text, raw.decode())
            verify_run(result.run_dir, config.project.storage_root)
            invalid = path.read_text().replace("profile: general", "profile: unknown")
            path.write_text(invalid, encoding="utf-8")
            with self.assertRaises(ContractError):
                load_config_yaml(path, authorized_root=root)

    def test_technical_threshold_blocks_training_with_auditable_ratio(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            raw = "Texto\u200f seguro\n".encode("utf-8")
            (root / "docs/doc.txt").write_bytes(raw)
            config_path = root / "config.yaml"
            config_path.write_text(_config_text().replace(
                "  views:\n",
                "  quality:\n    profile: technical\n    thresholds:\n"
                "      - metric: bidi_mark_ratio\n        action: reject\n"
                "        at_least: 0.01\n  views:\n"), encoding="utf-8")
            config = load_config_yaml(config_path, authorized_root=root)
            result = run_pipeline(config, run_id="quality-threshold-run",
                                  sources={"doc.txt": _source(raw, "threshold-doc")},
                                  splits={"doc.txt": SplitAssignment(
                                      split="train", split_group_id="g1")})
            self.assertEqual(result.report.counts["rejected"], 1)
            self.assertEqual(result.report.counts["accepted"], 0)
            entry = load_report_entries(result.run_dir / "reports/documents.jsonl")[0]
            quality = next(item["details"]["quality"] for item in entry["diagnostics"]
                           if item["code"] == "QUALITY_REJECTED")
            receipt = quality["extraction_quality"]["policy"]["thresholds"][0]
            self.assertEqual(receipt["numerator"], 1)
            self.assertGreater(receipt["denominator"], 1)
            self.assertEqual(receipt["unit"], "characters")
            verify_run(result.run_dir, config.project.storage_root)

    def test_invalid_threshold_and_external_model_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            path = root / "config.yaml"
            path.write_text(_config_text().replace(
                "  views:\n",
                "  quality:\n    profile: literary\n    thresholds:\n"
                "      - metric: bidi_mark_ratio\n        action: reject\n"
                "        at_least: 0\n  views:\n"), encoding="utf-8")
            with self.assertRaises(ContractError):
                load_config_yaml(path, authorized_root=root)
            path.write_text(_config_text().replace(
                "  views:\n",
                "  quality:\n    language:\n      backend: local_lexicon\n"
                "      model_path: ../outside.json\n"
                f"      model_sha256: {'a' * 64}\n"
                "      model_version: v1\n      license_id: local-test\n"
                "  views:\n"), encoding="utf-8")
            with self.assertRaises(ContractError):
                load_config_yaml(path, authorized_root=root)
