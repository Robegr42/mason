"""Verified local CAI-21 package reader and an offline post-training mock run."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterator

from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes

from ..core.diagnostics import Diagnostic
from ..core.fields import require_hash, require_id, require_token
from ..persistence.errors import PersistenceError
from ..persistence.runs import RunCreate, RunOutputRef, RunStatus
from .export import _compile, read_package
from .format import read_record, write_record


_KINDS = frozenset({"sft", "preferences"})
_DEFAULT_MAX_BYTES = 32 * 1024 * 1024
_DEFAULT_MAX_LINES = 100_000


def _export_run(store, project_id: str, dataset_id: str, run_id: str):
    run = store.get_run(project_id, run_id)
    if (
        run.kind != "training-export"
        or run.status is not RunStatus.COMPLETED
        or len(run.outputs) != 1
        or run.outputs[0].artifact_type != "training-package"
        or run.outputs[0].artifact_id != dataset_id
    ):
        raise PersistenceError("REFERENCE_MISMATCH", "completed CAI-21 export run required")
    return run


class TrainingArtifactReader:
    """Expose records only after package, run and live permissions are verified."""

    def __init__(
        self,
        store,
        *,
        project_id: str,
        dataset_id: str,
        actor_id: str,
        export_run_id: str,
        package_path: str | Path,
        max_total_bytes: int = _DEFAULT_MAX_BYTES,
        max_lines: int = _DEFAULT_MAX_LINES,
    ) -> None:
        for name, value in (("project_id", project_id), ("dataset_id", dataset_id),
                            ("actor_id", actor_id), ("export_run_id", export_run_id)):
            require_id(value, name)
        if type(max_total_bytes) is not int or max_total_bytes < 1:
            raise ValueError("max_total_bytes must be positive")
        if type(max_lines) is not int or max_lines < 1:
            raise ValueError("max_lines must be positive")
        export_run = _export_run(store, project_id, dataset_id, export_run_id)
        with store._read_transaction() as connection:
            policy = store._gov_policy(connection, project_id)
            if export_run.policy_sha256 != policy.digest_sha256:
                raise PersistenceError("REFERENCE_MISMATCH", "export policy has changed")
            current = _compile(
                store, connection, project_id, dataset_id, actor_id,
                permission_action="consume_training",
            )
        digest = sha256_bytes(current["manifest.json"])
        if export_run.outputs[0].digest_sha256 != digest:
            raise PersistenceError("REFERENCE_MISMATCH", "export package is no longer authorized")
        manifest, records, provenance = read_package(
            package_path,
            expected_manifest_digest=digest,
            max_total_bytes=max_total_bytes,
            max_lines=max_lines,
        )
        dataset = manifest["dataset"]
        if (
            dataset["project_id"] != project_id
            or dataset["dataset_id"] != dataset_id
            or dataset["status"] != "validated"
            or dataset["config"]["split"] != "train"
            or dataset["config"]["compatible_with_mason"] is not False
        ):
            raise PersistenceError("REFERENCE_MISMATCH", "training package identity or split differs")
        self.project_id = project_id
        self.dataset_id = dataset_id
        self.export_run_id = export_run_id
        self.manifest_digest = digest
        self.policy_digest = policy.digest_sha256
        self._manifest_bytes = canonical_json_bytes(manifest)
        self._lines = {
            kind: tuple(write_record(record, kind=kind) for record in records[kind])
            for kind in _KINDS
        }
        self._provenance_count = len(provenance)

    @property
    def manifest(self) -> dict[str, object]:
        return parse_json_object(self._manifest_bytes)

    @property
    def provenance_count(self) -> int:
        return self._provenance_count

    def iter_records(self, kind: str) -> Iterator[dict[str, object]]:
        if kind not in _KINDS:
            raise ValueError("unsupported training record kind")
        for line in self._lines[kind]:
            yield read_record(line, kind=kind)


@dataclass(frozen=True, slots=True)
class MockTrainingResult:
    """A deterministic consumption receipt, never a trained model or EvalRun."""

    project_id: str
    dataset_id: str
    package_digest: str
    base_model_id: str
    base_model_revision: str
    seed: int
    kinds: tuple[str, ...]
    counts: tuple[int, ...]
    record_digest: str

    def __post_init__(self) -> None:
        require_id(self.project_id, "project_id")
        require_id(self.dataset_id, "dataset_id")
        require_hash(self.package_digest, "package_digest")
        require_token(self.base_model_id, "base_model_id")
        require_token(self.base_model_revision, "base_model_revision")
        require_hash(self.record_digest, "record_digest")
        if type(self.seed) is not int or not self.kinds or len(set(self.kinds)) != len(self.kinds):
            raise ValueError("invalid mock training selection")
        if any(kind not in _KINDS for kind in self.kinds):
            raise ValueError("invalid mock training kind")
        if len(self.counts) != len(self.kinds) or any(type(count) is not int or count < 0 for count in self.counts):
            raise ValueError("invalid mock training counts")

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": "post_training_mock_result",
            "schema_version": "1.0",
            "project_id": self.project_id,
            "dataset_id": self.dataset_id,
            "package_digest": self.package_digest,
            "base_model_id": self.base_model_id,
            "base_model_revision": self.base_model_revision,
            "seed": self.seed,
            "kinds": list(self.kinds),
            "counts": list(self.counts),
            "record_digest": self.record_digest,
            "mock_only": True,
        }

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())


@dataclass(frozen=True, slots=True)
class PostTrainingRunRef:
    """Immutable, inspectable configuration and lineage for a completed mock run."""

    canonical: bytes

    def __post_init__(self) -> None:
        if type(self.canonical) is not bytes:
            raise ValueError("canonical bytes required")
        data = parse_json_object(self.canonical)
        fields = {
            "record_type", "schema_version", "project_id", "run_id", "export_run_id",
            "dataset_id", "dataset_digest", "release_id", "release_digest",
            "package_digest", "policy_digest", "input_digest", "config_digest",
            "result_digest", "base_model_id", "base_model_revision", "seed",
            "kinds", "software_commit", "software_version", "max_total_bytes", "max_lines",
        }
        if (
            set(data) != fields
            or canonical_json_bytes(data) != self.canonical
            or data["record_type"] != "post_training_run_ref"
            or data["schema_version"] != "1.0"
            or data["software_version"] != "cai-22-v1"
        ):
            raise ValueError("invalid post-training run reference")
        for name in ("project_id", "run_id", "export_run_id", "dataset_id", "release_id"):
            require_id(data[name], name)
        for name in ("dataset_digest", "release_digest", "package_digest", "policy_digest",
                     "input_digest", "config_digest", "result_digest"):
            require_hash(data[name], name)
        for name in ("base_model_id", "base_model_revision"):
            require_token(data[name], name)
        if data["software_commit"] is not None:
            require_token(data["software_commit"], "software_commit")
        kinds = data["kinds"]
        if (
            type(kinds) is not list or not kinds or len(set(kinds)) != len(kinds)
            or any(kind not in _KINDS for kind in kinds)
            or type(data["seed"]) is not int
            or type(data["max_total_bytes"]) is not int or data["max_total_bytes"] < 1
            or type(data["max_lines"]) is not int or data["max_lines"] < 1
        ):
            raise ValueError("invalid post-training configuration")

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> PostTrainingRunRef:
        return cls(canonical_json_bytes(data))

    def to_dict(self) -> dict[str, object]:
        return parse_json_object(self.canonical)

    @property
    def digest_sha256(self) -> str:
        return sha256_bytes(self.canonical)


def get_post_training_ref(store, *, project_id: str, run_id: str) -> PostTrainingRunRef:
    require_id(project_id, "project_id")
    require_id(run_id, "run_id")
    run = store.get_run(project_id, run_id)
    if run.kind != "post-training-mock" or run.status is not RunStatus.COMPLETED:
        raise PersistenceError("REFERENCE_MISMATCH", "completed post-training mock run required")
    with store._read_transaction() as connection:
        row = connection.execute(
            "SELECT artifact_type, canonical_json, digest_sha256 FROM training_artifacts "
            "WHERE project_id=? AND artifact_id=?", (project_id, run_id),
        ).fetchone()
        if row is None or row["artifact_type"] != "post_training_run_ref":
            raise PersistenceError("CORRUPT_RECORD", "post-training reference is missing")
        raw = bytes(row["canonical_json"])
        if sha256_bytes(raw) != row["digest_sha256"]:
            raise PersistenceError("CORRUPT_RECORD", "post-training reference digest mismatch")
        try:
            reference = PostTrainingRunRef(raw)
        except Exception as exc:
            raise PersistenceError("CORRUPT_RECORD", "invalid post-training reference") from exc
    data = reference.to_dict()
    if (
        data["project_id"] != project_id or data["run_id"] != run_id
        or data["input_digest"] != run.input_sha256
        or data["config_digest"] != run.config_sha256
        or data["policy_digest"] != run.policy_sha256
        or data["export_run_id"] != run.parent_run_id
        or len(run.outputs) != 2
        or run.outputs[0].artifact_type != "mock-training-result"
        or run.outputs[0].digest_sha256 != data["result_digest"]
        or run.outputs[1].artifact_type != "post_training_run_ref"
        or run.outputs[1].artifact_id != run_id
        or run.outputs[1].digest_sha256 != reference.digest_sha256
    ):
        raise PersistenceError("CORRUPT_RECORD", "post-training run reference differs")
    return reference


class MockTrainer:
    """Count verified records without weights, optimization or model imports."""

    def consume(
        self, reader: TrainingArtifactReader, *, kinds: tuple[str, ...],
        base_model_id: str, base_model_revision: str, seed: int,
    ) -> MockTrainingResult:
        if type(kinds) is not tuple or not kinds or len(set(kinds)) != len(kinds) or any(kind not in _KINDS for kind in kinds):
            raise ValueError("select unique sft/preferences kinds")
        digests: list[str] = []
        counts: list[int] = []
        for kind in kinds:
            rows = tuple(reader.iter_records(kind))
            counts.append(len(rows))
            digests.extend(sha256_bytes(write_record(record, kind=kind)) for record in rows)
        if not any(counts):
            raise ValueError("selected training shards are empty")
        return MockTrainingResult(
            project_id=reader.project_id,
            dataset_id=reader.dataset_id,
            package_digest=reader.manifest_digest,
            base_model_id=base_model_id,
            base_model_revision=base_model_revision,
            seed=seed,
            kinds=kinds,
            counts=tuple(counts),
            record_digest=canonical_sha256(digests),
        )


def run_mock_post_training(
    store,
    *,
    project_id: str,
    dataset_id: str,
    actor_id: str,
    export_run_id: str,
    package_path: str | Path,
    run_id: str,
    base_model_id: str,
    base_model_revision: str,
    seed: int,
    expected_revision: int,
    kinds: tuple[str, ...] = ("sft", "preferences"),
    software_commit: str | None = None,
    max_total_bytes: int = _DEFAULT_MAX_BYTES,
    max_lines: int = _DEFAULT_MAX_LINES,
):
    """Record a child mock run; final authorization and completion share a transaction."""
    require_id(run_id, "run_id")
    require_token(base_model_id, "base_model_id")
    require_token(base_model_revision, "base_model_revision")
    if type(seed) is not int or type(expected_revision) is not int:
        raise ValueError("seed and expected_revision must be integers")
    state = store.get_state(project_id)
    if state.revision != expected_revision:
        raise PersistenceError("STALE_REVISION", "project changed")
    reader = TrainingArtifactReader(
        store, project_id=project_id, dataset_id=dataset_id, actor_id=actor_id,
        export_run_id=export_run_id, package_path=package_path,
        max_total_bytes=max_total_bytes, max_lines=max_lines,
    )
    result = MockTrainer().consume(
        reader, kinds=kinds, base_model_id=base_model_id,
        base_model_revision=base_model_revision, seed=seed,
    )
    config_digest = canonical_sha256({
        "schema_version": "1.0", "consumer": "mock", "kinds": list(kinds),
        "base_model_id": base_model_id, "base_model_revision": base_model_revision,
        "seed": seed, "software_commit": software_commit,
        "max_total_bytes": max_total_bytes, "max_lines": max_lines,
    })
    input_digest = canonical_sha256({
        "dataset_id": dataset_id, "package_digest": reader.manifest_digest,
        "record_digest": result.record_digest,
    })
    dataset = reader.manifest["dataset"]
    reference = PostTrainingRunRef.from_dict({
        "record_type": "post_training_run_ref", "schema_version": "1.0",
        "project_id": project_id, "run_id": run_id, "export_run_id": export_run_id,
        "dataset_id": dataset_id, "dataset_digest": reader.manifest["dataset_digest"],
        "release_id": dataset["release_id"], "release_digest": dataset["release_digest"],
        "package_digest": reader.manifest_digest, "policy_digest": reader.policy_digest,
        "input_digest": input_digest, "config_digest": config_digest,
        "result_digest": result.digest_sha256, "base_model_id": base_model_id,
        "base_model_revision": base_model_revision, "seed": seed, "kinds": list(kinds),
        "software_commit": software_commit, "software_version": "cai-22-v1",
        "max_total_bytes": max_total_bytes, "max_lines": max_lines,
    })
    try:
        existing = store.get_run(project_id, run_id)
    except PersistenceError as exc:
        if exc.code != "RUN_NOT_FOUND":
            raise
        existing = None
    if existing is not None:
        if (
            existing.kind == "post-training-mock"
            and existing.status is RunStatus.COMPLETED
            and existing.parent_run_id == export_run_id
            and existing.input_sha256 == input_digest
            and existing.config_sha256 == config_digest
            and existing.policy_sha256 == reader.policy_digest
            and len(existing.outputs) == 2
            and existing.outputs[0].artifact_type == "mock-training-result"
            and existing.outputs[0].digest_sha256 == result.digest_sha256
            and existing.outputs[1].artifact_type == "post_training_run_ref"
            and existing.outputs[1].digest_sha256 == reference.digest_sha256
        ):
            if get_post_training_ref(store, project_id=project_id, run_id=run_id) != reference:
                raise PersistenceError("CORRUPT_RECORD", "post-training reference differs")
            return result, existing
        raise PersistenceError("RUN_INPUT_MISMATCH", "mock run differs or is incomplete")
    pending = store.create_run(RunCreate(
        project_id=project_id, run_id=run_id, kind="post-training-mock",
        input_sha256=input_digest, config_sha256=config_digest,
        policy_sha256=reader.policy_digest, parent_run_id=export_run_id,
        software_commit=software_commit, software_version="cai-22-v1",
        provider_id="mock-trainer", model_id=base_model_id, seed=seed,
    ))
    running = store.update_run(project_id, run_id, expected_version=pending.version, status=RunStatus.RUNNING)
    try:
        with store._transaction() as connection:
            project = store._require_project_row(connection, project_id)
            store._validate_expected(connection, project, expected_revision, None)
            policy = store._gov_policy(connection, project_id)
            if policy.digest_sha256 != reader.policy_digest:
                raise PersistenceError("REFERENCE_MISMATCH", "training policy changed during consumption")
            files = _compile(
                store, connection, project_id, dataset_id, actor_id,
                permission_action="consume_training",
            )
            if sha256_bytes(files["manifest.json"]) != reader.manifest_digest:
                raise PersistenceError("REFERENCE_MISMATCH", "training inputs changed during consumption")
            row = store._run_row(connection, project_id, run_id)
            record = store._decode_run_row(row, project_id=project_id, run_id=run_id)
            if record.version != running.version or record.status is not RunStatus.RUNNING:
                raise PersistenceError("RUN_STALE_REVISION", "mock run changed")
            connection.execute(
                "INSERT INTO training_artifacts VALUES(?,?,?,?,?)",
                (project_id, run_id, "post_training_run_ref", reference.canonical, reference.digest_sha256),
            )
            store._gov_bump(connection, project)
            completed = replace(
                record, status=RunStatus.COMPLETED, version=record.version + 1,
                updated_at=store._clock(), outputs=(
                    RunOutputRef(
                        artifact_type="mock-training-result", artifact_id=run_id,
                        digest_sha256=result.digest_sha256,
                    ),
                    RunOutputRef(
                        artifact_type="post_training_run_ref", artifact_id=run_id,
                        digest_sha256=reference.digest_sha256,
                    ),
                ),
            )
            store._write_run_update(connection, record, completed)
        return result, completed
    except BaseException as exc:
        diagnostic = Diagnostic(
            code="POST_TRAINING_CONSUMPTION_FAILED",
            message=f"Mock consumption failed: {type(exc).__name__}",
            target_type="run", target_id=run_id,
        )
        try:
            store.update_run(
                project_id, run_id, expected_version=running.version,
                status=RunStatus.FAILED, diagnostics=(diagnostic,),
            )
        except PersistenceError:
            pass
        raise
