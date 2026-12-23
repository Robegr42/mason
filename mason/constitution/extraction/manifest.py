"""Manifiesto local y canónico de cobertura de extracción explícita."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from mason.contracts import canonical_json_bytes, canonical_sha256, parse_json_object

from ..core.fields import require_hash, require_id

OutcomeStatus = Literal["processed", "omitted", "failed"]


@dataclass(frozen=True, kw_only=True, slots=True)
class BlockOutcome:
    block_id: str
    status: OutcomeStatus
    reason: str | None = None
    span_id: str | None = None
    candidate_ids: tuple[str, ...] = ()
    provider_run_id: str | None = None

    def __post_init__(self) -> None:
        require_id(self.block_id, "block_id")
        if self.status not in ("processed", "omitted", "failed"):
            raise ValueError("invalid block outcome status")
        for value in (self.span_id, self.provider_run_id, *self.candidate_ids):
            if value is not None:
                require_id(value, "outcome reference")
        if self.reason is not None and (type(self.reason) is not str or not self.reason or len(self.reason) > 64):
            raise ValueError("invalid outcome reason")

    def to_dict(self) -> dict[str, object]:
        return {
            "block_id": self.block_id,
            "status": self.status,
            "reason": self.reason,
            "span_id": self.span_id,
            "candidate_ids": list(self.candidate_ids),
            "provider_run_id": self.provider_run_id,
        }

    @classmethod
    def from_dict(cls, value: object) -> BlockOutcome:
        if type(value) is not dict or set(value) != {
            "block_id", "status", "reason", "span_id", "candidate_ids", "provider_run_id"
        }:
            raise ValueError("invalid block outcome fields")
        if type(value["candidate_ids"]) is not list:
            raise ValueError("invalid candidate IDs")
        return cls(
            block_id=value["block_id"], status=value["status"],
            reason=value["reason"], span_id=value["span_id"],
            candidate_ids=tuple(value["candidate_ids"]),
            provider_run_id=value["provider_run_id"],
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ExtractionManifest:
    project_id: str
    run_id: str
    source_id: str
    source_revision: str
    document_revision_id: str
    input_sha256: str
    config_sha256: str
    policy_sha256: str
    outcomes: tuple[BlockOutcome, ...]
    prior_candidate_ids: tuple[str, ...] = ()
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        for name in ("project_id", "run_id", "source_id", "source_revision", "document_revision_id"):
            require_id(getattr(self, name), name)
        for name in ("input_sha256", "config_sha256", "policy_sha256"):
            require_hash(getattr(self, name), name)
        if self.schema_version != "1.0" or type(self.outcomes) is not tuple:
            raise ValueError("invalid extraction manifest version or outcomes")
        if any(not isinstance(item, BlockOutcome) for item in self.outcomes):
            raise ValueError("invalid extraction outcome")
        if type(self.prior_candidate_ids) is not tuple:
            raise ValueError("invalid prior candidate IDs")
        for candidate_id in self.prior_candidate_ids:
            require_id(candidate_id, "prior_candidate_id")
        if len(self.prior_candidate_ids) != len(set(self.prior_candidate_ids)):
            raise ValueError("duplicate prior candidate ID")
        ids = [item.block_id for item in self.outcomes]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate block outcome")

    @property
    def complete(self) -> bool:
        return bool(self.outcomes) and all(item.status == "processed" for item in self.outcomes)

    @property
    def counts(self) -> dict[str, int]:
        processed = sum(item.status == "processed" for item in self.outcomes)
        failed = sum(item.status == "failed" for item in self.outcomes)
        pending = sum(item.reason == "PENDING" for item in self.outcomes)
        return {
            "sources": 1,
            "blocks": len(self.outcomes),
            "eligible": processed + failed + pending,
            "processed": processed,
            "omitted": sum(item.status == "omitted" and item.reason != "PENDING" for item in self.outcomes),
            "failed": failed,
            "pending": pending,
            "spans": sum(item.span_id is not None and item.status == "processed" for item in self.outcomes),
            "candidates": sum(len(item.candidate_ids) for item in self.outcomes),
        }

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": "extraction_manifest", "schema_version": self.schema_version,
            "project_id": self.project_id, "run_id": self.run_id,
            "source_id": self.source_id, "source_revision": self.source_revision,
            "document_revision_id": self.document_revision_id,
            "input_sha256": self.input_sha256, "config_sha256": self.config_sha256,
            "policy_sha256": self.policy_sha256,
            "outcomes": [item.to_dict() for item in self.outcomes],
            "prior_candidate_ids": list(self.prior_candidate_ids),
            "complete": self.complete, "counts": self.counts,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, value: object) -> ExtractionManifest:
        expected = {
            "record_type", "schema_version", "project_id", "run_id", "source_id",
            "source_revision", "document_revision_id", "input_sha256", "config_sha256",
            "policy_sha256", "outcomes", "prior_candidate_ids", "complete", "counts",
        }
        if type(value) is not dict or set(value) != expected or value["record_type"] != "extraction_manifest":
            raise ValueError("invalid extraction manifest fields")
        if type(value["outcomes"]) is not list:
            raise ValueError("invalid manifest outcomes")
        if type(value["prior_candidate_ids"]) is not list:
            raise ValueError("invalid prior candidate IDs")
        result = cls(
            project_id=value["project_id"], run_id=value["run_id"],
            source_id=value["source_id"], source_revision=value["source_revision"],
            document_revision_id=value["document_revision_id"],
            input_sha256=value["input_sha256"], config_sha256=value["config_sha256"],
            policy_sha256=value["policy_sha256"],
            outcomes=tuple(BlockOutcome.from_dict(item) for item in value["outcomes"]),
            prior_candidate_ids=tuple(value["prior_candidate_ids"]),
            schema_version=value["schema_version"],
        )
        counts = value["counts"]
        if (type(value["complete"]) is not bool or type(counts) is not dict
                or set(counts) != set(result.counts)
                or any(type(number) is not int for number in counts.values())
                or value["complete"] is not result.complete or counts != result.counts):
            raise ValueError("manifest coverage totals do not match outcomes")
        return result


def manifest_path(directory: str | Path, project_id: str, run_id: str) -> Path:
    require_id(project_id, "project_id")
    require_id(run_id, "run_id")
    return Path(directory) / f"{project_id}--{run_id}.json"


def save_manifest(directory: str | Path, manifest: ExtractionManifest) -> Path:
    """Write atomically; no success is announced until the file is durable."""
    path = manifest_path(directory, manifest.project_id, manifest.run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = canonical_json_bytes(manifest.to_dict())
    name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".extraction-", delete=False) as stream:
            name = stream.name
            os.chmod(name, 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if name is not None and os.path.exists(name):
            os.unlink(name)
    return path


def load_manifest(directory: str | Path, project_id: str, run_id: str) -> ExtractionManifest:
    raw = manifest_path(directory, project_id, run_id).read_bytes()
    manifest = ExtractionManifest.from_dict(parse_json_object(raw))
    if manifest.project_id != project_id or manifest.run_id != run_id:
        raise ValueError("manifest identity differs from requested run")
    if raw != canonical_json_bytes(manifest.to_dict()):
        raise ValueError("manifest is not canonical JSON")
    return manifest
