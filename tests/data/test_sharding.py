"""Boundaries, replay and corruption of canonical JSONL segments."""
from dataclasses import replace
from unittest.mock import patch

from mason.contracts import ContractError
from mason.data import (TRAINING_CORPUS_MANIFEST_REL, load_config_yaml,
                        verify_run, verify_training_corpus_manifest, write_training_corpus_manifest)
from mason.data.config import ExecutionConfig
from mason.data.pipelines.progress import Segments, execution_status
from tests.data.test_export_equivalence import logical_lines, shard_files
from tests.data.test_resume import RecoveryFixture


class SegmentTests(RecoveryFixture):
    def test_config_compatibility_and_limits(self):
        legacy = self.config.effective_dict()["data_curation"]["execution"]
        self.assertNotIn("segment_bytes", legacy)
        for value in (False, 0, -1, 2.5, 2**63):
            with self.assertRaises(ContractError):
                ExecutionConfig(segment_bytes=value)
        path = self.root / "config.yaml"
        path.write_text(path.read_text().replace("segment_records: 2",
                                                "segment_records: 2, segment_bytes: 1234"))
        current = load_config_yaml(path, authorized_root=self.root)
        self.assertEqual(current.execution.segment_bytes, 1234)
        self.assertNotEqual(current.effective_sha256, self.config.effective_sha256)

    def test_oversized_lines_excluded_without_empty_files(self):
        self.config = replace(self.config, execution=ExecutionConfig(segment_bytes=1))
        result = self.invoke("zero")
        self.assertEqual(result.report.reasons["RECORD_TOO_LARGE"], 3)
        self.assertEqual(result.training_corpus_manifest.shards, ())
        self.assertFalse(list(result.run_dir.rglob("*.jsonl.gz")))
        verify_run(result.run_dir, self.storage)

    def test_large_middle_record_does_not_discard_its_neighbors(self):
        from tests.data.test_pipeline_txt import make_source
        raw = b"large" * 600
        (self.docs / "b.txt").write_bytes(raw)
        self.sources["b.txt"] = make_source(raw, document_id="b")
        self.config = replace(self.config, execution=ExecutionConfig(segment_bytes=2048))
        result = self.invoke("mixed")
        self.assertEqual(result.report.reasons["RECORD_TOO_LARGE"], 1)
        self.assertEqual([s.record_count for s in result.training_corpus_manifest.shards], [2])
        lines = logical_lines(result)
        self.assertIn(b"fixture a", lines[0])
        self.assertIn(b"fixture c", lines[1])
        verify_run(result.run_dir, self.storage)

    def test_resume_after_byte_rotation_and_reject_changed_limit(self):
        probe = self.invoke("probe")
        lines = logical_lines(probe)
        limit = len(lines[0]) + len(lines[1]) - 1
        self.config = replace(self.config, execution=ExecutionConfig(segment_bytes=limit))
        close = Segments._close

        def stop_after_close(writer):
            close(writer)
            raise OSError("interrupted")

        with patch.object(Segments, "_close", stop_after_close), self.assertRaises(OSError):
            self.invoke("retry")
        self.assertFalse((self.config.output_root / "retry").exists())
        saved = self.config
        self.config = replace(saved, execution=ExecutionConfig(segment_bytes=limit + 1))
        with self.assertRaises(ContractError):
            self.invoke("retry", resume=True)
        self.config = saved
        resumed = self.invoke("retry", resume=True)
        self.assertEqual(execution_status(saved, "retry")["reused_segments"], 1)
        self.assertEqual(logical_lines(resumed), lines)
        self.assertEqual(len(shard_files(resumed)), 3)
        self.assertEqual(resumed.training_corpus_manifest.partition,
                         probe.training_corpus_manifest.partition)
        verify_run(resumed.run_dir, self.storage)

    def test_missing_changed_reordered_or_duplicate_segment(self):
        result = self.invoke("check")
        manifest = result.training_corpus_manifest
        path = result.run_dir / TRAINING_CORPUS_MANIFEST_REL
        first, last = shard_files(result)
        original = last.read_bytes()
        last.unlink()
        with self.assertRaises(ContractError):
            verify_training_corpus_manifest(path, self.storage)
        last.write_bytes(original + b"!")
        with self.assertRaises(ContractError):
            verify_run(result.run_dir, self.storage)
        last.write_bytes(original)
        a, b = manifest.shards
        for shards in ((b, a), (a, a)):
            with self.assertRaises(ContractError):
                replace(manifest, shards=shards)
        # Relabel a duplicate shard, keeping its bytes and recomputing all counts.
        last.write_bytes(first.read_bytes())
        forged = replace(manifest, shards=(a, replace(a, path=b.path)),
                         splits={**manifest.splits, "unassigned": 4})
        write_training_corpus_manifest(path, forged)
        with self.assertRaisesRegex(ContractError, "duplicate record"):
            verify_training_corpus_manifest(path, self.storage)
