"""Local annotations and permission boundary for small, aligned examples."""
from dataclasses import asdict, dataclass
import json

from mason.contracts import (PermissionPurpose, PermissionStatus, SourceRecord,
                             SourceStatus, sha256_bytes)
from mason.data import Source

MAX_CHARS = 2048
MAX_BLOCKS = 128
MAX_BYTES = 16 * 1024 * 1024


def digest(value):
    return sha256_bytes(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                   separators=(",", ":")).encode())


@dataclass(frozen=True)
class Leaf:
    text: str
    kind: str
    locator: str
    page: int | None = None


@dataclass(frozen=True)
class Reference:
    key: str
    source: SourceRecord
    fmt: str
    profile: str
    language: str
    group: str
    split: str
    text: str
    leaves: tuple[Leaf, ...]
    rejection: str | None = None
    cid: bool = False


def validate(refs):
    ids, splits = set(), {}
    for ref in refs:
        if (ref.key in ids or ref.split not in ("tune", "dev", "test")
                or not all(isinstance(v, str) and v.strip() for v in
                           (ref.key, ref.group, ref.fmt, ref.language, ref.profile))
                or len(ref.text) > MAX_CHARS or len(ref.leaves) > MAX_BLOCKS
                or sum(len(b.text) for b in ref.leaves) > MAX_CHARS
                or any(not b.text or not b.kind or not b.locator for b in ref.leaves)):
            raise ValueError("invalid or oversized reference")
        if ref.rejection is None:
            if not ref.text or not ref.leaves:
                raise ValueError("positive reference needs text and blocks")
        elif not ref.rejection or ref.text or ref.leaves or ref.cid:
            raise ValueError("invalid rejection annotation")
        ids.add(ref.key)
        for identity in (("group", ref.group), ("bytes", ref.source.source_sha256),
                         ("source", ref.source.project_id, ref.source.source_id)):
            if splits.setdefault(identity, ref.split) != ref.split:
                raise ValueError("reference crosses splits")


def load(ref, resolve, read):
    """Callbacks are trusted local project adapters. Resolve before reading bytes."""
    try:
        current = resolve(ref.key)
        if current is None:
            return None, "missing"
        if current != ref.source:
            return None, "stale"
        if (current.status is not SourceStatus.ACCEPTED or not current.license
                or not current.document_id or current.scope is not None
                or not any(p.purpose is PermissionPurpose.EVALUATION
                           and p.status is PermissionStatus.ALLOWED and p.scope is None
                           for p in current.permissions)):
            return None, "denied"
        raw = read(ref.key)
        if raw is None:
            return None, "missing"
        if type(raw) is not bytes or len(raw) > MAX_BYTES:
            return None, "invalid"
        if sha256_bytes(raw) != current.source_sha256:
            return None, "hash_mismatch"
        return Source(current, raw), None
    except Exception:
        return None, "unavailable"


def manifest_digest(version, refs):
    return digest([version, [{**asdict(r), "source": r.source.to_dict()} for r in refs]])
