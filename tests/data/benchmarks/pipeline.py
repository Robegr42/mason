"""Synthetic Linux pipeline counters, measured independently of extraction scores."""
from dataclasses import asdict, replace
import os
from pathlib import Path
import resource
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from unittest.mock import patch

from mason.contracts import ContractError
from mason.data import (SplitAssignment, load_config_yaml, load_report_entries,
                        run_pipeline, verify_run)
from mason.data.config import ExecutionConfig
from mason.data.decontamination import register_catalog
from mason.data.pipelines.progress import execution_status
from mason.data.privacy import PrivacyPolicy
from mason.data.splits import SplitPolicy
from tests.data.test_pipeline_txt import config_text, make_source
from tests.data.test_pdf_repair import (_damaged_pdf, _path_with, _repair_config,
                                        _valid_two_page_pdf, _write_fake_qpdf, make_record)
from .references import digest


def selection():
    held = "uno dos tres cuatro cinco seis siete ocho nueve diez once doce"
    files = {"held.txt": held, "window.txt": "Inicio " + held + " final",
             "email.txt": "contact@example.invalid", "control.txt": "Escribir @ sin dirección",
             "book.txt": "Primera parte", "chapter.txt": "Segunda parte"}
    n = len(files)
    size = sum(len(v.encode()) for v in files.values())
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        docs = root / "docs"
        docs.mkdir()
        cfg = root / "config.yaml"
        cfg.write_text(config_text())
        config = load_config_yaml(cfg, authorized_root=root)
        storage = config.project.storage_root
        catalog = register_catalog(storage, "proj1", "v1", [held], authorized=True)
        config = replace(config, privacy=PrivacyPolicy(), identity_index=True,
                         execution=ExecutionConfig(), checkpoints=True,
                         split_policy=SplitPolicy(catalog, "bench", (75, 5, 20)))
        sources = {}
        for name, value in files.items():
            raw = value.encode()
            (docs / name).write_bytes(raw)
            sources[name] = make_source(raw, document_id=Path(name).stem)
        groups = {"book.txt": SplitAssignment("test"),
                  "chapter.txt": SplitAssignment(parents=("book",))}
        measurements = {}
        decisions = {}
        for run in ("cold", "warm"):
            start, cpu = perf_counter(), process_time()
            result = run_pipeline(config, run_id=run, sources=sources, splits=groups)
            elapsed, consumed = perf_counter() - start, process_time() - cpu
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            verify_run(result.run_dir, storage)
            rows = {r["path"]: r for r in load_report_entries(result.run_dir / "reports/documents.jsonl")}
            observed = {k for k, r in rows.items() if r["reason_code"] == "PROTECTED_CONTENT"}
            tp = len(observed & {"held.txt", "window.txt"})
            clean = {"book.txt", "chapter.txt", "control.txt"}
            decisions[run] = {
                "contamination_precision": [tp, len(observed)],
                "contamination_recall": [tp, 2],
                "privacy_false_positive": [sum(r["reason_code"] == "POSSIBLE_EMAIL"
                                               for k, r in rows.items() if k != "email.txt"), n-1],
                "privacy_recall": [int(rows["email.txt"]["reason_code"] == "POSSIBLE_EMAIL"), 1],
                "clean_accepted": [sum(rows[k]["status"] == "accepted" for k in clean), len(clean)],
                "groups_preserved": [int(all(rows[k]["split"] == "test" for k in groups)), 1],
            }
            measurements[run] = {
                "seconds": elapsed, "cpu_seconds": consumed, "docs_per_second": n / elapsed,
                "mb_per_second": size / 1e6 / elapsed, "process_peak_kib": peak,
                "storage_bytes": sum(p.stat().st_size for p in storage.rglob("*") if p.is_file()),
                "identity_hits": result.identity_hits, "cache_hits": execution_status(config, run)["cache_hits"],
            }
        attempts = 0
        for resume in (False, True):
            attempts += 1
            try:
                retried = run_pipeline(config, run_id="interrupted", sources=sources,
                                       splits=groups, resume=resume,
                                       cancel=None if resume else lambda: True)
            except ContractError as exc:
                if resume or exc.code != "RUN_CANCELLED":
                    raise
            else:
                break
        verify_run(retried.run_dir, storage)
        same = (retried.training_corpus_manifest.shards == result.training_corpus_manifest.shards
                and retried.training_corpus_manifest.partition == result.training_corpus_manifest.partition)
        return {"forced_cancel": {"retries": attempts - 1, "reproduced": same},
                "inputs_sha256": digest(files), "bytes": size, "documents": n,
                "execution": asdict(config.execution), "split_policy": asdict(config.split_policy),
                "decisions": decisions, "resources": measurements}


def repair():
    """Exercise real receipt validation with a deterministic qpdf stand-in."""
    raw = _damaged_pdf(_valid_two_page_pdf())
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write_fake_qpdf(root / "bin")
        project, cfg = _repair_config(root)
        (project / "docs/damaged.pdf").write_bytes(raw)
        with patch.dict(os.environ, _path_with(root / "bin")):
            result = run_pipeline(cfg, run_id="repair",
                                  sources={"damaged.pdf": make_record(raw)})
            verify_run(result.run_dir, cfg.project.storage_root)
        return {"simulated_qpdf_verified": [len(result.document_ir_manifest.documents), 1]}
