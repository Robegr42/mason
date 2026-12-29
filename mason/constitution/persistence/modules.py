"""SQLite mixin for immutable CAI-24 module artifacts."""
from __future__ import annotations

import sqlite3

from mason.contracts.canonical import canonical_json_bytes, parse_json_object, sha256_bytes

from .errors import PersistenceError, PersistenceErrorCode


def _models():
    from ..modules.models import (
        CompositionDraftLink, CompositionPolicy, CompositionRule, CompositionView,
        LanguageVariant, ModuleEvaluationProtocol, ModuleEvaluationReport, ModuleManifest,
    )
    return {
        "module_manifest": (ModuleManifest, "manifest_id"),
        "composition_policy": (CompositionPolicy, "policy_id"),
        "composition_rule": (CompositionRule, "rule_id"),
        "composition_view": (CompositionView, "view_id"),
        "composition_draft_link": (CompositionDraftLink, "link_id"),
        "language_variant": (LanguageVariant, "variant_id"),
        "module_evaluation_protocol": (ModuleEvaluationProtocol, "protocol_id"),
        "module_evaluation_report": (ModuleEvaluationReport, "report_id"),
    }


class ModuleStoreMixin:
    def _module_sequence(self, connection: sqlite3.Connection, project_id: str) -> int:
        return int(connection.execute(
            "SELECT COALESCE(MAX(sequence),0)+1 FROM module_artifacts WHERE project_id=?",
            (project_id,),
        ).fetchone()[0])

    def _serialize_module_artifact(self, artifact_type: str, artifact_id: str, artifact: object,
                                   project_id: str) -> tuple[bytes, str]:
        mapping = _models()
        if artifact_type not in mapping:
            raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, "unknown module artifact type")
        cls, id_attr = mapping[artifact_type]
        if not isinstance(artifact, cls):
            raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, f"expected {cls.__name__}")
        data = artifact.to_dict()
        if data.get("record_type") != artifact_type:
            raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, "module artifact record_type mismatch")
        if artifact_type != "module_evaluation_report":
            if getattr(artifact, "project_id", None) != project_id:
                raise PersistenceError(PersistenceErrorCode.PROJECT_MISMATCH, "module artifact belongs to another project")
            if getattr(artifact, id_attr) != artifact_id:
                raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, "module artifact identity mismatch")
        raw = canonical_json_bytes(data)
        return raw, sha256_bytes(raw)

    def _insert_module_artifact(
        self,
        connection: sqlite3.Connection,
        project_id: str,
        artifact_type: str,
        artifact_id: str,
        artifact: object,
        *,
        subject_id: str | None = None,
    ) -> tuple[bytes, str]:
        raw, digest = self._serialize_module_artifact(artifact_type, artifact_id, artifact, project_id)
        sequence = self._module_sequence(connection, project_id)
        try:
            connection.execute(
                "INSERT INTO module_artifacts(project_id,artifact_type,artifact_id,subject_id,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?,?)",
                (project_id, artifact_type, artifact_id, subject_id, sequence, raw, digest),
            )
        except sqlite3.IntegrityError as exc:
            raise PersistenceError(
                PersistenceErrorCode.DUPLICATE_ENTITY,
                f"{artifact_type} {artifact_id!r} already exists",
            ) from exc
        return raw, digest

    def _decode_module_row(self, connection: sqlite3.Connection, project_id: str,
                           artifact_type: str, row: sqlite3.Row):
        mapping = _models()
        if artifact_type not in mapping:
            raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, "unknown module artifact type")
        cls, id_attr = mapping[artifact_type]
        raw = bytes(row["canonical_json"])
        if sha256_bytes(raw) != row["digest_sha256"]:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{artifact_type} digest mismatch")
        try:
            data = parse_json_object(raw)
            if canonical_json_bytes(data) != raw:
                raise ValueError("noncanonical module artifact")
            artifact = cls.from_dict(data)
            if artifact.to_dict() != data or canonical_json_bytes(artifact.to_dict()) != raw:
                raise ValueError("module artifact canonical round-trip mismatch")
        except (ValueError, TypeError, KeyError) as exc:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{artifact_type} cannot be decoded") from exc
        if data.get("record_type") != artifact_type or data.get("project_id") != project_id:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{artifact_type} identity mismatch")
        if data.get("record_type") != "module_evaluation_report" and data.get(id_attr) != row["artifact_id"]:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{artifact_type} artifact id mismatch")
        if artifact_type == "module_evaluation_report" and data.get("report_id") != row["artifact_id"]:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, "module_evaluation_report id mismatch")
        return artifact

    def _module_get_connection(self, connection: sqlite3.Connection, project_id: str,
                               artifact_type: str, artifact_id: str):
        self._require_project_row(connection, project_id)
        row = connection.execute(
            "SELECT * FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
            (project_id, artifact_type, artifact_id),
        ).fetchone()
        if row is None:
            raise PersistenceError(
                PersistenceErrorCode.ENTITY_NOT_FOUND,
                f"{artifact_type} {artifact_id!r} was not found",
            )
        return self._decode_module_row(connection, project_id, artifact_type, row)

    def get_module_artifact(self, project_id: str, artifact_type: str, artifact_id: str):
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            row = connection.execute(
                "SELECT * FROM module_artifacts WHERE project_id=? AND artifact_type=? AND artifact_id=?",
                (project_id, artifact_type, artifact_id),
            ).fetchone()
            if row is None:
                raise PersistenceError(
                    PersistenceErrorCode.ENTITY_NOT_FOUND,
                    f"{artifact_type} {artifact_id!r} was not found",
                )
            return self._decode_module_row(connection, project_id, artifact_type, row)

    def list_module_artifacts(self, project_id: str, *, artifact_type: str | None = None,
                              subject_id: str | None = None):
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            sql = "SELECT * FROM module_artifacts WHERE project_id=?"
            params: list[object] = [project_id]
            if artifact_type is not None:
                sql += " AND artifact_type=?"
                params.append(artifact_type)
            if subject_id is not None:
                sql += " AND subject_id=?"
                params.append(subject_id)
            sql += " ORDER BY sequence ASC"
            rows = connection.execute(sql, params).fetchall()
            return tuple(self._decode_module_row(connection, project_id, row["artifact_type"], row) for row in rows)

    def _module_find_subject_connection(self, connection: sqlite3.Connection, project_id: str,
                                        artifact_type: str, subject_id: str):
        self._require_project_row(connection, project_id)
        rows = connection.execute(
            "SELECT * FROM module_artifacts WHERE project_id=? AND artifact_type=? AND subject_id=? ORDER BY sequence ASC",
            (project_id, artifact_type, subject_id),
        ).fetchall()
        return tuple(self._decode_module_row(connection, project_id, artifact_type, row) for row in rows)

    def _module_target(self, connection: sqlite3.Connection, project_id: str,
                       target_type: str, target_id: str):
        artifact = self._module_get_connection(connection, project_id, target_type, target_id)
        from mason.contracts.canonical import canonical_sha256
        return artifact, canonical_sha256(artifact.to_dict()), None

    def _module_draft_link(self, connection: sqlite3.Connection, project_id: str, draft_id: str):
        from ..modules.models import CompositionDraftLink
        self._require_project_row(connection, project_id)
        row = connection.execute(
            "SELECT * FROM module_artifacts WHERE project_id=? AND artifact_type='composition_draft_link' AND subject_id=? ORDER BY sequence DESC LIMIT 1",
            (project_id, draft_id),
        ).fetchone()
        if row is None:
            return None
        artifact = self._decode_module_row(connection, project_id, "composition_draft_link", row)
        if not isinstance(artifact, CompositionDraftLink) or artifact.draft_id != draft_id:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, "invalid draft composition link")
        return artifact


__all__ = ["ModuleStoreMixin"]
