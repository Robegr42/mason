"""Bind an externally trained local checkpoint to a reviewed export and CAI-19."""
from __future__ import annotations

import hashlib
from pathlib import Path

from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_id
from ..inference.ports import LocalTransformersTargetModel
from ..persistence.errors import PersistenceError
from .bridge import TrainingArtifactReader


def checkpoint_digest(directory: Path) -> str:
    """Hash relative paths and file contents without loading weights into RAM."""
    if not directory.is_dir():
        raise ValueError("expected a local model directory")
    files = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError("model must contain only local regular files")
        if path.is_file():
            with path.open("rb") as stream:
                files[path.relative_to(directory).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    if "config.json" not in files or not any(name.endswith(".safetensors") for name in files):
        raise ValueError("expected a merged Transformers checkpoint with safetensors")
    return canonical_sha256(files)


class AdaptedTarget(LocalTransformersTargetModel):
    """The external trainer supplies the export digest and its own run identifier."""

    def __init__(self, store, *, project_id, actor_id, dataset_id, export_run_id,
                 package_path, manifest_digest, model_path, model_id, trainer_run_id):
        require_id(trainer_run_id, "trainer_run_id")
        self._source = dict(project_id=project_id, actor_id=actor_id, dataset_id=dataset_id,
                            export_run_id=export_run_id, package_path=Path(package_path).resolve(strict=True))
        reader = TrainingArtifactReader(store, **self._source)
        if manifest_digest != reader.manifest_digest:
            raise PersistenceError("REFERENCE_MISMATCH", "trainer used a different package")
        self._path = Path(model_path).resolve(strict=True)
        self._trainer_run_id = trainer_run_id
        self._manifest = manifest_digest
        super().__init__(model_path=str(self._path), model_id=model_id,
                         provider_id="adapted-local", model_revision=checkpoint_digest(self._path))

    @property
    def binding(self):
        return dict(export_run_id=self._source["export_run_id"], dataset_id=self._source["dataset_id"],
                    trainer_run_id=self._trainer_run_id, manifest_sha256=self._manifest,
                    checkpoint_sha256=self.descriptor.model_revision, model_id=self.descriptor.model_id)

    def verify(self, store, project_id, config):
        if (self._source["project_id"] != project_id or self._source["actor_id"] != config.actor_id
                or config.versions.get("post_training") != self.binding):
            raise PersistenceError("REFERENCE_MISMATCH", "post-training protocol binding differs")
        reader = TrainingArtifactReader(store, **self._source)
        dataset = reader.manifest["dataset"]
        if (reader.manifest_digest != self._manifest or dataset["release_id"] != config.release_id
                or dataset["release_digest"] != config.release_digest
                or checkpoint_digest(self._path) != self.descriptor.model_revision):
            raise PersistenceError("REFERENCE_MISMATCH", "training inputs or model changed")
