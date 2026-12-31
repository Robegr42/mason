"""Run each size and policy in a fresh Linux process. Synthetic TXT only."""
import argparse
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import platform
import resource
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from unittest.mock import patch

from mason.data import PlaintextExtractor, SnapshotStore, load_config_yaml, run_pipeline, verify_run
from mason.data.identity_index import IdentityIndex
from mason.data.pipelines import txt
from mason.data.pipelines.progress import Segments
from mason.data.config import ExecutionConfig
from mason.data.exporters import jsonl
from mason.data.pipelines.checkpoints import runtime_identity
from tests.data.test_pipeline_txt import config_text, make_source


# JSONL logical digests measured before the CORPUS-28 changes.
BASE = {
    4: "46108d90e86345c4c4fb844d1871e17e1806ffc4a357ba222c205ad6326d111c",
    12: "af1f511eaa733a3cd44ee87e30c11633d707d03ca3cec95f853a362bb14b7b78",
}


def timed(stages, target, name):
    function = getattr(target, name)
    totals = stages[name] = {"calls": 0, "cpu": 0, "seconds": 0}

    def measured(*args, **kwargs):
        start, cpu = perf_counter(), process_time()
        value = function(*args, **kwargs)
        totals["calls"] += 1
        totals["seconds"] += perf_counter() - start
        totals["cpu"] += process_time() - cpu
        return value

    return patch.object(target, name, measured)


def measure(count, segment_bytes=None):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        docs = root / "docs"
        docs.mkdir()
        path = root / "project.yaml"
        path.write_text(config_text())
        execution = ExecutionConfig(segment_records=4)
        if segment_bytes is not None:
            execution = replace(execution, segment_bytes=segment_bytes)
        cfg = replace(load_config_yaml(path, authorized_root=root),
                      execution=execution, identity_index=True)
        sources = {}
        for i in range(count):
            name = f"d{i:04d}"
            raw = name.encode() + b" " + b"a" * (8192 if i % 2 else 128)
            (docs / (name + ".txt")).write_bytes(raw)
            sources[name + ".txt"] = make_source(raw, document_id=name)
        start, cpu = perf_counter(), process_time()
        stages = {}
        with ExitStack() as stack:
            for obj, name in ((txt, "inventory"), (txt, "_read_source_bytes"),
                              (PlaintextExtractor, "extract"), (IdentityIndex, "lookup"),
                              (IdentityIndex, "_commit_verified"), (Segments, "write_record"),
                              (Segments, "finalize"), (txt, "verify_run")):
                stack.enter_context(timed(stages, obj, name))
            result = run_pipeline(cfg, run_id="scale", sources=sources)
        build = {"seconds": perf_counter()-start, "cpu": process_time()-cpu}
        calls = {"snapshot_reads": 0, "snapshot_bytes": 0, "validations": 0}
        read, validate = SnapshotStore.read, jsonl.validate_text_record

        def counted_read(store, ref):
            calls["snapshot_reads"] += 1
            calls["snapshot_bytes"] += ref.size_bytes
            return read(store, ref)

        def counted_validate(record):
            calls["validations"] += 1
            return validate(record)

        with (patch.object(SnapshotStore, "read", counted_read),
              patch.object(jsonl, "validate_text_record", counted_validate)):
            start, cpu = perf_counter(), process_time()
            verify_run(result.run_dir, cfg.project.storage_root)
            check = {"seconds": perf_counter()-start, "cpu": process_time()-cpu, **calls}
        digest = sha256()
        sizes = []
        manifest = result.training_corpus_manifest
        for shard in manifest.shards:
            size = 0
            for row in jsonl.iter_jsonl_records(result.run_dir / "artifacts/training_corpus" / shard.path):
                line = jsonl.encode_text_record(row)
                digest.update(line)
                size += len(line)
            sizes.append(size)
        if sum(s.record_count for s in manifest.shards) != count or digest.hexdigest() != BASE[count]:
            raise ValueError("logical corpus differs from baseline")
        if segment_bytes is not None and max(sizes) > segment_bytes:
            raise ValueError("segment exceeds logical byte limit")
        if calls["snapshot_reads"] > count * 2 or calls["validations"] != count:
            raise ValueError("unexpected verification passes")
        return {"stages": stages, "documents": count, "segment_bytes": segment_bytes, "build": build,
                "verify": check, "logical_sizes": sizes, "logical_sha256": digest.hexdigest(),
                "gzip_bytes": sum(s.size_bytes for s in manifest.shards),
                "rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                "machine": platform.machine(), "runtime": runtime_identity()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("count", type=int, choices=[4, 12])
    parser.add_argument("--segment-bytes", type=int)
    args = parser.parse_args()
    print(json.dumps(measure(args.count, args.segment_bytes), sort_keys=True))
