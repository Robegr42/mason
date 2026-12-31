"""python -m tests.data.benchmarks [--shared] [--backends]"""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import platform
import subprocess

from mason.data.pipelines.checkpoints import runtime_identity
from mason.data.similarity import SimilarityPolicy
from tests.data.similarity_benchmark import benchmark
from tests.data.similarity_cases import CASES
from .fixtures import inputs, references
from .pipeline import repair, selection
from .references import digest
from .report import evaluate, shared

VERSION = "synthetic-2"
DATASET = "c2373df84fe05191fe877b391bfd464727bf2d92164ff0f581c70e187d581c14"
BASELINE = "59a98b01b03ba1eb8690b1cbbb1b6d8b716a586c4293011bd31369ffcfefa74a"


def environment():
    root = Path(__file__).resolve().parents[3]
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root,
                                         stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        commit = None
    return {**runtime_identity(), "commit": commit, "system": platform.system(),
            "kernel": platform.release(), "machine": platform.machine(), "cpus": os.cpu_count(),
            "tests_sha256": digest({str(p.relative_to(root)): digest(p.read_text())
                                    for p in (root / "tests/data").rglob("*.py")})}


def synthetic(backends=False):
    files = inputs()
    refs = references(files)
    sources = {r.key: r.source for r in refs}
    return evaluate(VERSION, refs, sources.get, files.get, backends=backends)


def review(report):
    paired = {k: {m: v[m] for m in ("layout", "structure")}
              for k, v in report["cases"].items()}
    reasons = []
    if report["dataset_sha256"] != DATASET:
        reasons.append("dataset_changed")
    if digest(paired) != BASELINE:
        reasons.append("frozen_cases_changed")
    if report["excluded"]:
        reasons.append("missing_cases")
    for name, count in report["summary"]["regressed_cases"].items():
        if count:
            reasons.append(name + "_regression")
        metrics = report["summary"]["metrics"][name]
        if metrics.get("backend_failures", [0])[0]:
            reasons.append(name + "_unavailable")
    return reasons


def run(*, backends=False, public=False):
    report = synthetic(backends)
    reasons = review(report)
    pipeline = selection()
    pipeline.update(repair())
    for counts in pipeline["decisions"].values():
        if any(a != (0 if k == "privacy_false_positive" else b)
               for k, (a, b) in counts.items()):
            reasons.append("selection_regression")
            break
    if pipeline["forced_cancel"] != {"retries": 1, "reproduced": True}:
        reasons.append("resume_regression")
    if pipeline["simulated_qpdf_verified"] != [1, 1]:
        reasons.append("repair_regression")
    similarity = benchmark(include_duplicates=True)
    similarity["policy"] = asdict(SimilarityPolicy())
    similarity["dataset_sha256"] = digest([asdict(c) for c in CASES if c.split == "test"])
    dup = similarity["duplicates"]
    if (dup != {"labelled": 5, "positives": 2, "predicted": 2, "tp": 2}
            or any(p["fp"] or p["tp"] != p["positives"] for p in similarity["profiles"].values())
            or similarity["exhaustive"] != 37
            or similarity["exhaustive"] != similarity["recovered"]):
        reasons.append("similarity_regression")
    return {"dataset": VERSION, "environment": environment(),
            "extraction": shared(report) if public else report,
            "selection": pipeline, "similarity": similarity,
            "review": reasons, "real_evaluation": "not_evaluated"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backends", action="store_true")
    parser.add_argument("--shared", action="store_true")
    options = parser.parse_args()
    result = run(backends=options.backends, public=options.shared)
    print(json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False))
    raise SystemExit(int(bool(result["review"])))
