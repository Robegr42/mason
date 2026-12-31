from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from mason.contracts import ContractError
from mason.data import load_config_yaml, run_pipeline, verify_run
from mason.data.pipelines.progress import execution_status
from tests.data.curation_case import CurationCase
from tests.data.test_pipeline_txt import config_text, make_source


def fixture(root):
    cfg = load_config_yaml(root / "config.yaml", authorized_root=root)
    return cfg, {p.name: make_source(p.read_bytes(), document_id=p.stem)
                 for p in (root / "docs").glob("*.txt")}


def crash(root, point):
    from mason.data.pipelines import progress, txt
    config, sources = fixture(root)
    target, name = {"snapshot": (progress.Journal, "entry"),
                    "record": (progress.Segments, "write_record"),
                    "closed": (progress.Segments, "_close"),
                    "report": (txt, "write_run_report")}[point]
    original = getattr(target, name)

    def stop(*args, **kwargs):
        if point != "report":
            original(*args, **kwargs)
        os._exit(73)

    setattr(target, name, stop)
    run_pipeline(config, run_id=point, sources=sources)


class RecoveryFixture(CurationCase):
    def setUp(self):
        super().setUp()
        (self.root / "config.yaml").write_text(config_text().replace(
            "  views:", "  execution: {segment_records: 2}\n  split_policy: {}\n  views:"))
        for name in ("a", "b", "c"):
            (self.docs / (name + ".txt")).write_text(f"fixture {name}")
        self.config, self.sources = fixture(self.root)

    def invoke(self, run, **kwargs):
        return run_pipeline(self.config, run_id=run, sources=self.sources, **kwargs)


class ResumeTests(RecoveryFixture):
    def test_hard_exit_at_four_boundaries(self):
        clean = self.invoke("clean")
        expected = clean.training_corpus_manifest
        self.assertEqual(len(expected.shards), 2)
        for point in ("snapshot", "record", "closed", "report"):
            with self.subTest(point=point):
                child = subprocess.run([sys.executable, "-m", "tests.data.test_resume",
                                        str(self.root), point], timeout=60)
                self.assertEqual(child.returncode, 73)
                self.assertFalse((self.config.output_root / point).exists())
                result = self.invoke(point, resume=True)
                verify_run(result.run_dir, self.storage)
                self.assertEqual(expected.shards, result.training_corpus_manifest.shards)
                self.assertEqual(expected.partition, result.training_corpus_manifest.partition)
                stats = execution_status(self.config, point)
                self.assertEqual(stats["stage"], "complete")
                self.assertEqual(stats["reused_segments"],
                                 {"closed": 1, "report": 2}.get(point, 0))
                self.assertFalse(list(self.config.output_root.rglob("*.tmp")))
                with self.assertRaises(ContractError):
                    self.invoke(point, resume=True)

    def test_cancel_resume_and_exclusive_writer(self):
        def attempt():
            with self.assertRaises(ContractError) as err:
                self.invoke("x", resume=True)
            self.assertEqual(err.exception.code, "RUN_BUSY")
            return True

        with self.assertRaises(ContractError) as err:
            self.invoke("x", cancel=attempt)
        self.assertEqual(err.exception.code, "RUN_CANCELLED")
        with self.assertRaises(ContractError):
            self.invoke("x")
        with self.assertRaises(ContractError):
            run_pipeline(replace(self.config, identity_index=True), run_id="x",
                         sources=self.sources, resume=True)
        revoked = dict(self.sources)
        revoked["a.txt"] = replace(revoked["a.txt"], permissions=())
        with self.assertRaises(ContractError):
            run_pipeline(self.config, run_id="x", sources=revoked, resume=True)
        (self.docs / "a.txt").write_bytes(b"changed")
        with self.assertRaises(ContractError):
            self.invoke("x", resume=True)
        (self.docs / "a.txt").write_text("fixture a")
        self.assertEqual(self.invoke("x", resume=True).report.counts["accepted"], 3)

    def test_altered_snapshot_is_not_recreated_on_resume(self):
        with patch("mason.data.pipelines.txt.write_run_report", side_effect=OSError):
            with self.assertRaises(OSError):
                self.invoke("altered")
        snapshot = next(self.storage.rglob("revisions/*.json"))
        snapshot.write_bytes(b"{}")
        with self.assertRaises(ContractError):
            self.invoke("altered", resume=True)
        self.assertEqual(snapshot.read_bytes(), b"{}")
        self.assertFalse((self.config.output_root / "altered").exists())

    def test_corrupt_committed_segment_and_foreign_directories(self):
        root = self.config.output_root
        foreign = root / ".mason-other"
        foreign.mkdir(parents=True)
        marker = foreign / "keep"
        marker.write_text("safe")
        (root / ".mason-link").symlink_to(foreign)
        for name in ("link", "other"):
            with self.assertRaises(ContractError):
                self.invoke(name, resume=True)
        self.assertEqual(marker.read_text(), "safe")
        with patch("mason.data.pipelines.txt.write_run_report", side_effect=OSError):
            with self.assertRaises(OSError):
                self.invoke("x")
        shard = next((root / ".mason-x").rglob("*.gz"))
        shard.write_bytes(b"incomplete")
        with self.assertRaises(ContractError):
            self.invoke("x", resume=True)
        self.assertFalse((root / "x").exists())


if __name__ == "__main__":
    crash(Path(sys.argv[1]), sys.argv[2])
