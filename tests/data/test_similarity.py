from dataclasses import replace
import json
from unittest import TestCase
from unittest.mock import patch

from mason.contracts import ContractError, sha256_bytes
from mason.data import SplitAssignment, load_config_yaml, run_pipeline, verify_run
from mason.data.decontamination import register_catalog
from mason.data.similarity import (SimilarityPolicy, analyze, features,
                                   verify_pair)
from tests.data.curation_case import CurationCase
from tests.data.similarity_benchmark import Sample, benchmark
from tests.data.similarity_cases import BASE, CASES
from tests.data.test_pipeline_txt import config_text, make_source


class RetrievalTests(TestCase):
    def test_frozen_pairs_and_material_differences(self):
        policy = SimilarityPolicy()
        for case in CASES:
            with self.subTest(case=case.name):
                sample = Sample({"a": case.left, "b": case.right})
                result, _, _ = analyze(sample.refs, sample, policy)
                pairs = result["pairs"]
                if case.leakage:
                    self.assertEqual(len(pairs), 1)
                    self.assertIn(pairs[0]["relation"], ("near", "containment"))
                if case.duplicate is not None:
                    self.assertEqual(any(p["relation"] == "near" for p in pairs), case.duplicate)
                if case.preserve:
                    self.assertFalse(any(p["link"] for p in pairs))
                if case.name == "quote":
                    self.assertEqual(pairs[0]["relation"], "fragment")
                    self.assertEqual(pairs[0]["fragments"][0]["left"]["protection"], "quote")
                if case.name == "short":
                    self.assertEqual(result["summary"]["abstentions"], 2)
                if case.name in ("amount", "negation"):
                    self.assertIn("numbers" if case.name == "amount" else "negation",
                                  pairs[0]["material_signals"])
                    self.assertEqual(pairs[0]["editorial"], "review")
        signals = verify_pair(features(BASE, policy), features(BASE.replace("puede", "debe"), policy),
                              policy)["material_signals"]
        self.assertIn("clauses", signals)

    def test_reference_and_order(self):
        metrics = benchmark()
        self.assertEqual(metrics["recovered"], metrics["exhaustive"])
        self.assertLess(metrics["summary"]["examined"], metrics["summary"]["possible_pairs"])
        sample = Sample({str(i): f"{i} {BASE}" for i in range(4)})
        for policy in (SimilarityPolicy(max_bucket=1), SimilarityPolicy(max_pairs_per_document=1)):
            report = analyze(sample.refs, sample, policy)[0]
            self.assertGreater(report["summary"]["truncated_documents"], 0)
            self.assertEqual(report, analyze(dict(reversed(sample.refs.items())), sample, policy)[0])
            if policy.max_bucket == 1:
                self.assertGreater(report["summary"]["saturated_buckets"], 0)
                self.assertFalse(report["pairs"])

    def test_collision_never_suffices_and_parameters_are_bounded(self):
        sample = Sample({"a": BASE, "b": " ".join(f"other{i}" for i in range(60))})
        policy = SimilarityPolicy(mode="group")
        with patch("mason.data.similarity.signature", return_value=(42,) * policy.permutations):
            pair = analyze(sample.refs, sample, policy)[0]["pairs"][0]
        self.assertEqual(pair["intersection"], 0)
        self.assertFalse(pair["link"])
        self.assertEqual(pair["relation"], "below_threshold")
        for value in ({"bands": 7}, {"seed": True}, {"width": 1}, {"mode": "delete"},
                      {"compare_catalog": True}, {"max_bucket": 0}, {"unknown": 2}):
            with self.assertRaises(ContractError):
                SimilarityPolicy.parse(value)
        self.assertEqual(features(BASE, SimilarityPolicy(max_shingles=8)).abstention, "shingle_limit")


