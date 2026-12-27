"""Almacén local de snapshots DocumentIR versionados."""
from .store import SnapshotRef, SnapshotStore, SNAPSHOT_REF_SCHEMA_VERSION

__all__ = ["SnapshotRef", "SnapshotStore", "SNAPSHOT_REF_SCHEMA_VERSION"]
