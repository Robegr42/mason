"""Physical segmentation must not affect selection, ordering or partitions."""
from dataclasses import replace
import gzip
from unittest.mock import patch

from mason.contracts import ContractError

from mason.data import (SnapshotStore, SplitAssignment, TRAINING_CORPUS_MANIFEST_REL,
                        iter_jsonl_records, load_config_yaml, run_pipeline, verify_run)
from mason.data.config import ExecutionConfig
from tests.data.curation_case import CurationCase
from tests.data.test_pipeline_txt import config_text, make_source


def shard_files(result):
    root = (result.run_dir / TRAINING_CORPUS_MANIFEST_REL).parent
    return [root / s.path for s in result.training_corpus_manifest.shards]


def logical_lines(result):
    return [line for path in shard_files(result)
            for line in (gzip.decompress(path.read_bytes()) if path.suffix == ".gz"
                         else path.read_bytes()).splitlines(keepends=True)]


class ExportEquivalenceTests(CurationCase):
    def test_verifier_reuses_only_within_the_current_call(self):
        from mason.data.exporters import jsonl
        result, _ = self.execute({"a.txt": b"first", "b.txt": b"second"},
                                 "  identity_index: true\n  execution: {segment_records: 1}\n")
        original = SnapshotStore.read
        with (patch.object(SnapshotStore, "read", autospec=True, side_effect=original) as reads,
              patch.object(jsonl, "validate_text_record", wraps=jsonl.validate_text_record) as validations):
            verify_run(result.run_dir, self.storage)
            self.assertEqual(reads.call_count, 4)
            self.assertEqual(validations.call_count, 2)
        snapshot = result.document_ir_manifest.documents[-1].snapshot
        (self.storage / snapshot.path).write_bytes(b"{}")
        with self.assertRaises(ContractError):
            verify_run(result.run_dir, self.storage)

    def test_byte_exact_equivalence_across_compression_and_segmentation(self):
        sources = {}
        for key, value in (("a", "Árbol 🌱"), ("b", "Beta"), ("c", "Gamma"),
                           ("d", "Restricted"), ("e", "Beta\n")):
            data = value.encode()
            (self.docs / f"{key}.txt").write_bytes(data)
            sources[f"{key}.txt"] = make_source(
                data, document_id=key, permissions=() if key == "d" else None)
        assignments = {"a.txt": SplitAssignment("test", "work"),
                       "b.txt": SplitAssignment(None, "work")}
        cfg = self.root / "config.yaml"
        cfg.write_text(config_text())
        config = load_config_yaml(cfg, authorized_root=self.root)

        def execute(name, settings):
            result = run_pipeline(settings, run_id=name, sources=sources, splits=assignments)
            verify_run(result.run_dir, self.storage)
            return result

        base = execute("base", config)
        self.assertEqual(len(shard_files(base)), 1)
        lines = logical_lines(base)
        self.assertEqual(len(lines), 3)
        records = list(iter_jsonl_records(shard_files(base)[0]))
        self.assertEqual([r["id"] for r in records], ["a", "b", "c"])
        self.assertEqual([r["split"] for r in records], ["test", None, None])
        limit = sum(map(len, lines[:2]))
        for compression in ("gzip", "none"):
            settings = replace(config, execution=ExecutionConfig(segment_bytes=limit),
                               views=replace(config.views, training_output=replace(
                                   config.views.training_output, compression=compression)))
            result = execute(compression, settings)
            self.assertEqual(logical_lines(result), lines)
            self.assertEqual([s.record_count for s in result.training_corpus_manifest.shards], [2, 1])
            self.assertEqual(result.report.reasons, base.report.reasons)
            self.assertEqual(result.report.splits, base.report.splits)
