"""Bounded isolated extraction. Only the coordinator publishes results."""
from dataclasses import replace
import os
from time import monotonic

from mason.contracts import ContractError
from mason.data.document import Diagnostic
from mason.data.sources import SnapshotStore


def _limits(policy):
    import resource
    for key, value in ((resource.RLIMIT_AS, policy.memory_mib << 20),
                       (resource.RLIMIT_FSIZE, policy.file_mib << 20),
                       (resource.RLIMIT_NOFILE, policy.handles),
                       (resource.RLIMIT_CPU, policy.timeout_seconds)):
        _, hard = resource.getrlimit(key)
        resource.setrlimit(key, (value if hard == resource.RLIM_INFINITY else min(value, hard), hard))


def _child(pipe, entry, diagnostics, config, mode, source, assignment, seen):
    from .txt import _process_entry, _registry
    try:
        os.setsid()
        _limits(config.execution)
        entry = replace(entry, diagnostics=tuple(Diagnostic.from_dict(d) for d in diagnostics))
        hits = []
        row, snapshot = _process_entry(
            entry, config=config, mode=mode,
            sources={entry.path: source}, splits={entry.path: assignment} if assignment else {},
            registry=_registry(config),
            store=SnapshotStore(config.project.storage_root, project_id=config.project.id),
            seen_document_ids={source.document_id} if seen else set(), hits=hits)
        pipe.send((row, snapshot, bool(hits)))
    except Exception:
        pipe.send(None)
    finally:
        pipe.close()


def _stop(worker):
    import signal
    if worker.is_alive():
        try:
            os.killpg(worker.pid, signal.SIGKILL)
        except ProcessLookupError:
            worker.kill()
    worker.join()
    worker.close()


def _batch(batch, config, mode, sources, splits, seen, journal):
    import multiprocessing as mp
    from multiprocessing.connection import wait

    ctx = mp.get_context("spawn")
    jobs = {}
    results = {}
    try:
        for entry in batch:
            journal.check()
            parent, child = ctx.Pipe(duplex=False)
            source = sources.get(entry.path)
            worker = ctx.Process(target=_child, args=(
                child, replace(entry, diagnostics=()), [d.to_dict() for d in entry.diagnostics],
                config, mode, source, splits.get(entry.path),
                bool(source and source.document_id in seen)))
            worker.start()
            child.close()
            jobs[parent] = (worker, entry, monotonic() + config.execution.timeout_seconds)
        while jobs:
            journal.check()
            ready = wait(jobs, timeout=0.1)
            for pipe, (worker, entry, deadline) in list(jobs.items()):
                if monotonic() >= deadline:
                    raise ContractError("WORKER_TIMEOUT", "Extraction exceeded wall clock limit")
                if pipe not in ready:
                    continue
                try:
                    result = pipe.recv()
                except EOFError:
                    result = None
                if result is None:
                    raise ContractError("WORKER_FAILED", "Isolated extraction failed")
                results[entry.path] = result
                worker.join(timeout=1)
                _stop(worker)
                pipe.close()
                del jobs[pipe]
    finally:
        for pipe, (worker, _, _) in jobs.items():
            _stop(worker)
            pipe.close()
    for entry in batch:
        yield entry, *results[entry.path]


def process(entries, config, mode, sources, splits, registry, store, journal):
    from .txt import _process_entry

    seen = set()
    width = config.execution.workers if journal else 0
    if not width:
        for entry in entries:
            if journal:
                journal.check()
            hits = []
            row, snapshot = _process_entry(
                entry, config=config, mode=mode, sources=sources, splits=splits,
                registry=registry, store=store, seen_document_ids=seen, hits=hits)
            yield entry, row, snapshot, bool(hits)
        return
    # Never race two revisions of the same document ID.
    offset = 0
    while offset < len(entries):
        batch = []
        ids = set()
        for entry in entries[offset:offset + width]:
            source = sources.get(entry.path)
            if source and source.document_id in ids:
                break
            if source:
                ids.add(source.document_id)
            batch.append(entry)
        for entry, row, snapshot, hit in _batch(batch, config, mode, sources, splits, seen, journal):
            if snapshot:
                seen.add(snapshot.document_id)
            yield entry, row, snapshot, hit
        offset += len(batch)
