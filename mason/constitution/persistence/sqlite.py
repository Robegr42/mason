"""Adaptador SQLite de biblioteca estándar para CAI-02."""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from mason.contracts.canonical import (
    canonical_json_bytes,
    canonical_sha256,
    parse_json_object,
    sha256_bytes,
)
from mason.contracts.errors import ContractError
from mason.contracts.models import DocumentRevision, EvidenceSpan, SourceRecord

from ..core.diagnostics import DiagnosticSeverity, ValidationError
from ..core.models import (
    Candidate,
    ConflictRecord,
    ConstitutionDraft,
    ConstitutionProject,
    PrincipleIdentity,
    PrincipleRevision,
    Relation,
    ReviewDecision,
)
from ..core.serialization import load_from_json, to_canonical_bytes
from ..core.validation import (
    ConstitutionSnapshot,
    validate_candidate_transition,
    validate_conflict_transition,
    validate_draft_transition,
    validate_snapshot,
)
from .errors import PersistenceError, PersistenceErrorCode
from .migrations import apply_migrations
from .ports import EntityBatch, ProjectEvent, RepositoryState
from .runs import (
    RUN_STATUS_TRANSITIONS,
    RunCreate,
    RunOutputRef,
    RunRecord,
    RunStatus,
    RunUsage,
    load_run_from_json,
    run_to_canonical_bytes,
    run_digest,
)

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, kw_only=True, slots=True)
class _EntitySpec:
    append_attr: str
    replace_attr: str | None
    table: str
    cls: type[object]
    entity_type: str
    key_columns: tuple[str, ...]
    key_attrs: tuple[str, ...]
    immutable: bool
    in_snapshot: bool


_SPECS: tuple[_EntitySpec, ...] = (
    _EntitySpec(
        append_attr="sources",
        replace_attr=None,
        table="sources",
        cls=SourceRecord,
        entity_type="source_record",
        key_columns=("source_id", "source_revision"),
        key_attrs=("source_id", "source_revision"),
        immutable=True,
        in_snapshot=False,
    ),
    _EntitySpec(
        append_attr="document_revisions",
        replace_attr=None,
        table="document_revisions",
        cls=DocumentRevision,
        entity_type="document_revision",
        key_columns=("document_id", "revision_id"),
        key_attrs=("document_id", "revision_id"),
        immutable=True,
        in_snapshot=False,
    ),
    _EntitySpec(
        append_attr="evidence_spans",
        replace_attr=None,
        table="evidence_spans",
        cls=EvidenceSpan,
        entity_type="evidence_span",
        key_columns=("span_id",),
        key_attrs=("span_id",),
        immutable=True,
        in_snapshot=False,
    ),
    _EntitySpec(
        append_attr="principles",
        replace_attr="replace_principles",
        table="principle_identities",
        cls=PrincipleIdentity,
        entity_type="principle_identity",
        key_columns=("principle_id",),
        key_attrs=("principle_id",),
        immutable=False,
        in_snapshot=True,
    ),
    _EntitySpec(
        append_attr="candidates",
        replace_attr="replace_candidates",
        table="candidates",
        cls=Candidate,
        entity_type="candidate",
        key_columns=("candidate_id",),
        key_attrs=("candidate_id",),
        immutable=False,
        in_snapshot=True,
    ),
    _EntitySpec(
        append_attr="revisions",
        replace_attr=None,
        table="principle_revisions",
        cls=PrincipleRevision,
        entity_type="principle_revision",
        key_columns=("revision_id",),
        key_attrs=("revision_id",),
        immutable=True,
        in_snapshot=True,
    ),
    _EntitySpec(
        append_attr="relations",
        replace_attr="replace_relations",
        table="relations",
        cls=Relation,
        entity_type="relation",
        key_columns=("relation_id",),
        key_attrs=("relation_id",),
        immutable=False,
        in_snapshot=True,
    ),
    _EntitySpec(
        append_attr="conflicts",
        replace_attr="replace_conflicts",
        table="conflicts",
        cls=ConflictRecord,
        entity_type="conflict_record",
        key_columns=("conflict_id",),
        key_attrs=("conflict_id",),
        immutable=False,
        in_snapshot=True,
    ),
    _EntitySpec(
        append_attr="decisions",
        replace_attr=None,
        table="review_decisions",
        cls=ReviewDecision,
        entity_type="review_decision",
        key_columns=("event_id",),
        key_attrs=("event_id",),
        immutable=True,
        in_snapshot=True,
    ),
    _EntitySpec(
        append_attr="drafts",
        replace_attr="replace_drafts",
        table="constitution_drafts",
        cls=ConstitutionDraft,
        entity_type="constitution_draft",
        key_columns=("draft_id",),
        key_attrs=("draft_id",),
        immutable=False,
        in_snapshot=True,
    ),
)

_SPECS_BY_APPEND_ATTR = {spec.append_attr: spec for spec in _SPECS}

_CORE_ENTITY_TYPES = {
    ConstitutionProject,
    PrincipleIdentity,
    Candidate,
    PrincipleRevision,
    Relation,
    ConflictRecord,
    ReviewDecision,
    ConstitutionDraft,
}
_CONTRACT_ENTITY_TYPES = {SourceRecord, DocumentRevision, EvidenceSpan}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _entity_key_values(spec: _EntitySpec, entity: object) -> tuple[str, ...]:
    return tuple(str(getattr(entity, attr)) for attr in spec.key_attrs)


def _event_entity_id(spec: _EntitySpec, entity: object) -> str:
    return "@".join(_entity_key_values(spec, entity))


@dataclass(frozen=True, kw_only=True, slots=True)
class _PlannedWrite:
    spec: _EntitySpec
    entity: object
    action: str
    key_values: tuple[str, ...]
    canonical_bytes: bytes
    digest_sha256: str
    sequence: int


