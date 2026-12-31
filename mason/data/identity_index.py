"""Project-local exact identity cache. Decisions are history, never permissions."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3

from mason.contracts import (ContractError, PermissionPurpose, PermissionStatus,
                             canonical_sha256)
from mason.contracts.validation import require_id, require_hash
from mason.data.document import Diagnostic
from mason.data.privacy import withheld_purposes
from mason.data.selection import CONTENT_POLICY, canonical_text, content_key
from mason.data.sources import SnapshotStore

_SCHEMA = 1
_PURPOSES = frozenset(p.value for p in PermissionPurpose)
_CODE = "INDEX_OCCURRENCE"


def _invalid(message):
    raise ContractError("INVALID_IDENTITY_INDEX", message)


def _receipt(row):
    receipts = [d.get("details") for d in row["diagnostics"] if d["code"] == _CODE]
    if len(receipts) != 1 or type(receipts[0]) is not dict:
        _invalid("Missing or repeated identity receipt")
    return receipts[0]


def _eligible(row, snapshot):
    return not snapshot.partial and (row["status"] == "accepted" or
        row["reason_code"] in {"TRAINING_VIEW_DISABLED", "TRAINING_NOT_AUTHORIZED",
                               "DUPLICATE_CONTENT", "RECORD_TOO_LARGE", "PRIVACY_VIEW_WITHHELD"})


def _winners(items):
    winners = {}
    for row, ref, info in items:
        for purpose in info["purposes"]:
            if purpose == "training" and row["status"] != "accepted":
                continue
            key = (purpose, info["content_sha256"])
            rank = (ref.source_id, ref.source_revision, ref.document_id, ref.revision_id)
            if key not in winners or rank < winners[key]:
                winners[key] = rank
    return winners


def record_occurrences(rows, refs, sources, keys, formats):
    """Persist reproducible selection inputs alongside the verified run."""
    for row in rows:
        path = row["path"]
        if path not in refs:
            continue
        ref = refs[path]
        source = sources[path]
        withheld = withheld_purposes(row)
        purposes = sorted(p.purpose.value for p in source.permissions
                          if p.status is PermissionStatus.ALLOWED and _eligible(row, ref)
                          and p.purpose.value not in withheld)
        info = {"policy": CONTENT_POLICY, "content_sha256": keys[path],
                "format": formats[path], "purposes": purposes,
                "source_record_sha256": canonical_sha256(source.to_dict())}
        row["diagnostics"].append(Diagnostic(
            _CODE, "Exact identity and eligible purposes", stage="selection",
            details=info).to_dict())


def verify_occurrences(rows, refs, store):
    """Verify snapshots and equality even if the local database is gone."""
    _verify_occurrences(rows, refs, store, None)


def _verify_occurrences(rows, refs, store, checked_keys):
    """Only verify_run supplies keys computed while validating the same snapshots."""
    if not any(d["code"] == _CODE for row in rows for d in row["diagnostics"]):
        return
    first = {}
    for row in rows:
        path = row["path"]
        if path not in refs:
            if any(d["code"] == _CODE for d in row["diagnostics"]):
                _invalid("Identity receipt without a snapshot")
            continue
        info = _receipt(row)
        ref = refs[path]
        purposes = info.get("purposes")
        if (set(info) != {"policy", "content_sha256", "format", "purposes",
                          "source_record_sha256"} or info["policy"] != CONTENT_POLICY
                or type(info["format"]) is not str or not info["format"]
                or type(purposes) is not list
                or any(type(p) is not str or p not in _PURPOSES for p in purposes)
                or purposes != sorted(set(purposes))
                or withheld_purposes(row).intersection(purposes)
                or (purposes and not _eligible(row, ref))
                or (row["status"] == "accepted" and "training" not in purposes)):
            _invalid("Invalid identity receipt")
        require_hash(info["source_record_sha256"], "source_record_sha256")
        doc = store.read(ref) if checked_keys is None else None
        key = content_key(doc) if checked_keys is None else checked_keys[path]
        if key != info["content_sha256"]:
            _invalid("Identity differs from snapshot")
        previous = first.setdefault(key, ref)
        if (previous != ref and canonical_text(doc or store.read(ref))
                != canonical_text(store.read(previous))):
            _invalid("Unequal texts share an identity")


class IdentityIndex:
    """One SQLite file per project. Rebuild from verified, indexed runs only."""

    def __init__(self, storage_root, project_id):
        self.store = SnapshotStore(storage_root, project_id=project_id)
        self.path = self.store.revisions_dir.parent / "identities.sqlite3"

    @contextmanager
    def _connection(self):
        path = self.path
        if path.resolve() != path:
            _invalid("Index path contains a symbolic link")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not path.exists():
            path.touch(mode=0o600, exist_ok=True)
        if not path.is_file() or path.stat().st_nlink != 1:
            _invalid("Expected private regular index file")
        db = sqlite3.connect(path, timeout=5)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    _invalid("Unrecognized identity database")
                db.execute("CREATE TABLE owner(project TEXT PRIMARY KEY)")
                db.execute("INSERT INTO owner VALUES (?)", (self.store.project_id,))
                db.execute("""CREATE TABLE identities(
                    policy TEXT, snapshot TEXT, content TEXT NOT NULL,
                    PRIMARY KEY(policy, snapshot))""")
                db.execute("CREATE INDEX content_lookup ON identities(policy,content)")
                db.execute("CREATE TABLE runs(run TEXT PRIMARY KEY, digest TEXT NOT NULL)")
                db.execute("""CREATE TABLE occurrences(
                    run TEXT REFERENCES runs, revision TEXT, source TEXT, source_revision TEXT,
                    document TEXT, bytes_hash TEXT, format TEXT, policy TEXT, snapshot TEXT,
                    record_hash TEXT, PRIMARY KEY(run,revision),
                    FOREIGN KEY(policy,snapshot) REFERENCES identities)""")
                db.execute("""CREATE TABLE decisions(
                    run TEXT, revision TEXT, purpose TEXT, representative TEXT,
                    PRIMARY KEY(run,revision,purpose),
                    FOREIGN KEY(run,revision) REFERENCES occurrences,
                    FOREIGN KEY(run,representative) REFERENCES occurrences)""")
                db.execute(f"PRAGMA user_version={_SCHEMA}")
            elif version != _SCHEMA:
                _invalid("Unsupported identity database version")
            if db.execute("SELECT project FROM owner").fetchall() != [(self.store.project_id,)]:
                _invalid("Index owner differs")
            yield db
            db.commit()
        finally:
            db.close()

    def lookup(self, refs):
        hits = {}
        if self.path.exists():
            with self._connection() as db:
                for path, ref in refs.items():
                    if ref.project_id != self.store.project_id:
                        _invalid("Snapshot belongs to another project")
                    row = db.execute("SELECT content FROM identities WHERE policy=? AND snapshot=?",
                                     (CONTENT_POLICY, ref.snapshot_sha256)).fetchone()
                    if row:
                        hits[path] = row[0]
        return hits

    def lookup_signatures(self, refs, policy):
        from hashlib import sha256
        hits = {}
        if not self.path.exists():
            return hits
        with self._connection() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='similarity_v1'").fetchone():
                return hits
            key = policy.digest
            for revision, ref in refs.items():
                if ref.project_id != self.store.project_id or ref.revision_id != revision:
                    _invalid("Snapshot belongs to another project or revision")
                row = db.execute("SELECT signature,digest FROM similarity_v1 "
                                 "WHERE policy=? AND snapshot=?", (key, ref.snapshot_sha256)).fetchone()
                if row and isinstance(row[0], bytes) and len(row[0]) == 8 * policy.permutations:
                    raw = row[0]
                    if sha256(raw).hexdigest() == row[1]:
                        hits[revision] = tuple(int.from_bytes(raw[i:i+8])
                                               for i in range(0, len(raw), 8))
        return hits

    @staticmethod
    def _save_signatures(db, refs, policy, signatures):
        from hashlib import sha256
        db.execute("""CREATE TABLE IF NOT EXISTS similarity_v1(
            policy TEXT, snapshot TEXT, signature BLOB NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(policy,snapshot))""")
        key = policy.digest
        for ref in refs.values():
            signature = signatures.get(ref.revision_id)
            if signature:
                raw = b"".join(v.to_bytes(8, "big") for v in signature)
                db.execute("INSERT OR REPLACE INTO similarity_v1 VALUES (?,?,?,?)",
                           (key, ref.snapshot_sha256, raw, sha256(raw).hexdigest()))

    def _commit_verified(self, report, rows, manifest, *, signature_cache=None):
        if report.project_id != self.store.project_id:
            _invalid("Run belongs to another project")
        refs = {item.path: item.snapshot for item in manifest.documents}
        items = [(row, refs[row["path"]], _receipt(row))
                 for row in rows if row["path"] in refs]
        winners = _winners(items)
        run = report.run_id
        digest = canonical_sha256(report.to_dict())
        with self._connection() as db:
            db.execute("INSERT OR IGNORE INTO runs VALUES (?,?)", (run, digest))
            if db.execute("SELECT digest FROM runs WHERE run=?", (run,)).fetchone() != (digest,):
                _invalid("Run identifier already bound to another verified report")
            if signature_cache is not None:
                self._save_signatures(db, refs, *signature_cache)
            db.execute("DELETE FROM decisions WHERE run=?", (run,))
            db.execute("DELETE FROM occurrences WHERE run=?", (run,))
            for _, ref, info in items:
                db.execute("""INSERT INTO identities VALUES (?,?,?)
                    ON CONFLICT(policy,snapshot) DO UPDATE SET content=excluded.content""",
                    (CONTENT_POLICY, ref.snapshot_sha256, info["content_sha256"]))
                db.execute("INSERT INTO occurrences VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (run, ref.revision_id, ref.source_id, ref.source_revision,
                            ref.document_id, ref.source_sha256, info["format"],
                            CONTENT_POLICY, ref.snapshot_sha256, info["source_record_sha256"]))
            for _, ref, info in items:
                for purpose in info["purposes"]:
                    winner = winners.get((purpose, info["content_sha256"]))
                    db.execute("INSERT INTO decisions VALUES (?,?,?,?)",
                               (run, ref.revision_id, purpose, winner[-1] if winner else None))
        return len(items)

    def rebuild(self, run_dir):
        from mason.data.reports import (verify_run, load_document_ir_manifest,
                                        load_report_entries)
        report = verify_run(run_dir, self.store.storage_root)
        path = Path(run_dir)
        manifest = load_document_ir_manifest(path / report.artifacts["document_ir_manifest"]["path"])
        rows = load_report_entries(path / report.artifacts["documents_report"]["path"])
        return self._commit_verified(report, rows, manifest)

    def representatives(self, run_id, purpose):
        """Return historical document IDs. Does not authorize any use or access."""
        require_id(run_id, "run_id")
        if purpose not in _PURPOSES:
            _invalid("Unknown selection purpose")
        if not self.path.exists():
            return ()
        with self._connection() as db:
            return tuple(row[0] for row in db.execute("""
                SELECT o.document FROM decisions d JOIN occurrences o
                ON o.run=d.run AND o.revision=d.revision
                WHERE d.run=? AND d.purpose=? AND d.revision=d.representative
                ORDER BY o.document""", (run_id, purpose)))
