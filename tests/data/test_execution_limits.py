from dataclasses import replace
from unittest.mock import patch

from mason.contracts import ContractError
from mason.data.config import ExecutionConfig
from mason.data.splits import SplitPolicy
from mason.data.reports.run_report import query_outcomes
from tests.data.test_resume import RecoveryFixture


class ExecutionTests(RecoveryFixture):
    def test_parallel_and_serial_equivalent_with_bad_document(self):
        (self.docs / "bad.txt").write_bytes(b"\xff\x00")
        self.config = replace(self.config, split_policy=SplitPolicy(
            seed="fixed", percentages=(75, 5, 20)))
        serial = self.invoke("serial")
        self.config = replace(self.config, execution=replace(self.config.execution, workers=2))
        parallel = self.invoke("parallel")
        self.assertEqual(parallel.report.counts["accepted"], 3)
        self.assertEqual(parallel.training_corpus_manifest.shards,
                         serial.training_corpus_manifest.shards)
        self.assertEqual(parallel.training_corpus_manifest.partition,
                         serial.training_corpus_manifest.partition)
        failures = list(query_outcomes(parallel.run_dir, self.storage, path="bad.txt"))
        self.assertEqual(failures[0]["status"], "rejected")
        self.assertNotIn("diagnostics", failures[0])

    def test_limits_timeout_and_storage_failure(self):
        for kwargs in ({"workers": True}, {"workers": 9}, {"segment_records": 0},
                       {"timeout_seconds": -1}, {"handles": 0}):
            with self.assertRaises(ContractError):
                ExecutionConfig(**kwargs)
        with patch("mason.data.sources.SnapshotStore.write",
                   side_effect=ContractError("WRITE_ERROR", "injected")):
            with self.assertRaises(ContractError):
                self.invoke("fail")
        self.assertFalse((self.config.output_root / "fail").exists())
        self.config = replace(self.config, execution=ExecutionConfig(workers=1))
        with patch("mason.data.pipelines.execution.monotonic", side_effect=[0, 999]):
            with self.assertRaises(ContractError) as err:
                self.invoke("slow")
        self.assertEqual(err.exception.code, "WORKER_TIMEOUT")
        self.assertFalse((self.config.output_root / "slow").exists())