class SQLiteStore:
    """Repositorio y RunStore locales respaldados por un archivo SQLite."""

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self._path = os.fspath(path)
        self._clock = clock or _utc_now
        self._closed = True
        self._connection: sqlite3.Connection | None = None
        if self._path != ":memory:":
            parent = Path(self._path).parent
            if str(parent) not in ("", "."):
                parent.mkdir(parents=True, exist_ok=True)
        try:
            connection = sqlite3.connect(self._path, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
        except sqlite3.Error as exc:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_STORE,
                f"cannot open SQLite store: {exc}",
            ) from exc
        try:
            apply_migrations(connection, now=self._clock)
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        self._closed = False

    # ------------------------------------------------------------------
    # Ciclo de vida y transacciones
    # ------------------------------------------------------------------
    def _ensure_open(self) -> sqlite3.Connection:
        if self._closed or self._connection is None:
            raise PersistenceError(
                PersistenceErrorCode.STORE_CLOSED,
                "store is closed",
            )
        return self._connection

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._ensure_open()
        try:
            connection.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            raise PersistenceError(
                PersistenceErrorCode.STORE_ERROR,
                f"cannot begin write transaction: {exc}",
            ) from exc
        try:
            yield connection
        except PersistenceError:
            self._rollback_quietly(connection)
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly(connection)
            raise PersistenceError(
                PersistenceErrorCode.STORE_ERROR,
                f"SQLite write failed: {exc}",
            ) from exc
        except BaseException:
            self._rollback_quietly(connection)
            raise
        else:
            try:
                connection.execute("COMMIT")
            except sqlite3.Error as exc:
                self._rollback_quietly(connection)
                raise PersistenceError(
                    PersistenceErrorCode.STORE_ERROR,
                    f"cannot commit write transaction: {exc}",
                ) from exc

    @contextmanager
    def _read_transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._ensure_open()
        try:
            connection.execute("BEGIN")
        except sqlite3.Error as exc:
            raise PersistenceError(
                PersistenceErrorCode.STORE_ERROR,
                f"cannot begin read transaction: {exc}",
            ) from exc
        try:
            yield connection
        except PersistenceError:
            self._rollback_quietly(connection)
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly(connection)
            raise PersistenceError(
                PersistenceErrorCode.STORE_ERROR,
                f"SQLite read failed: {exc}",
            ) from exc
        except BaseException:
            self._rollback_quietly(connection)
            raise
        else:
            try:
                connection.execute("COMMIT")
            except sqlite3.Error as exc:
                self._rollback_quietly(connection)
                raise PersistenceError(
                    PersistenceErrorCode.STORE_ERROR,
                    f"cannot finish read transaction: {exc}",
                ) from exc

    @staticmethod
    def _rollback_quietly(connection: sqlite3.Connection) -> None:
        try:
            connection.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    def close(self) -> None:
        if self._closed:
            return
        connection = self._connection
        self._closed = True
        self._connection = None
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error as exc:
                raise PersistenceError(
                    PersistenceErrorCode.STORE_ERROR,
                    f"cannot close SQLite store: {exc}",
                ) from exc

    def __enter__(self) -> SQLiteStore:
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Serialización y decodificación
    # ------------------------------------------------------------------
    @staticmethod
    def _serialize_entity(entity: object) -> tuple[bytes, str]:
        if type(entity) in _CORE_ENTITY_TYPES:
            raw = to_canonical_bytes(entity)  # type: ignore[arg-type]
        elif type(entity) in _CONTRACT_ENTITY_TYPES:
            raw = canonical_json_bytes(entity.to_dict())  # type: ignore[attr-defined]
        else:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_ENTITY,
                f"unsupported entity type {type(entity).__name__}",
            )
        return raw, sha256_bytes(raw)

    def _decode_entity(
        self,
        cls: type[object],
        raw: bytes,
        digest: str,
        *,
        entity_type: str,
    ) -> object:
        if not isinstance(raw, (bytes, bytearray, memoryview)):
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                f"stored {entity_type} payload is not bytes",
            )
        raw_bytes = bytes(raw)
        if type(digest) is not str or not _HASH_RE.fullmatch(digest):
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                f"stored {entity_type} digest is malformed",
            )
        if sha256_bytes(raw_bytes) != digest:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                f"stored {entity_type} digest does not match payload",
            )
        try:
            if cls in _CORE_ENTITY_TYPES:
                entity = load_from_json(cls, raw_bytes)  # type: ignore[arg-type]
            else:
                mapping = parse_json_object(raw_bytes)
                entity = cls.from_dict(mapping)  # type: ignore[attr-defined]
        except (ContractError, ValidationError, ValueError, TypeError) as exc:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                f"stored {entity_type} cannot be decoded",
            ) from exc
        try:
            canonical, recomputed_digest = self._serialize_entity(entity)
        except (ContractError, ValidationError, ValueError, TypeError) as exc:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                f"stored {entity_type} cannot be re-serialized",
            ) from exc
        if canonical != raw_bytes or recomputed_digest != digest:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                f"stored {entity_type} payload is not canonical JSON",
            )
        record_type = getattr(entity, "RECORD_TYPE", None)
        if record_type != entity_type:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                f"stored {entity_type} payload has a different record_type",
            )
        return entity

    def _decode_project(self, row: sqlite3.Row) -> ConstitutionProject:
        project = self._decode_entity(
            ConstitutionProject,
            row["canonical_json"],
            row["digest_sha256"],
            entity_type="constitution_project",
        )
        assert isinstance(project, ConstitutionProject)
        if project.project_id != row["project_id"]:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                "stored project payload does not match project_id",
            )
        return project

    # ------------------------------------------------------------------
    # Lectura interna de filas y agregados
    # ------------------------------------------------------------------
    @staticmethod
    def _project_row(
        connection: sqlite3.Connection,
        project_id: str,
    ) -> sqlite3.Row | None:
        return connection.execute(
            """
            SELECT project_id, canonical_json, digest_sha256, revision,
                   created_at, updated_at
            FROM projects
            WHERE project_id = ?
            """,
            (project_id,),
        ).fetchone()

    @classmethod
    def _require_project_row(
        cls,
        connection: sqlite3.Connection,
        project_id: str,
    ) -> sqlite3.Row:
        row = cls._project_row(connection, project_id)
        if row is None:
            raise PersistenceError(
                PersistenceErrorCode.PROJECT_NOT_FOUND,
                f"project {project_id!r} was not found",
            )
        return row

    @staticmethod
    def _entity_row(
        connection: sqlite3.Connection,
        spec: _EntitySpec,
        project_id: str,
        key_values: tuple[str, ...],
    ) -> sqlite3.Row | None:
        where = " AND ".join(f"{column} = ?" for column in spec.key_columns)
        return connection.execute(
            f"""
            SELECT sequence, digest_sha256, canonical_json, recorded_at
            FROM {spec.table}
            WHERE project_id = ? AND {where}
            """,
            (project_id, *key_values),
        ).fetchone()

    def _load_spec_entity_from_row(
        self,
        spec: _EntitySpec,
        row: sqlite3.Row,
    ) -> object:
        return self._decode_entity(
            spec.cls,
            row["canonical_json"],
            row["digest_sha256"],
            entity_type=spec.entity_type,
        )

    def _state_digest(
        self,
        connection: sqlite3.Connection,
        project_row: sqlite3.Row,
    ) -> str:
        project_id = project_row["project_id"]
        sections: dict[str, list[dict[str, object]]] = {}
        for spec in _SPECS:
            key_columns = ", ".join(spec.key_columns)
            rows = connection.execute(
                f"""
                SELECT {key_columns}, digest_sha256
                FROM {spec.table}
                WHERE project_id = ?
                ORDER BY {key_columns}
                """,
                (project_id,),
            ).fetchall()
            sections[spec.table] = [
                {
                    **{
                        attr: row[column]
                        for attr, column in zip(spec.key_attrs, spec.key_columns)
                    },
                    "digest_sha256": row["digest_sha256"],
                }
                for row in rows
            ]
        payload = {
            "project_id": project_id,
            "revision": project_row["revision"],
            "project_digest_sha256": project_row["digest_sha256"],
            "entities": sections,
        }
        return canonical_sha256(payload)

    @staticmethod
    def _state_from_row(
        connection: sqlite3.Connection,
        store: SQLiteStore,
        project_row: sqlite3.Row,
    ) -> RepositoryState:
        return RepositoryState(
            project_id=project_row["project_id"],
            revision=project_row["revision"],
            digest_sha256=store._state_digest(connection, project_row),
        )

    # ------------------------------------------------------------------
    # Operaciones de repositorio
    # ------------------------------------------------------------------
    def create_project(self, project: ConstitutionProject) -> RepositoryState:
        if not isinstance(project, ConstitutionProject):
            raise PersistenceError(
                PersistenceErrorCode.INVALID_ENTITY,
                "project must be a ConstitutionProject",
            )
        raw, digest = self._serialize_entity(project)
        now = self._clock()
        with self._transaction() as connection:
            if self._project_row(connection, project.project_id) is not None:
                raise PersistenceError(
                    PersistenceErrorCode.PROJECT_ALREADY_EXISTS,
                    f"project {project.project_id!r} already exists",
                )
            connection.execute(
                """
                INSERT INTO projects(
                    project_id, canonical_json, digest_sha256, revision,
                    created_at, updated_at
                ) VALUES (?, ?, ?, 1, ?, ?)
                """,
                (project.project_id, raw, digest, now, now),
            )
            connection.execute(
                """
                INSERT INTO project_events(
                    project_id, sequence, revision, action, entity_type,
                    entity_id, digest_sha256, recorded_at
                ) VALUES (?, 1, 1, 'create', 'constitution_project', ?, ?, ?)
                """,
                (project.project_id, project.project_id, digest, now),
            )
            row = self._require_project_row(connection, project.project_id)
            return self._state_from_row(connection, self, row)

    def get_project(self, project_id: str) -> ConstitutionProject:
        with self._read_transaction() as connection:
            row = self._require_project_row(connection, project_id)
            return self._decode_project(row)

    def list_projects(self) -> tuple[ConstitutionProject, ...]:
        with self._read_transaction() as connection:
            rows = connection.execute(
                """
                SELECT project_id, canonical_json, digest_sha256, revision,
                       created_at, updated_at
                FROM projects
                ORDER BY project_id ASC
                """
            ).fetchall()
            return tuple(self._decode_project(row) for row in rows)

    def get_state(self, project_id: str) -> RepositoryState:
        with self._read_transaction() as connection:
            row = self._require_project_row(connection, project_id)
            return self._state_from_row(connection, self, row)

    def _validate_expected(
        self,
        connection: sqlite3.Connection,
        project_row: sqlite3.Row,
        expected_revision: int | None,
        expected_digest: str | None,
    ) -> None:
        if expected_revision is None and expected_digest is None:
            raise PersistenceError(
                PersistenceErrorCode.EXPECTED_REVISION_REQUIRED,
                "commit requires expected_revision or expected_digest",
            )
        if expected_revision is not None:
            if type(expected_revision) is not int or expected_revision < 1:
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_BATCH,
                    "expected_revision must be a positive integer",
                )
        if expected_digest is not None:
            if type(expected_digest) is not str or not _HASH_RE.fullmatch(
                expected_digest
            ):
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_BATCH,
                    "expected_digest must be a lowercase SHA-256 hex digest",
                )
        current_revision = project_row["revision"]
        if (
            expected_revision is not None
            and expected_revision != current_revision
        ):
            raise PersistenceError(
                PersistenceErrorCode.STALE_REVISION,
                (
                    f"expected revision {expected_revision}, "
                    f"current revision is {current_revision}"
                ),
            )
        if expected_digest is not None:
            current_digest = self._state_digest(connection, project_row)
            if expected_digest != current_digest:
                raise PersistenceError(
                    PersistenceErrorCode.STALE_REVISION,
                    "expected state digest does not match current state",
                )

    def _check_replacement_transition(
        self,
        old_entity: object,
        new_entity: object,
    ) -> None:
        diagnostics = ()
        if isinstance(old_entity, Candidate) and isinstance(new_entity, Candidate):
            diagnostics = validate_candidate_transition(
                old_entity.status,
                new_entity.status,
            )
        elif isinstance(old_entity, ConflictRecord) and isinstance(
            new_entity, ConflictRecord
        ):
            diagnostics = validate_conflict_transition(
                old_entity.status,
                new_entity.status,
            )
        elif isinstance(old_entity, ConstitutionDraft) and isinstance(
            new_entity, ConstitutionDraft
        ):
            diagnostics = validate_draft_transition(
                old_entity.status,
                new_entity.status,
            )
        if diagnostics:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_TRANSITION,
                diagnostics[0].message,
                diagnostics=diagnostics,
            )

    def commit(
        self,
        project_id: str,
        batch: EntityBatch,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState:
        if not isinstance(batch, EntityBatch):
            raise PersistenceError(
                PersistenceErrorCode.INVALID_BATCH,
                "batch must be an EntityBatch",
            )
        if batch.is_empty:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_BATCH,
                "batch must contain at least one entity",
            )
        now = self._clock()
        with self._transaction() as connection:
            project_row = self._require_project_row(connection, project_id)
            self._validate_expected(
                connection,
                project_row,
                expected_revision,
                expected_digest,
            )
            project = self._decode_project(project_row)

            # Cargar mapas existentes para validar tanto duplicados como el
            # snapshot resultante antes de escribir nada.
            snapshot_specs = [spec for spec in _SPECS if spec.in_snapshot]
            snapshot_maps: dict[str, dict[tuple[str, ...], object]] = {}
            for spec in snapshot_specs:
                entities = self._fetch_all(connection, spec, project_id)
                snapshot_maps[spec.table] = {
                    _entity_key_values(spec, entity): entity
                    for entity in entities
                }

            planned: list[_PlannedWrite] = []
            next_sequence = (
                connection.execute(
                    """
                    SELECT COALESCE(MAX(sequence), 0) + 1
                    FROM project_events
                    WHERE project_id = ?
                    """,
                    (project_id,),
                ).fetchone()[0]
            )
            seen_keys: dict[str, set[tuple[str, ...]]] = {
                spec.table: set() for spec in _SPECS
            }

            for spec in _SPECS:
                for entity in getattr(batch, spec.append_attr):
                    # DocumentRevision and EvidenceSpan no llevan project_id
                    # propio; su ámbito es el del commit. Las entidades que sí
                    # lo declaran deben coincidir con el proyecto destino.
                    entity_project_id = getattr(entity, "project_id", project_id)
                    if entity_project_id != project_id:
                        raise PersistenceError(
                            PersistenceErrorCode.PROJECT_MISMATCH,
                            f"{spec.entity_type} belongs to a different project",
                        )
                    key_values = _entity_key_values(spec, entity)
                    if key_values in seen_keys[spec.table]:
                        raise PersistenceError(
                            PersistenceErrorCode.DUPLICATE_ENTITY,
                            f"duplicate {spec.entity_type} in batch",
                        )
                    seen_keys[spec.table].add(key_values)
                    raw, digest = self._serialize_entity(entity)
                    existing_row = self._entity_row(
                        connection,
                        spec,
                        project_id,
                        key_values,
                    )
                    if existing_row is not None:
                        if spec.immutable and bytes(existing_row["canonical_json"]) != raw:
                            raise PersistenceError(
                                PersistenceErrorCode.IMMUTABLE_ENTITY,
                                f"{spec.entity_type} is immutable and cannot be mutated",
                            )
                        raise PersistenceError(
                            PersistenceErrorCode.DUPLICATE_ENTITY,
                            f"{spec.entity_type} already exists",
                        )
                    planned.append(
                        _PlannedWrite(
                            spec=spec,
                            entity=entity,
                            action="append",
                            key_values=key_values,
                            canonical_bytes=raw,
                            digest_sha256=digest,
                            sequence=next_sequence,
                        )
                    )
                    next_sequence += 1

                if spec.replace_attr is None:
                    continue
                for entity in getattr(batch, spec.replace_attr):
                    entity_project_id = getattr(entity, "project_id", project_id)
                    if entity_project_id != project_id:
                        raise PersistenceError(
                            PersistenceErrorCode.PROJECT_MISMATCH,
                            f"{spec.entity_type} belongs to a different project",
                        )
                    if spec.immutable:
                        raise PersistenceError(
                            PersistenceErrorCode.IMMUTABLE_ENTITY,
                            f"{spec.entity_type} is immutable and cannot be mutated",
                        )
                    key_values = _entity_key_values(spec, entity)
                    if key_values in seen_keys[spec.table]:
                        raise PersistenceError(
                            PersistenceErrorCode.DUPLICATE_ENTITY,
                            f"duplicate {spec.entity_type} in batch",
                        )
                    seen_keys[spec.table].add(key_values)
                    existing_row = self._entity_row(
                        connection,
                        spec,
                        project_id,
                        key_values,
                    )
                    if existing_row is None:
                        raise PersistenceError(
                            PersistenceErrorCode.ENTITY_NOT_FOUND,
                            f"{spec.entity_type} was not found",
                        )
                    old_entity = self._load_spec_entity_from_row(spec, existing_row)
                    self._check_replacement_transition(old_entity, entity)
                    raw, digest = self._serialize_entity(entity)
                    planned.append(
                        _PlannedWrite(
                            spec=spec,
                            entity=entity,
                            action="replace",
                            key_values=key_values,
                            canonical_bytes=raw,
                            digest_sha256=digest,
                            sequence=next_sequence,
                        )
                    )
                    next_sequence += 1

            # Aplicar cambios al mapa del snapshot y validar el agregado.
            for item in planned:
                if not item.spec.in_snapshot:
                    continue
                snapshot_maps[item.spec.table][item.key_values] = item.entity
            snapshot = ConstitutionSnapshot(
                project=project,
                principles=tuple(snapshot_maps["principle_identities"].values()),
                candidates=tuple(snapshot_maps["candidates"].values()),
                revisions=tuple(snapshot_maps["principle_revisions"].values()),
                relations=tuple(snapshot_maps["relations"].values()),
                conflicts=tuple(snapshot_maps["conflicts"].values()),
                decisions=tuple(snapshot_maps["review_decisions"].values()),
                drafts=tuple(snapshot_maps["constitution_drafts"].values()),
            )
            diagnostics = validate_snapshot(snapshot)
            errors = tuple(
                item
                for item in diagnostics
                if item.severity is DiagnosticSeverity.ERROR
            )
            if errors:
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_AGGREGATE,
                    "resulting snapshot failed validation: "
                    + ", ".join(sorted({item.code for item in errors})),
                    diagnostics=errors,
                )

            new_revision = project_row["revision"] + 1
            for item in planned:
                spec = item.spec
                key_columns = ", ".join(spec.key_columns)
                placeholders = ", ".join("?" for _ in spec.key_columns)
                if item.action == "append":
                    connection.execute(
                        f"""
                        INSERT INTO {spec.table}(
                            project_id, {key_columns}, sequence,
                            digest_sha256, canonical_json, recorded_at
                        ) VALUES (?, {placeholders}, ?, ?, ?, ?)
                        """,
                        (
                            project_id,
                            *item.key_values,
                            item.sequence,
                            item.digest_sha256,
                            item.canonical_bytes,
                            now,
                        ),
                    )
                else:
                    where = " AND ".join(
                        f"{column} = ?" for column in spec.key_columns
                    )
                    cursor = connection.execute(
                        f"""
                        UPDATE {spec.table}
                        SET sequence = ?, digest_sha256 = ?,
                            canonical_json = ?, recorded_at = ?
                        WHERE project_id = ? AND {where}
                        """,
                        (
                            item.sequence,
                            item.digest_sha256,
                            item.canonical_bytes,
                            now,
                            project_id,
                            *item.key_values,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise PersistenceError(
                            PersistenceErrorCode.ENTITY_NOT_FOUND,
                            f"{spec.entity_type} was not found",
                        )

            for item in planned:
                connection.execute(
                    """
                    INSERT INTO project_events(
                        project_id, sequence, revision, action, entity_type,
                        entity_id, digest_sha256, recorded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        item.sequence,
                        new_revision,
                        item.action,
                        item.spec.entity_type,
                        _event_entity_id(item.spec, item.entity),
                        item.digest_sha256,
                        now,
                    ),
                )

            cursor = connection.execute(
                """
                UPDATE projects
                SET revision = ?, updated_at = ?
                WHERE project_id = ? AND revision = ?
                """,
                (new_revision, now, project_id, project_row["revision"]),
            )
            if cursor.rowcount != 1:
                raise PersistenceError(
                    PersistenceErrorCode.STALE_REVISION,
                    "project revision changed during commit",
                )
            updated_row = self._require_project_row(connection, project_id)
            return self._state_from_row(connection, self, updated_row)

    def load_snapshot(self, project_id: str) -> ConstitutionSnapshot:
        with self._read_transaction() as connection:
            project_row = self._require_project_row(connection, project_id)
            project = self._decode_project(project_row)
            values: dict[str, tuple[object, ...]] = {}
            specs = {spec.table: spec for spec in _SPECS if spec.in_snapshot}
            for spec in specs.values():
                values[spec.table] = self._fetch_all(connection, spec, project_id)
            snapshot = ConstitutionSnapshot(
                project=project,
                principles=values["principle_identities"],
                candidates=values["candidates"],
                revisions=values["principle_revisions"],
                relations=values["relations"],
                conflicts=values["conflicts"],
                decisions=values["review_decisions"],
                drafts=values["constitution_drafts"],
            )
            diagnostics = validate_snapshot(snapshot)
            errors = tuple(
                item
                for item in diagnostics
                if item.severity is DiagnosticSeverity.ERROR
            )
            if errors:
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_AGGREGATE,
                    "stored snapshot failed validation: "
                    + ", ".join(sorted({item.code for item in errors})),
                    diagnostics=errors,
                )
            return snapshot

    def list_events(self, project_id: str) -> tuple[ProjectEvent, ...]:
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            rows = connection.execute(
                """
                SELECT project_id, sequence, revision, action, entity_type,
                       entity_id, digest_sha256, recorded_at
                FROM project_events
                WHERE project_id = ?
                ORDER BY sequence ASC
                """,
                (project_id,),
            ).fetchall()
            return tuple(
                ProjectEvent(
                    project_id=row["project_id"],
                    sequence=row["sequence"],
                    revision=row["revision"],
                    action=row["action"],
                    entity_type=row["entity_type"],
                    entity_id=row["entity_id"],
                    digest_sha256=row["digest_sha256"],
                    recorded_at=row["recorded_at"],
                )
                for row in rows
            )

    def _fetch_all(
        self,
        connection: sqlite3.Connection,
        spec: _EntitySpec,
        project_id: str,
    ) -> tuple[object, ...]:
        key_columns = ", ".join(spec.key_columns)
        rows = connection.execute(
            f"""
            SELECT {key_columns}, sequence, digest_sha256, canonical_json, recorded_at
            FROM {spec.table}
            WHERE project_id = ?
            ORDER BY sequence ASC
            """,
            (project_id,),
        ).fetchall()
        return tuple(self._load_spec_entity_from_row(spec, row) for row in rows)

    def _list_filtered(
        self,
        spec: _EntitySpec,
        project_id: str,
        *,
        filter_column: str | None = None,
        filter_value: str | None = None,
    ) -> tuple[object, ...]:
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            key_columns = ", ".join(spec.key_columns)
            where = "project_id = ?"
            params: list[object] = [project_id]
            if filter_column is not None:
                if filter_column not in spec.key_columns:
                    raise PersistenceError(
                        PersistenceErrorCode.INVALID_BATCH,
                        "invalid filter column",
                    )
                where += f" AND {filter_column} = ?"
                params.append(filter_value)
            rows = connection.execute(
                f"""
                SELECT {key_columns}, sequence, digest_sha256,
                       canonical_json, recorded_at
                FROM {spec.table}
                WHERE {where}
                ORDER BY sequence ASC
                """,
                tuple(params),
            ).fetchall()
            return tuple(self._load_spec_entity_from_row(spec, row) for row in rows)

    def _get_one(
        self,
        spec: _EntitySpec,
        project_id: str,
        key_values: tuple[str, ...],
    ) -> object:
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            row = self._entity_row(connection, spec, project_id, key_values)
            if row is None:
                raise PersistenceError(
                    PersistenceErrorCode.ENTITY_NOT_FOUND,
                    f"{spec.entity_type} was not found",
                )
            return self._load_spec_entity_from_row(spec, row)

    # ------------------------------------------------------------------
    # Fuentes, revisiones documentales y spans
    # ------------------------------------------------------------------
    def get_source(
        self,
        project_id: str,
        source_id: str,
        source_revision: str,
    ) -> SourceRecord:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["sources"],
            project_id,
            (source_id, source_revision),
        )
        assert isinstance(entity, SourceRecord)
        return entity

    def list_sources(
        self,
        project_id: str,
        *,
        source_id: str | None = None,
    ) -> tuple[SourceRecord, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["sources"],
            project_id,
            filter_column="source_id" if source_id is not None else None,
            filter_value=source_id,
        )
        return tuple(item for item in items if isinstance(item, SourceRecord))

    def append_source(
        self,
        project_id: str,
        source: SourceRecord,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState:
        return self.commit(
            project_id,
            EntityBatch(sources=(source,)),
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    def get_document_revision(
        self,
        project_id: str,
        document_id: str,
        revision_id: str,
    ) -> DocumentRevision:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["document_revisions"],
            project_id,
            (document_id, revision_id),
        )
        assert isinstance(entity, DocumentRevision)
        return entity

    def list_document_revisions(
        self,
        project_id: str,
        *,
        document_id: str | None = None,
    ) -> tuple[DocumentRevision, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["document_revisions"],
            project_id,
            filter_column="document_id" if document_id is not None else None,
            filter_value=document_id,
        )
        return tuple(
            item for item in items if isinstance(item, DocumentRevision)
        )

    def append_document_revision(
        self,
        project_id: str,
        revision: DocumentRevision,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState:
        return self.commit(
            project_id,
            EntityBatch(document_revisions=(revision,)),
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    def get_evidence_span(self, project_id: str, span_id: str) -> EvidenceSpan:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["evidence_spans"],
            project_id,
            (span_id,),
        )
        assert isinstance(entity, EvidenceSpan)
        return entity

    def list_evidence_spans(
        self,
        project_id: str,
        *,
        document_id: str | None = None,
    ) -> tuple[EvidenceSpan, ...]:
        if document_id is not None:
            # document_id no es clave de la tabla; se filtra al decodificar.
            items = self._list_filtered(
                _SPECS_BY_APPEND_ATTR["evidence_spans"],
                project_id,
            )
            return tuple(
                item
                for item in items
                if isinstance(item, EvidenceSpan) and item.document_id == document_id
            )
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["evidence_spans"],
            project_id,
        )
        return tuple(item for item in items if isinstance(item, EvidenceSpan))

    def append_evidence_span(
        self,
        project_id: str,
        span: EvidenceSpan,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState:
        return self.commit(
            project_id,
            EntityBatch(evidence_spans=(span,)),
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    # ------------------------------------------------------------------
    # Entidades constitucionales
    # ------------------------------------------------------------------
    def get_principle_identity(
        self,
        project_id: str,
        principle_id: str,
    ) -> PrincipleIdentity:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["principles"], project_id, (principle_id,)
        )
        assert isinstance(entity, PrincipleIdentity)
        return entity

    def list_principle_identities(
        self,
        project_id: str,
    ) -> tuple[PrincipleIdentity, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["principles"], project_id
        )
        return tuple(item for item in items if isinstance(item, PrincipleIdentity))

    def get_candidate(self, project_id: str, candidate_id: str) -> Candidate:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["candidates"], project_id, (candidate_id,)
        )
        assert isinstance(entity, Candidate)
        return entity

    def list_candidates(self, project_id: str) -> tuple[Candidate, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["candidates"], project_id
        )
        return tuple(item for item in items if isinstance(item, Candidate))

    def get_principle_revision(
        self,
        project_id: str,
        revision_id: str,
    ) -> PrincipleRevision:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["revisions"], project_id, (revision_id,)
        )
        assert isinstance(entity, PrincipleRevision)
        return entity

    def list_principle_revisions(
        self,
        project_id: str,
        *,
        principle_id: str | None = None,
    ) -> tuple[PrincipleRevision, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["revisions"], project_id
        )
        revisions = tuple(
            item for item in items if isinstance(item, PrincipleRevision)
        )
        if principle_id is None:
            return revisions
        return tuple(
            item for item in revisions if item.principle_id == principle_id
        )

    def get_relation(self, project_id: str, relation_id: str) -> Relation:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["relations"], project_id, (relation_id,)
        )
        assert isinstance(entity, Relation)
        return entity

    def list_relations(self, project_id: str) -> tuple[Relation, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["relations"], project_id
        )
        return tuple(item for item in items if isinstance(item, Relation))

    def get_conflict(self, project_id: str, conflict_id: str) -> ConflictRecord:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["conflicts"], project_id, (conflict_id,)
        )
        assert isinstance(entity, ConflictRecord)
        return entity

    def list_conflicts(self, project_id: str) -> tuple[ConflictRecord, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["conflicts"], project_id
        )
        return tuple(item for item in items if isinstance(item, ConflictRecord))

    def get_decision(self, project_id: str, event_id: str) -> ReviewDecision:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["decisions"], project_id, (event_id,)
        )
        assert isinstance(entity, ReviewDecision)
        return entity

    def list_decisions(self, project_id: str) -> tuple[ReviewDecision, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["decisions"], project_id
        )
        return tuple(item for item in items if isinstance(item, ReviewDecision))

    def get_draft(self, project_id: str, draft_id: str) -> ConstitutionDraft:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["drafts"], project_id, (draft_id,)
        )
        assert isinstance(entity, ConstitutionDraft)
        return entity

    def list_drafts(self, project_id: str) -> tuple[ConstitutionDraft, ...]:
        items = self._list_filtered(_SPECS_BY_APPEND_ATTR["drafts"], project_id)
        return tuple(item for item in items if isinstance(item, ConstitutionDraft))

    # ------------------------------------------------------------------
    # RunStore
    # ------------------------------------------------------------------
    def _decode_run_row(
        self,
        row: sqlite3.Row,
        *,
        project_id: str,
        run_id: str,
    ) -> RunRecord:
        raw = row["canonical_json"]
        digest = row["digest_sha256"]
        if not isinstance(raw, (bytes, bytearray, memoryview)):
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                "stored run manifest payload is not bytes",
            )
        raw_bytes = bytes(raw)
        if type(digest) is not str or not _HASH_RE.fullmatch(digest):
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                "stored run manifest digest is malformed",
            )
        if sha256_bytes(raw_bytes) != digest:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                "stored run manifest digest does not match payload",
            )
        try:
            record = load_run_from_json(raw_bytes)
        except PersistenceError as exc:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                f"stored run manifest cannot be decoded: {exc.message}",
            ) from exc
        if record.project_id != project_id or record.run_id != run_id:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                "stored run manifest does not match row identity",
            )
        if record.version != row["version"]:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                "stored run manifest version does not match row version",
            )
        if run_to_canonical_bytes(record) != raw_bytes:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                "stored run manifest payload is not canonical JSON",
            )
        return record

    @staticmethod
    def _run_row(
        connection: sqlite3.Connection,
        project_id: str,
        run_id: str,
    ) -> sqlite3.Row | None:
        return connection.execute(
            """
            SELECT project_id, run_id, version, digest_sha256,
                   canonical_json, created_at, updated_at
            FROM runs
            WHERE project_id = ? AND run_id = ?
            """,
            (project_id, run_id),
        ).fetchone()

    def create_run(self, command: RunCreate) -> RunRecord:
        if not isinstance(command, RunCreate):
            raise PersistenceError(
                PersistenceErrorCode.INVALID_RUN_RECORD,
                "command must be RunCreate",
            )
        now = self._clock()
        record = RunRecord(
            run_id=command.run_id,
            project_id=command.project_id,
            kind=command.kind,
            status=RunStatus.PENDING,
            created_at=now,
            updated_at=now,
            input_sha256=command.input_sha256,
            config_sha256=command.config_sha256,
            policy_sha256=command.policy_sha256,
            parent_run_id=command.parent_run_id,
            prompt_sha256=command.prompt_sha256,
            software_commit=command.software_commit,
            software_version=command.software_version,
            provider_id=command.provider_id,
            model_id=command.model_id,
            seed=command.seed,
            outputs=(),
            diagnostics=(),
            usage=RunUsage(),
            version=1,
        )
        raw = run_to_canonical_bytes(record)
        digest = run_digest(record)
        with self._transaction() as connection:
            self._require_project_row(connection, command.project_id)
            if self._run_row(connection, command.project_id, command.run_id) is not None:
                raise PersistenceError(
                    PersistenceErrorCode.RUN_ALREADY_EXISTS,
                    f"run {command.run_id!r} already exists",
                )
            connection.execute(
                """
                INSERT INTO runs(
                    project_id, run_id, version, digest_sha256,
                    canonical_json, created_at, updated_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    command.project_id,
                    command.run_id,
                    digest,
                    raw,
                    now,
                    now,
                ),
            )
            return record

    def get_run(self, project_id: str, run_id: str) -> RunRecord:
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            row = self._run_row(connection, project_id, run_id)
            if row is None:
                raise PersistenceError(
                    PersistenceErrorCode.RUN_NOT_FOUND,
                    f"run {run_id!r} was not found",
                )
            return self._decode_run_row(
                row,
                project_id=project_id,
                run_id=run_id,
            )

    def list_runs(
        self,
        project_id: str,
        *,
        kind: str | None = None,
        status: RunStatus | None = None,
    ) -> tuple[RunRecord, ...]:
        if status is not None:
            try:
                status = RunStatus(status)
            except ValueError as exc:
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_RUN_RECORD,
                    "unknown run status filter",
                ) from exc
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            rows = connection.execute(
                """
                SELECT project_id, run_id, version, digest_sha256,
                       canonical_json, created_at, updated_at
                FROM runs
                WHERE project_id = ?
                ORDER BY created_at ASC, run_id ASC
                """,
                (project_id,),
            ).fetchall()
            records = tuple(
                self._decode_run_row(
                    row,
                    project_id=project_id,
                    run_id=row["run_id"],
                )
                for row in rows
            )
        return tuple(
            record
            for record in records
            if (kind is None or record.kind == kind)
            and (status is None or record.status is status)
        )

    def _write_run_update(
        self,
        connection: sqlite3.Connection,
        old_record: RunRecord,
        new_record: RunRecord,
    ) -> None:
        raw = run_to_canonical_bytes(new_record)
        digest = run_digest(new_record)
        cursor = connection.execute(
            """
            UPDATE runs
            SET version = ?, digest_sha256 = ?, canonical_json = ?, updated_at = ?
            WHERE project_id = ? AND run_id = ? AND version = ?
            """,
            (
                new_record.version,
                digest,
                raw,
                new_record.updated_at,
                new_record.project_id,
                new_record.run_id,
                old_record.version,
            ),
        )
        if cursor.rowcount != 1:
            raise PersistenceError(
                PersistenceErrorCode.RUN_STALE_REVISION,
                "run version changed during update",
            )

    def update_run(
        self,
        project_id: str,
        run_id: str,
        *,
        expected_version: int,
        status: RunStatus | None = None,
        outputs: tuple[RunOutputRef, ...] | None = None,
        diagnostics: tuple[object, ...] | None = None,
        usage: RunUsage | None = None,
    ) -> RunRecord:
        if type(expected_version) is not int or expected_version < 1:
            raise PersistenceError(
                PersistenceErrorCode.RUN_STALE_REVISION,
                "expected_version must be a positive integer",
            )
        if status is not None:
            try:
                status = RunStatus(status)
            except ValueError as exc:
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_RUN_STATE,
                    "unknown run status",
                ) from exc
        now = self._clock()
        with self._transaction() as connection:
            self._require_project_row(connection, project_id)
            row = self._run_row(connection, project_id, run_id)
            if row is None:
                raise PersistenceError(
                    PersistenceErrorCode.RUN_NOT_FOUND,
                    f"run {run_id!r} was not found",
                )
            record = self._decode_run_row(
                row,
                project_id=project_id,
                run_id=run_id,
            )
            if record.version != expected_version:
                raise PersistenceError(
                    PersistenceErrorCode.RUN_STALE_REVISION,
                    (
                        f"expected run version {expected_version}, "
                        f"current version is {record.version}"
                    ),
                )
            new_status = record.status if status is None else status
            if new_status is not record.status:
                if (
                    record.status is RunStatus.PAUSED
                    and new_status is RunStatus.RUNNING
                ):
                    raise PersistenceError(
                        PersistenceErrorCode.INVALID_RUN_STATE,
                        "use resume_run to verify inputs before resuming",
                    )
                if new_status not in RUN_STATUS_TRANSITIONS[record.status]:
                    raise PersistenceError(
                        PersistenceErrorCode.INVALID_RUN_STATE,
                        (
                            f"run transition {record.status.value!r} -> "
                            f"{new_status.value!r} is not allowed"
                        ),
                    )
            new_record = replace(
                record,
                status=new_status,
                outputs=record.outputs if outputs is None else outputs,
                diagnostics=(
                    record.diagnostics if diagnostics is None else diagnostics
                ),
                usage=record.usage if usage is None else usage,
                updated_at=now,
                version=record.version + 1,
            )
            self._write_run_update(connection, record, new_record)
            return new_record

    def resume_run(
        self,
        project_id: str,
        run_id: str,
        *,
        input_sha256: str,
        config_sha256: str,
        policy_sha256: str,
        expected_version: int | None = None,
    ) -> RunRecord:
        for field_name, value in (
            ("input_sha256", input_sha256),
            ("config_sha256", config_sha256),
            ("policy_sha256", policy_sha256),
        ):
            if type(value) is not str or not _HASH_RE.fullmatch(value):
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_RUN_RECORD,
                    f"{field_name} must be a lowercase SHA-256 hex digest",
                )
        if expected_version is not None:
            if type(expected_version) is not int or expected_version < 1:
                raise PersistenceError(
                    PersistenceErrorCode.RUN_STALE_REVISION,
                    "expected_version must be a positive integer",
                )
        now = self._clock()
        with self._transaction() as connection:
            self._require_project_row(connection, project_id)
            row = self._run_row(connection, project_id, run_id)
            if row is None:
                raise PersistenceError(
                    PersistenceErrorCode.RUN_NOT_FOUND,
                    f"run {run_id!r} was not found",
                )
            record = self._decode_run_row(
                row,
                project_id=project_id,
                run_id=run_id,
            )
            if record.status is not RunStatus.PAUSED:
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_RUN_STATE,
                    "only paused runs can be resumed",
                )
            if (
                record.input_sha256 != input_sha256
                or record.config_sha256 != config_sha256
                or record.policy_sha256 != policy_sha256
            ):
                raise PersistenceError(
                    PersistenceErrorCode.RUN_INPUT_MISMATCH,
                    (
                        "run inputs changed; create a new run instead of reusing "
                        "this checkpoint"
                    ),
                )
            if expected_version is not None and record.version != expected_version:
                raise PersistenceError(
                    PersistenceErrorCode.RUN_STALE_REVISION,
                    (
                        f"expected run version {expected_version}, "
                        f"current version is {record.version}"
                    ),
                )
            new_record = replace(
                record,
                status=RunStatus.RUNNING,
                updated_at=now,
                version=record.version + 1,
            )
            self._write_run_update(connection, record, new_record)
            return new_record