class SimilarityPipelineTests(CurationCase):
    def setUp(self):
        super().setUp()
        self.sources = {}
        for doc, text in (("a", BASE), ("b", BASE.replace("150", "180"))):
            raw = text.encode()
            (self.docs / f"{doc}.txt").write_bytes(raw)
            self.sources[f"{doc}.txt"] = make_source(raw, document_id=doc)

    def pipeline(self, run, options="", splits=None, sources=None, yaml=None):
        path = self.root / "config.yaml"
        path.write_text((yaml or config_text()).replace("  views:", options + "  views:"))
        config = load_config_yaml(path, authorized_root=self.root)
        return run_pipeline(config, run_id=run, sources=sources or self.sources, splits=splits)

    def test_advisory_unchanged_and_persistent_signature_cache(self):
        options = "  identity_index: true\n"
        legacy = self.pipeline("legacy", options)
        self.assertIsNone(legacy.report.similarity)
        first = self.pipeline("first", options + "  similarity: {}\n")
        repeat = self.pipeline("repeat", options + "  similarity: {}\n")
        changed = self.pipeline("changed", options + "  similarity: {seed: 9}\n")
        self.assertEqual([run.similarity_hits for run in (first, repeat, changed)], [0, 2, 0])
        self.assertEqual(first.report.similarity, repeat.report.similarity)
        self.assertEqual(first.training_corpus_manifest.shards, legacy.training_corpus_manifest.shards)
        self.assertEqual(first.report.counts["accepted"], 2)
        self.assertEqual(first.report.splits["unassigned"], 2)
        self.assertEqual(first.report.similarity["summary"]["relations"], {"near": 1})
        self.assertNotIn(BASE, (first.run_dir / "reports/similarity.json").read_text())

    def test_group_before_selection_parallel_and_conflicting_assignments(self):
        opts = "  similarity: {mode: group}\n  split_policy: {seed: fixed, percentages: {train: 80, validation: 10, test: 10}}\n"
        result = self.pipeline("serial", opts)
        parallel = self.pipeline("parallel", opts + "  execution: {workers: 2}\n")
        self.assertEqual(result.report.similarity, parallel.report.similarity)
        evidence = result.training_corpus_manifest.partition["evidence"]
        self.assertEqual(evidence, parallel.training_corpus_manifest.partition["evidence"])
        self.assertEqual(len({d["group"] for d in evidence["decisions"].values()}), 1)
        self.assertEqual(result.report.counts["accepted"], 2)
        conflict = {"a.txt": SplitAssignment("test"), "b.txt": SplitAssignment("train")}
        with self.assertRaises(ContractError) as ctx:
            self.pipeline("conflict", opts, conflict)
        self.assertEqual(ctx.exception.code, "SPLIT_CONFLICT")
        self.assertFalse((self.storage / "runs/conflict").exists())
        self.assertEqual(self.pipeline("advisory", "  similarity: {}\n", conflict).report.splits["train"], 1)

    def test_replay_rejects_rehashed_pair(self):
        result = self.pipeline("audit", "  similarity: {}\n")
        path = result.run_dir / "reports/similarity.json"
        data = json.loads(path.read_bytes())
        data["pairs"][0]["intersection"] = 0
        path.write_text(json.dumps(data))
        report = result.run_dir / "reports/run.json"
        body = json.loads(report.read_bytes())
        body["similarity"]["file_sha256"] = sha256_bytes(path.read_bytes())
        report.write_text(json.dumps(body))
        with self.assertRaises(ContractError):
            verify_run(result.run_dir, self.storage)

    def test_approximate_protected_exclusion_and_negative(self):
        from tests.data.test_views import permissions
        policy = SimilarityPolicy(mode="group", compare_catalog=True)
        # Case changes prevent a match with every case-sensitive exact window.
        digest = register_catalog(self.storage, "proj1", "eval-v1", [BASE.upper()],
                                  authorized=True, similarity=policy)
        options = f"  split_policy: {{catalog_sha256: {digest}}}\n"
        base = self.pipeline("exact", options)
        self.assertEqual(base.report.counts["accepted"], 2)
        raw = b"A group of astronomers used the telescope for studying galaxies far beyond our solar system."
        (self.docs / "c.txt").write_bytes(raw)
        self.sources["c.txt"] = make_source(raw, document_id="c")
        for key, src in self.sources.items():
            self.sources[key] = replace(src, permissions=permissions("training", "knowledge"))
        opts = options + "  similarity: {mode: group, compare_catalog: true}\n"
        yaml = config_text().replace("  views:", "  views:\n    knowledge: {enabled: true}")
        result = self.pipeline("protected", opts, yaml=yaml)
        self.assertEqual(result.report.reasons["PROTECTED_CONTENT"], 2)
        self.assertEqual(result.report.counts["accepted"], 1)
        self.assertEqual(result.report.purpose_views["manifests"]["knowledge"]["counts"]["included"], 1)
        self.assertEqual(result.report.similarity["summary"]["catalog_matches"], 2)
        with self.assertRaises(ContractError):
            self.pipeline("different", opts.replace("mode: group", "mode: group, seed: 5"))

    def test_no_permission_transfer_and_no_quarantined_signature(self):
        self.sources["b.txt"] = replace(self.sources["b.txt"], permissions=())
        sensitive = (BASE + " persona@example.com").encode()
        (self.docs / "c.txt").write_bytes(sensitive)
        self.sources["c.txt"] = make_source(sensitive, document_id="c")
        result = self.pipeline("private", "  similarity: {}\n  privacy: {}\n")
        data = json.loads((result.run_dir / "reports/similarity.json").read_bytes())
        self.assertEqual(result.report.counts["accepted"], 1)
        self.assertEqual(result.report.counts["rejected"], 1)
        self.assertEqual(result.report.reasons["TRAINING_NOT_AUTHORIZED"], 1)
        self.assertEqual({item["document"] for item in data["documents"].values()}, {"a", "b"})
        self.assertNotIn("persona@example.com", str(data))
        self.assertEqual(data["pairs"][0]["relation"], "near")

    def test_protected_low_signal_and_incompatible_catalog(self):
        exact = register_catalog(self.storage, "proj1", "exact", [BASE], authorized=True)
        mode = "  similarity: {mode: group, compare_catalog: true}\n"
        with self.assertRaises(ContractError):
            self.pipeline("wrong", mode + f"  split_policy: {{catalog_sha256: {exact}}}\n")
        policy = SimilarityPolicy(mode="group", compare_catalog=True)
        digest = register_catalog(self.storage, "proj1", "frozen", [BASE],
                                  authorized=True, similarity=policy)
        raw = b"muy breve"
        (self.docs / "c.txt").write_bytes(raw)
        self.sources["c.txt"] = make_source(raw, document_id="c")
        result = self.pipeline("short", mode + f"  split_policy: {{catalog_sha256: {digest}}}\n")
        self.assertEqual(result.report.reasons["SPLIT_COVERAGE_INCOMPLETE"], 1)
        self.assertEqual(result.report.counts["accepted"], 0)
