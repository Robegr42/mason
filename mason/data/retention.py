"""Read-only planning. Dates and holds must be supplied by the project."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Mapping

from mason.contracts import ContractError
from mason.data.reports import (DOCUMENT_IR_MANIFEST_REL, load_document_ir_manifest,
                                verify_run)
from mason.data.sources import SnapshotStore


@dataclass(frozen=True, slots=True)
class RetentionReport:
    project_id: str
    expired_runs: tuple[str, ...]
    review_candidates: tuple[str, ...]
    protected: tuple[str, ...]


def simulate_retention(storage_root, project_id: str,
                       runs: Mapping[Path, date | None], *, as_of: date,
                       held_revisions=()) -> RetentionReport:
    """Summarize only supplied runs. An expired reference is never a deletion grant."""
    if type(as_of) is not date or any(
            when is not None and type(when) is not date for when in runs.values()):
        raise ContractError("INVALID_INPUT", "Expected explicit retention dates")
    store = SnapshotStore(storage_root, project_id=project_id)
    live = set(held_revisions)
    expired = set()
    seen = set()
    refs = defaultdict(set)
    for path, until in runs.items():
        report = verify_run(path, storage_root)
        if report.project_id != project_id or report.run_id in seen:
            raise ContractError("INVALID_INPUT", "Unrelated or repeated run")
        seen.add(report.run_id)
        if until is not None and until <= as_of:
            expired.add(report.run_id)
        manifest = load_document_ir_manifest(Path(path) / DOCUMENT_IR_MANIFEST_REL)
        for item in manifest.documents:
            doc = store.read(item.snapshot)
            chain = set()
            while True:
                revision = doc.revision
                if revision.revision_id in chain:
                    raise ContractError("INVALID_MANIFEST", "Cyclic revision history")
                chain.add(revision.revision_id)
                refs[report.run_id].add(revision.revision_id)
                if revision.revision_id in live:
                    live.update(chain)
                if not revision.parent_revision_id:
                    break
                doc = store.load(revision.parent_revision_id)
            if live.intersection(chain):
                live.update(chain)
    for run in seen - expired:
        live.update(refs[run])
    due = {rid for run in expired for rid in refs[run]}
    return RetentionReport(project_id, tuple(sorted(expired)), tuple(sorted(due - live)),
                           tuple(sorted(due & live)))
