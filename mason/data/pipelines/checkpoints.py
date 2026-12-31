"""Opt-in extraction checkpoints. Decisions and output are never cached."""
from functools import cache
from hashlib import sha256
from pathlib import Path
import sys
import zlib
from importlib.metadata import version, PackageNotFoundError

from mason.contracts import ContractError, canonical_sha256
from mason.data.document import Diagnostic, ExtractionResult, ExtractionState
from mason.data.reports.io import read_json_object, write_json_atomic
from mason.data.sources import SnapshotRef


def _version(name):
    try:
        return version(name)
    except PackageNotFoundError:
        return None


@cache
def runtime_identity():
    root = Path(__file__).resolve().parents[2]
    code = {str(path.relative_to(root)): sha256(path.read_bytes()).hexdigest()
            for package in ("contracts", "data") for path in (root / package).rglob("*.py")}
    return {"code": canonical_sha256(code), "python": sys.version,
            "zlib": zlib.ZLIB_RUNTIME_VERSION,
            "packages": {name: _version(name) for name in
                         ("pypdf", "markdown-it-py", "PyYAML", "pypdfium2", "pdfminer.six")}}


def checkpoint_path(store, config, source, entry):
    # Repair and fallback depend on external executables or native engines.
    if entry.state != "admissible" or config.extraction.pdf.fallback_backends:
        return None
    key = canonical_sha256({
        "policy": "local-extraction-2", "config": config.effective_sha256,
        "source": source.to_dict(), "path": entry.path,
        "versions": runtime_identity(),
    })
    path = store.revisions_dir.parent / "checkpoints" / (key + ".json")
    if path.resolve() != path:
        raise ContractError("SOURCE_ACCESS_DENIED", "Invalid checkpoint path")
    return path


def restore(path, store, source):
    if path is None or not path.is_file():
        return None
    try:
        data = read_json_object(path)
        if data["key"] != path.stem or canonical_sha256(data["payload"]) != data["digest"]:
            return None
        payload = data["payload"]
        ref = SnapshotRef.from_dict(payload["ref"])
        if (ref.partial or (ref.document_id, ref.source_id, ref.source_revision, ref.source_sha256)
                != (source.document_id, source.source_id, source.source_revision, source.source_sha256)):
            return None
        doc = store.read(ref)
        return ExtractionResult(ExtractionState.COMPLETE, doc,
                                tuple(Diagnostic.from_dict(d) for d in payload["diagnostics"]))
    except (ContractError, KeyError, TypeError, ValueError):
        return None


def save(path, ref, diagnostics):
    if path is None or ref.partial:
        return
    payload = {"ref": ref.to_dict(), "diagnostics": [d.to_dict() for d in diagnostics]}
    write_json_atomic(path, {"key": path.stem, "payload": payload,
                             "digest": canonical_sha256(payload)})
