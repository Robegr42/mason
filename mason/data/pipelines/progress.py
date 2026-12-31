"""Single writer journal and immutable JSONL segments on local Linux storage."""
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
import os
from pathlib import Path
import sys
from time import monotonic

from mason.contracts import ContractError, canonical_sha256
from mason.data.exporters import JsonlExporter, ShardArtifact
from mason.data.exporters.jsonl import _encode_validated, validate_text_record
from mason.data.reports.io import read_json_object, write_json_atomic
from mason.data.reports.manifests import _file_hash_size
from mason.data.sources import SnapshotRef, SnapshotStore
from .checkpoints import runtime_identity


def _reject():
    raise ContractError("RESUME_MISMATCH", "Missing, foreign or incompatible run state")


def _write(path, value):
    write_json_atomic(path, {"payload": value, "digest": canonical_sha256(value)})


def _read(path):
    data = read_json_object(path)
    if type(data.get("payload")) is not dict or canonical_sha256(data["payload"]) != data.get("digest"):
        _reject()
    return data["payload"]


def _sync(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish_directory(src, dest):
    # Never replace an empty directory that appeared after the initial check.
    from ctypes import CDLL, get_errno
    rename = CDLL(None, use_errno=True).renameat2
    if rename(-100, os.fsencode(src), -100, os.fsencode(dest), 1):
        raise OSError(get_errno(), "Cannot publish run without replacement")
    _sync(dest.parent)
    _sync(src.parent)


def _inputs(config, entries, sources, splits, run):
    return {"schema": 1, "project": config.project.id, "run": run,
            "config": config.effective_sha256, "runtime": runtime_identity(),
            "sources": canonical_sha256({k: v.to_dict() for k, v in sources.items()}),
            "assignments": canonical_sha256({k: {**asdict(v), "parents": list(v.parents)}
                                               for k, v in splits.items()}),
            "inventory": canonical_sha256([[e.path, e.state, e.format, e.sha256, e.size,
                                             e.representative, [d.to_dict() for d in e.diagnostics]]
                                            for e in entries])}


class Journal:
    def __init__(self, workspace, final, identity, cancel):
        self.workspace = workspace
        self.final = final
        self.delivery = workspace / "delivery"
        self.state = workspace / "state.json"
        self.identity = identity
        self.cancel = cancel
        self.started = monotonic()
        self.reused = 0
        self.hits = 0
        self.processed = 0

    def check(self):
        if self.cancel and self.cancel():
            raise ContractError("RUN_CANCELLED", "Run cancelled before publication")

    def stage(self, stage):
        _write(self.state, {"identity": self.identity, "stage": stage,
                            "elapsed_ms": int((monotonic() - self.started) * 1000),
                            "processed": self.processed, "cache_hits": self.hits,
                            "reused_segments": self.reused})

    def entry(self, entry, row, snapshot, hit):
        self.check()
        key = canonical_sha256(entry.path)
        path = self.workspace / "entries" / (key + ".json")
        value = {"input": canonical_sha256([key, entry.sha256, self.identity["sources"]]),
                 "snapshot": snapshot.to_dict() if snapshot else None,
                 "status": row["status"], "reason": row["reason_code"]}
        if path.exists() and _read(path) != value:
            _reject()
        _write(path, value)
        self.processed += 1
        self.hits += int(hit)

    def publish(self, training, purposes, similarity):
        from mason.data.reports import (DIAGNOSTICS_REPORT_REL, DOCUMENTS_REPORT_REL,
                                        DOCUMENT_IR_MANIFEST_REL, RUN_REPORT_REL,
                                        TRAINING_CORPUS_MANIFEST_REL)
        allowed = {RUN_REPORT_REL, DOCUMENTS_REPORT_REL, DIAGNOSTICS_REPORT_REL,
                   DOCUMENT_IR_MANIFEST_REL}
        if similarity:
            allowed.add(similarity["path"])
        allowed.update(f"artifacts/{purpose}/manifest.json" for purpose in purposes)
        if training:
            allowed.add(TRAINING_CORPUS_MANIFEST_REL)
            allowed.update("artifacts/training_corpus/" + shard.path for shard in training.shards)
        if {p.relative_to(self.delivery).as_posix() for p in self.delivery.rglob("*")
                if not p.is_dir()} != allowed:
            _reject()
        self.check()
        self.stage("publishing")
        for directory, _, _ in os.walk(self.delivery, topdown=False):
            _sync(directory)
        _publish_directory(self.delivery, self.final)
        self.stage("complete")


@contextmanager
def coordinate(config, run, entries, sources, splits, resume, cancel):
    final = config.output_root / run
    if final.is_symlink() or final.exists():
        raise ContractError("RUN_EXISTS", "Output directory already exists")
    if not config.execution:
        if resume or cancel is not None:
            _reject()
        yield None
        return
    if not sys.platform.startswith("linux"):
        raise ContractError("EXECUTION_UNAVAILABLE", "Recovery requires Linux filesystem controls")
    import fcntl
    workspace = final.parent / (".mason-" + run)
    if workspace.resolve() != workspace:
        _reject()
    if resume:
        if not workspace.is_dir():
            _reject()
    else:
        try:
            workspace.mkdir(mode=0o700, parents=True)
        except FileExistsError:
            raise ContractError("RUN_EXISTS", "Run workspace already exists") from None
    fd = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ContractError("RUN_BUSY", "Another coordinator owns the run") from None
        identity = _inputs(config, entries, sources, splits, run)
        journal = Journal(workspace, final, identity, cancel)
        if resume:
            if any(p.is_symlink() or not (p.is_dir() or p.is_file()) for p in workspace.rglob("*")):
                _reject()
            state = _read(journal.state)
            if (state["identity"] != identity or state["stage"] not in {
                    "preparing", "processing", "selecting", "reporting", "verifying",
                    "publishing", "interrupted"} or final.exists()):
                _reject()
            store = SnapshotStore(config.project.storage_root, project_id=config.project.id)
            for path in (workspace / "entries").glob("*.json"):
                ref = _read(path)["snapshot"]
                if ref:
                    store.read(SnapshotRef.from_dict(ref))
            for path in workspace.rglob(".*.tmp"):
                path.unlink()
        journal.stage("preparing")
        journal.delivery.mkdir(exist_ok=resume)
        try:
            journal.check()
            journal.stage("processing")
            yield journal
        except BaseException as exc:
            if not final.exists():
                terminal = isinstance(exc, ContractError) and exc.code in {
                    "SPLIT_CONFLICT", "INVALID_SPLIT_POLICY", "IDENTITY_COLLISION"}
                journal.stage("failed" if terminal else "interrupted")
            raise
    finally:
        os.close(fd)


class Segments:
    """Replay logical records, writing only uncommitted shards."""
    def __init__(self, journal, limit, output, options, *, byte_limit=None):
        self.journal = journal
        self.limit = limit
        self.byte_limit = byte_limit
        self.logical_bytes = 0
        self.output = output
        self.options = options
        self.shards = []
        self.count = 0
        self.writer = None
        self.receipts = journal.workspace / "segments"
        self.receipts.mkdir(exist_ok=True)

    def _open(self):
        name = f"corpus-{len(self.shards):05d}"
        self.path = self.receipts / (name + ".json")
        self.digest = sha256()
        self.writer = JsonlExporter(self.output, name=name, **self.options)
        self.saved = _read(self.path) if self.path.exists() else None
        if self.saved is None:
            self.writer.__enter__()
        else:
            shard = ShardArtifact.from_dict(self.saved["artifact"])
            if (shard.path != self.writer.filename or
                    _file_hash_size(self.output / shard.path) != (shard.file_sha256, shard.size_bytes)):
                _reject()

    def write_record(self, record):
        self.journal.check()
        clean = validate_text_record(record)
        line = _encode_validated(clean)
        if (len(line) > self.options["max_record_bytes"]
                or (self.byte_limit is not None and len(line) > self.byte_limit)):
            raise ContractError("RECORD_TOO_LARGE", "Record exceeds configured byte limit")
        if self.count and self.byte_limit is not None and self.logical_bytes + len(line) > self.byte_limit:
            self._close()
        if not self.count:
            self._open()
        if not self.saved:
            self.writer._write_validated(clean, line)
        self.digest.update(line)
        self.logical_bytes += len(line)
        self.count += 1
        if self.count == self.limit or self.logical_bytes == self.byte_limit:
            self._close()

    def _close(self):
        if self.saved:
            shard = ShardArtifact.from_dict(self.saved["artifact"])
            if self.saved["records"] != self.digest.hexdigest() or shard.record_count != self.count:
                _reject()
            self.journal.reused += 1
        else:
            shard = self.writer.finalize()
            _write(self.path, {"artifact": shard.to_dict(), "records": self.digest.hexdigest()})
        self.shards.append(shard)
        self.writer = None
        self.count = 0
        self.logical_bytes = 0

    def finalize(self):
        if self.count:
            self._close()
        if (len(list(self.receipts.glob("*.json"))) != len(self.shards)
                or {p.name for p in self.output.glob("*.jsonl*")} != {s.path for s in self.shards}):
            _reject()
        return tuple(self.shards)

    def abort(self):
        if self.writer:
            self.writer.abort()


def execution_status(config, run):
    from mason.contracts.validation import require_id
    require_id(run, "run_id")
    path = config.output_root / (".mason-" + run) / "state.json"
    if path.resolve() != path:
        _reject()
    data = _read(path)
    if data["identity"]["project"] != config.project.id:
        _reject()
    return data
