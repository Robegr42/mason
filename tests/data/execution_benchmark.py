"""Run once per worker count for independent peak RSS measurements."""
import json
from pathlib import Path
import resource
import sys
import tempfile
from time import perf_counter

from mason.data import load_config_yaml, run_pipeline
from mason.data.pipelines.progress import execution_status
from tests.data.test_pipeline_txt import config_text, make_source


def measure(workers, count=4):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "docs").mkdir()
        yaml = root / "config.yaml"
        yaml.write_text(config_text().replace(
            "  views:", f"  execution: {{workers: {workers}, segment_records: 2}}\n  views:"))
        config = load_config_yaml(yaml, authorized_root=root)
        sources = {}
        for i in range(count):
            name = f"source-{i}.txt"
            data = f"Section {i}.\n".encode() * 100
            (root / "docs" / name).write_bytes(data)
            sources[name] = make_source(data, document_id=f"d{i}")
        for run in ("cold", "warm"):
            start = perf_counter()
            result = run_pipeline(config, run_id=run, sources=sources)
            elapsed = perf_counter() - start
            assert result.report.counts["accepted"] == count
            print(json.dumps({"run": run, "workers": workers, "sources": count,
                  "hits": execution_status(config, run)["cache_hits"],
                  "docs_per_second": round(count / elapsed, 3),
                  "parent_peak_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  "child_peak_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss}))


if __name__ == "__main__":
    measure(int(sys.argv[1]))
