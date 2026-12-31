"""Offline two-pass synthetic measurement. No application performance target."""
import json
from pathlib import Path
import platform
import tempfile
from time import perf_counter
import tracemalloc

from mason.data import load_config_yaml, run_pipeline
from mason.data.identity_index import IdentityIndex
from tests.data.test_pipeline_txt import config_text, make_source


def measure(count=12):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "docs").mkdir()
        path = root / "settings.yaml"
        path.write_text(config_text().replace("  views:", "  identity_index: true\n  views:"))
        config = load_config_yaml(path, authorized_root=root)
        sources = {}
        for i in range(count):
            name = f"item-{i:04}.txt"
            data = (f"Section {i // 2}. " * 20).encode()
            (root / "docs" / name).write_bytes(data)
            sources[name] = make_source(data, document_id=f"doc-{i:04}")
        index = IdentityIndex(config.project.storage_root, config.project.id)
        metrics = []
        for run in ("first", "repeat"):
            tracemalloc.start()
            start = perf_counter()
            result = run_pipeline(config, run_id=run, sources=sources)
            elapsed = perf_counter() - start
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            metrics.append({"run": run, "seconds": round(elapsed, 3),
                            "peak_python_bytes": peak, "index_bytes": index.path.stat().st_size,
                            "hits": result.identity_hits, "accepted": result.report.counts["accepted"]})
        if (index.representatives("first", "training") != index.representatives("repeat", "training")
                or metrics[1]["hits"] != count or metrics[0]["hits"] != 0):
            raise AssertionError("Inconsistent two-pass selection")
        return {"python": platform.python_version(), "machine": platform.machine(),
                "sources": count, "measurements": metrics}


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
