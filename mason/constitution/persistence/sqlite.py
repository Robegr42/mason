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
    ContentType,
    OriginKind,
    ConstitutionDraft,
    ConstitutionProject,
    PrincipleIdentity,
    PrincipleRevision,
    Relation,
    ReviewDecision,
)
from ..core.serialization import load_from_json, to_canonical_bytes
from ..extraction.models import (
    EvidenceAssessment,
    GapSuggestion,
)
from ..normalization.models import NormalizationRun
from ..conflicts.models import ConflictRun, WitnessRecord
from ..synthesis.models import DraftComposition, IntrinsicValidationReport
from ..governance.store import GovernanceStoreMixin
from .judgments import JudgmentStoreMixin
from .modules import ModuleStoreMixin
from .inference import InferenceStoreMixin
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
    _EntitySpec(
        append_attr="evidence_assessments",
        replace_attr=None,
        table="evidence_assessments",
        cls=EvidenceAssessment,
        entity_type="evidence_assessment",
        key_columns=("assessment_id",),
        key_attrs=("assessment_id",),
        immutable=True,
        in_snapshot=False,
    ),
    _EntitySpec(
        append_attr="gap_suggestions",
        replace_attr=None,
        table="gap_suggestions",
        cls=GapSuggestion,
        entity_type="gap_suggestion",
        key_columns=("gap_id",),
        key_attrs=("gap_id",),
        immutable=True,
        in_snapshot=False,
    ),
    _EntitySpec(
        append_attr="normalization_runs",
        replace_attr=None,
        table="normalization_runs",
        cls=NormalizationRun,
        entity_type="normalization_run",
        key_columns=("run_id",),
        key_attrs=("run_id",),
        immutable=True,
        in_snapshot=False,
    ),
    _EntitySpec(append_attr="conflict_runs", replace_attr=None, table="conflict_runs",
        cls=ConflictRun, entity_type="conflict_run", key_columns=("run_id",),
        key_attrs=("run_id",), immutable=True, in_snapshot=False),
    _EntitySpec(append_attr="conflict_witnesses", replace_attr=None, table="conflict_witnesses",
        cls=WitnessRecord, entity_type="conflict_witness", key_columns=("witness_id",),
        key_attrs=("witness_id",), immutable=True, in_snapshot=False),
    _EntitySpec(append_attr="draft_compositions", replace_attr=None, table="draft_compositions",
        cls=DraftComposition, entity_type="draft_composition", key_columns=("composition_id",),
        key_attrs=("composition_id",), immutable=True, in_snapshot=False),
    _EntitySpec(append_attr="intrinsic_reports", replace_attr=None, table="intrinsic_validation_reports",
        cls=IntrinsicValidationReport, entity_type="intrinsic_validation_report", key_columns=("report_id",),
        key_attrs=("report_id",), immutable=True, in_snapshot=False),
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
_EXTRACTION_ENTITY_TYPES = {EvidenceAssessment, GapSuggestion, NormalizationRun, ConflictRun, WitnessRecord}
_SYNTHESIS_ENTITY_TYPES = {DraftComposition, IntrinsicValidationReport}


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


class SQLiteStore(GovernanceStoreMixin, JudgmentStoreMixin, InferenceStoreMixin, ModuleStoreMixin):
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
        elif type(entity) in _CONTRACT_ENTITY_TYPES or type(entity) in _EXTRACTION_ENTITY_TYPES or type(entity) in _SYNTHESIS_ENTITY_TYPES:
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
            # Version 3 adds derived artifacts. An empty table must not change
            # the digest of a project persisted under physical schema v2.
            if spec.table in ("normalization_runs", "conflict_runs", "conflict_witnesses", "draft_compositions", "intrinsic_validation_reports") and not rows:
                continue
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
        governance = {}
        for table, columns, order in (
            ("governance_policies", "sequence, policy_digest", "sequence"),
            ("governance_tasks", "task_id, state, assigned_actor, target_digest, policy_digest, canonical_json", "task_id"),
            ("governance_events", "sequence, digest_sha256", "sequence"),
            ("governance_artifacts", "artifact_id, digest_sha256", "artifact_id"),
        ):
            rows = connection.execute(f"SELECT {columns} FROM {table} WHERE project_id=? ORDER BY {order}", (project_id,)).fetchall()
            if rows:
                governance[table] = [{key: (sha256_bytes(bytes(r[key])) if key == "canonical_json" else r[key]) for key in r.keys()} for r in rows]
        if governance:
            sections["governance"] = governance
        release_state = {}
        for table, columns, order in (
            ("constitution_releases", "release_id, version, digest_sha256", "release_id"),
            ("ratification_records", "record_id, release_id, digest_sha256", "record_id"),
            ("release_events", "sequence, event_id, release_id, digest_sha256", "sequence"),
            ("active_releases", "release_id, revision", "project_id"),
            ("ratification_policy_bindings", "event_id, sequence, policy_digest, digest_sha256", "sequence"),
        ):
            rows = connection.execute(f"SELECT {columns} FROM {table} WHERE project_id=? ORDER BY {order}", (project_id,)).fetchall()
            if rows:
                release_state[table] = [dict(r) for r in rows]
        if release_state:
            sections["releases"] = release_state
        preferences = {}
        for table, key in (("preference_pairs", "pair_id"), ("preference_annotations", "annotation_id"),
                           ("preference_consent_events", "event_id"), ("preference_datasets", "dataset_id")):
            rows = connection.execute(f"SELECT {key}, digest_sha256 FROM {table} WHERE project_id=? ORDER BY {key}", (project_id,)).fetchall()
            if rows:
                preferences[table] = [dict(row) for row in rows]
        if preferences:
            sections["preferences"] = preferences
        icai = {}
        rows = connection.execute("SELECT run_id, digest_sha256 FROM icai_generations WHERE project_id=? ORDER BY run_id", (project_id,)).fetchall()
        if rows:
            icai["icai_generations"] = [dict(row) for row in rows]
        for table in ("icai_experiments", "icai_test_openings", "icai_results"):
            rows = connection.execute(f"SELECT experiment_id, digest_sha256 FROM {table} WHERE project_id=? ORDER BY experiment_id", (project_id,)).fetchall()
            if rows:
                icai[table] = [dict(row) for row in rows]
        if icai:
            sections["icai"] = icai
        gcai = {}
        for table, key in (("gcai_permissions", "event_id"), ("gcai_artifacts", "artifact_id"),
                           ("gcai_test_openings", "protocol_id"), ("gcai_candidate_links", "candidate_id")):
            rows = connection.execute(f"SELECT {key}, digest_sha256 FROM {table} WHERE project_id=? ORDER BY {key}", (project_id,)).fetchall()
            if rows:
                gcai[table] = [dict(row) for row in rows]
        if gcai:
            sections["gcai"] = gcai
        active = {}
        for table, key in (("active_inquiries", "inquiry_id"), ("active_pools", "pool_id"), ("active_rounds", "round_id"), ("active_events", "event_id")):
            rows = connection.execute(f"SELECT {key}, digest_sha256 FROM {table} WHERE project_id=? ORDER BY {key}", (project_id,)).fetchall()
            if rows:
                active[table] = [dict(row) for row in rows]
        if active:
            sections["active_learning"] = active
        evaluation = {}
        for table, key in (("evaluation_artifacts", "artifact_id"), ("evaluation_reviews", "review_id"),
                           ("evaluation_test_openings", "protocol_id")):
            rows = connection.execute(f"SELECT {key}, digest_sha256 FROM {table} WHERE project_id=? ORDER BY {key}", (project_id,)).fetchall()
            if rows:
                evaluation[table] = [dict(row) for row in rows]
        fingerprint_rows = connection.execute("SELECT dataset_id,revision_id,digest_sha256 FROM evaluation_fingerprints WHERE project_id=? ORDER BY dataset_id,revision_id", (project_id,)).fetchall()
        if fingerprint_rows:
            evaluation["evaluation_fingerprints"] = [dict(row) for row in fingerprint_rows]
        if evaluation:
            sections["evaluation"] = evaluation
        judgments = {}
        for table, key in (
            ("judgment_runs", "run_id"),
            ("principle_judgments", "judgment_id"),
            ("ab_comparisons", "comparison_id"),
            ("human_calibration_labels", "label_id"),
            ("judgment_reports", "report_id"),
        ):
            rows = connection.execute(
                f"SELECT {key}, digest_sha256 FROM {table} WHERE project_id=? ORDER BY {key}",
                (project_id,),
            ).fetchall()
            if rows:
                judgments[table] = [dict(row) for row in rows]
        if judgments:
            sections["judgments"] = judgments
        inference = {}
        for table, key in (
            ("inference_configs", "config_id"),
            ("prompt_compilations", "compilation_id"),
            ("inference_target_calls", "call_id"),
            ("reflect_steps", "step_id"),
            ("eval_runs", "run_id"),
        ):
            rows = connection.execute(
                f"SELECT {key}, digest_sha256 FROM {table} WHERE project_id=? ORDER BY {key}",
                (project_id,),
            ).fetchall()
            if rows:
                inference[table] = [dict(row) for row in rows]
        binding_rows = connection.execute(
            "SELECT protocol_id, eval_run_id, config_digest, case_set_digest, digest_sha256 FROM inference_test_bindings WHERE project_id=? ORDER BY protocol_id",
            (project_id,),
        ).fetchall()
        if binding_rows:
            inference["inference_test_bindings"] = [dict(row) for row in binding_rows]
        if inference:
            sections["inference"] = inference
        training_consents = connection.execute(
            "SELECT event_id, digest_sha256 FROM training_case_consents WHERE project_id=? ORDER BY event_id",
            (project_id,),
        ).fetchall()
        if training_consents:
            sections["training_case_consents"] = [dict(row) for row in training_consents]
        for table, key in (("training_artifacts", "artifact_id"), ("training_reviews", "review_id")):
            rows = connection.execute(f"SELECT {key}, digest_sha256 FROM {table} WHERE project_id=? ORDER BY {key}", (project_id,)).fetchall()
            if rows:
                sections[table] = [dict(row) for row in rows]
        formalization = {}
        for table, key in (("formalization_results", "result_id"),):
            rows = connection.execute(f"SELECT {key}, digest_sha256 FROM {table} WHERE project_id=? ORDER BY {key}", (project_id,)).fetchall()
            if rows:
                formalization[table] = [dict(row) for row in rows]
        if formalization:
            sections["formalization"] = formalization
        modules = {}
        module_rows = connection.execute(
            "SELECT artifact_type, artifact_id, digest_sha256 FROM module_artifacts WHERE project_id=? ORDER BY artifact_type, artifact_id",
            (project_id,),
        ).fetchall()
        if module_rows:
            modules["module_artifacts"] = [dict(row) for row in module_rows]
        if modules:
            sections["modules"] = modules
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
        from ..icai.experiment import validate_feedback_candidates
        from ..gcai.candidates import validate_gcai_candidates
        gcai_links = validate_gcai_candidates(self, project_id, batch.candidates + batch.replace_candidates, expected_digest)
        validate_feedback_candidates(self, project_id,
            tuple(c for c in batch.candidates if c.candidate_id not in gcai_links), expected_digest)
        if (batch.draft_compositions or batch.intrinsic_reports) and not getattr(
            self, "_allow_synthesis_commit", False
        ):
            raise PersistenceError(
                PersistenceErrorCode.INVALID_BATCH,
                "synthesis artifacts require the synthesis commit API",
            )
        if batch.conflict_runs:
            from ..graph import build_graph
            from ..conflicts.service import _graph_content
            if expected_digest is None or len(batch.conflict_runs) != 1:
                raise PersistenceError(PersistenceErrorCode.INVALID_BATCH, "conflict analysis requires one run and a state digest CAS")
            graph = build_graph(self, project_id,
                max_nodes=max(500, len(self.list_principle_revisions(project_id))),
                max_edges=max(2000, len(self.list_relations(project_id))))
            artifact = batch.conflict_runs[0]
            graph_nodes = {n.revision_id: n for n in graph.nodes}
            graph_edges = {e.relation_id: e for e in graph.edges}
            for analysis in artifact.analyses:
                if any(revision_id not in graph_nodes or not graph_nodes[revision_id].current
                       for revision_id in analysis.revision_ids):
                    raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflict revisions unavailable")
                refs = {r.span_id: r for revision_id in analysis.revision_ids
                        for r in graph_nodes[revision_id].source_refs}
                if tuple(sorted(refs.values(), key=lambda x: x.span_id)) != analysis.source_refs:
                    raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflict source references differ")
                expected_relations = tuple(sorted((edge.relation_id, edge.relation_digest_sha256)
                    for edge in graph_edges.values() if edge.current and edge.status.value not in ("rejected", "obsolete")
                    and {edge.from_revision_id, edge.to_revision_id} == set(analysis.revision_ids)))
                if analysis.relation_refs != expected_relations:
                    raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflict relation references differ")
            if (graph.project_state_digest_sha256 != expected_digest or artifact.input_sha256 != graph.digest_sha256
                    or artifact.graph_content_sha256 != _graph_content(graph)):
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflict graph input mismatch")
            allowed = EntityBatch(conflicts=batch.conflicts, conflict_runs=batch.conflict_runs)
            if batch != allowed:
                raise PersistenceError(PersistenceErrorCode.INVALID_BATCH, "conflict batch cannot mutate graph inputs")
        witness_graph = None
        if batch.conflict_witnesses:
            from ..graph import build_graph
            if expected_digest is None or batch != EntityBatch(conflict_witnesses=batch.conflict_witnesses):
                raise PersistenceError(PersistenceErrorCode.INVALID_BATCH, "witnesses require a dedicated state digest CAS commit")
            witness_graph = build_graph(self, project_id,
                max_nodes=max(500, len(self.list_principle_revisions(project_id))),
                max_edges=max(2000, len(self.list_relations(project_id))))
            if witness_graph.project_state_digest_sha256 != expected_digest:
                raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "witness graph changed")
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
            self._gov_guard_batch(connection, project_id, batch)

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

            for candidate in batch.replace_candidates:
                old = snapshot_maps["candidates"].get((candidate.candidate_id,))
                if old is not None and (old.origin.kind is OriginKind.FEEDBACK or candidate.origin.kind is OriginKind.FEEDBACK):
                    if old.origin != candidate.origin:
                        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH,
                                               "feedback candidate origin is immutable")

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

            self._validate_extraction_references(connection, project_id, batch, gcai_candidate_ids=frozenset(gcai_links))
            for candidate in batch.candidates:
                link = gcai_links.get(candidate.candidate_id)
                if link is not None:
                    raw = canonical_json_bytes(link)
                    connection.execute('INSERT INTO gcai_candidate_links(project_id,candidate_id,canonical_json,digest_sha256) VALUES(?,?,?,?)',
                                       (project_id, candidate.candidate_id, raw, sha256_bytes(raw)))
            self._validate_normalization_references(connection, project_id, batch)
            self._validate_conflict_run_references(connection, project_id, batch)
            self._validate_witness_references(connection, project_id, batch, graph=witness_graph)
            self._validate_synthesis_references(connection, project_id, batch)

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
                    insert_columns = (
                        f"project_id, {key_columns}, sequence, "
                        "digest_sha256, canonical_json, recorded_at"
                    )
                    insert_placeholders = f"?, {placeholders}, ?, ?, ?, ?"
                    insert_values: tuple[object, ...] = (
                        project_id,
                        *item.key_values,
                        item.sequence,
                        item.digest_sha256,
                        item.canonical_bytes,
                        now,
                    )
                    if spec.table == "draft_compositions":
                        insert_columns += ", draft_id"
                        insert_placeholders += ", ?"
                        insert_values += (getattr(item.entity, "draft_id"),)
                    elif spec.table == "intrinsic_validation_reports":
                        insert_columns += ", draft_id, composition_id, draft_content_sha256"
                        insert_placeholders += ", ?, ?, ?"
                        insert_values += (
                            getattr(item.entity, "draft_id"),
                            getattr(item.entity, "composition_id"),
                            getattr(item.entity, "draft_content_sha256"),
                        )
                    connection.execute(
                        f"""
                        INSERT INTO {spec.table}(
                            {insert_columns}
                        ) VALUES ({insert_placeholders})
                        """,
                        insert_values,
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
    # Evaluaciones de evidencia y sugerencias de vacío (CAI-06)
    # ------------------------------------------------------------------
    def _lookup_entity(
        self,
        connection: sqlite3.Connection,
        spec: _EntitySpec,
        project_id: str,
        key_values: tuple[str, ...],
        pending: dict[tuple[str, ...], object],
    ) -> object | None:
        if key_values in pending:
            return pending[key_values]
        row = self._entity_row(connection, spec, project_id, key_values)
        if row is None:
            return None
        return self._load_spec_entity_from_row(spec, row)

    def _require_reference(
        self,
        connection: sqlite3.Connection,
        spec: _EntitySpec,
        project_id: str,
        key_values: tuple[str, ...],
        pending: dict[tuple[str, ...], object],
        label: str,
    ) -> object:
        entity = self._lookup_entity(
            connection, spec, project_id, key_values, pending
        )
        if entity is None:
            raise PersistenceError(
                PersistenceErrorCode.REFERENCE_MISMATCH,
                f"referenced {label} was not found in this project",
            )
        return entity

    def _validate_extraction_references(
        self,
        connection: sqlite3.Connection,
        project_id: str,
        batch: EntityBatch,
        *, gcai_candidate_ids: frozenset[str] = frozenset(),
    ) -> None:
        from ..extraction.models import (
            AssessmentMethod,
            SpanReference,
            candidate_digest,
        )

        candidate_spec = _SPECS_BY_APPEND_ATTR["candidates"]
        span_spec = _SPECS_BY_APPEND_ATTR["evidence_spans"]
        source_spec = _SPECS_BY_APPEND_ATTR["sources"]
        revision_spec = _SPECS_BY_APPEND_ATTR["document_revisions"]

        pending_candidates: dict[tuple[str, ...], object] = {
            (item.candidate_id,): item
            for item in (*batch.candidates, *batch.replace_candidates)
        }
        pending_spans: dict[tuple[str, ...], object] = {
            (item.span_id,): item for item in batch.evidence_spans
        }
        pending_sources: dict[tuple[str, ...], object] = {
            (item.source_id, item.source_revision): item for item in batch.sources
        }
        pending_revisions: dict[tuple[str, ...], object] = {
            (item.document_id, item.revision_id): item
            for item in batch.document_revisions
        }

        # Candidatos respaldados por evidencia: sus spans deben existir en el proyecto.
        for candidate in (*batch.candidates, *batch.replace_candidates):
            inferred = candidate.origin.kind in (
                OriginKind.DOCUMENT_IMPLICIT,
                OriginKind.VALUE_INDUCTION,
            )
            if inferred and not candidate.origin.evidence_span_ids and candidate.candidate_id not in gcai_candidate_ids:
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "inferred candidate requires at least one evidence span",
                )
            if (
                candidate.origin.kind is OriginKind.VALUE_INDUCTION
                and candidate.suggested_modality is not None
            ):
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_ENTITY,
                    "value induction candidate cannot suggest a modality",
                )
            if (
                candidate.origin.kind is OriginKind.VALUE_INDUCTION
                and candidate.suggested_type is not ContentType.VALUE
            ):
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_ENTITY,
                    "value induction candidate must suggest the value type",
                )
            for span_id in candidate.origin.evidence_span_ids:
                span = self._require_reference(
                    connection, span_spec, project_id, (span_id,),
                    pending_spans, "evidence span",
                )
                self._require_reference(
                    connection, source_spec, project_id,
                    (span.source_id, span.source_revision), pending_sources,
                    "span source revision",
                )

        for assessment in batch.evidence_assessments:
            candidate = self._require_reference(
                connection, candidate_spec, project_id,
                (assessment.candidate_id,), pending_candidates, "candidate",
            )
            assert isinstance(candidate, Candidate)
            if candidate_digest(candidate) != assessment.candidate_digest_sha256:
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "assessment references a stale candidate version",
                )
            if not assessment.run_id:
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "assessment run reference is invalid",
                )
            if self._run_row(connection, project_id, assessment.run_id) is None:
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "assessment verification run was not found",
                )
            if assessment.provider_run_id is not None:
                if (
                    self._run_row(connection, project_id, assessment.provider_run_id)
                    is None
                ):
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "assessment provider run was not found",
                    )
            referenced_span_ids: list[str] = []
            for ref in assessment.spans:
                assert isinstance(ref, SpanReference)
                span = self._require_reference(
                    connection, span_spec, project_id, (ref.span_id,),
                    pending_spans, "assessment span",
                )
                if canonical_sha256(span.to_dict()) != ref.span_digest_sha256:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "assessment span digest is stale",
                    )
                if (
                    span.source_id, span.source_revision, span.document_id,
                    span.revision_id,
                ) != (
                    ref.source_id, ref.source_revision, ref.document_id,
                    ref.revision_id,
                ):
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "assessment span identity differs from stored span",
                    )
                revision = self._require_reference(
                    connection, revision_spec, project_id,
                    (ref.document_id, ref.revision_id), pending_revisions,
                    "assessment document revision",
                )
                if canonical_sha256(revision.to_dict()) != ref.revision_digest_sha256:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "assessment document revision digest is stale",
                    )
                self._require_reference(
                    connection, source_spec, project_id,
                    (ref.source_id, ref.source_revision), pending_sources,
                    "assessment source revision",
                )
                referenced_span_ids.append(ref.span_id)
            if set(referenced_span_ids) != set(candidate.origin.evidence_span_ids):
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "assessment spans do not match candidate evidence",
                )
            if (
                assessment.method is AssessmentMethod.DETERMINISTIC
                and assessment.provider_id is not None
            ):
                raise PersistenceError(
                    PersistenceErrorCode.INVALID_ENTITY,
                    "deterministic assessment cannot reference a provider",
                )

        for suggestion in batch.gap_suggestions:
            if self._run_row(connection, project_id, suggestion.run_id) is None:
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "gap suggestion run was not found",
                )
            for inspected in suggestion.inspected_sources:
                source = self._require_reference(
                    connection, source_spec, project_id,
                    (inspected.source_id, inspected.source_revision),
                    pending_sources, "inspected source",
                )
                if canonical_sha256(source.to_dict()) != inspected.source_digest_sha256:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "gap inspected source digest is stale",
                    )
                revision = self._require_reference(
                    connection, revision_spec, project_id,
                    (inspected.document_id, inspected.revision_id),
                    pending_revisions, "inspected document revision",
                )
                if canonical_sha256(revision.to_dict()) != inspected.revision_digest_sha256:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "gap inspected revision digest is stale",
                    )
                if (
                    source.document_id != inspected.document_id
                    or revision.source_id != inspected.source_id
                    or revision.source_revision != inspected.source_revision
                ):
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "gap inspected source and revision differ",
                    )

    def _validate_normalization_references(
        self,
        connection: sqlite3.Connection,
        project_id: str,
        batch: EntityBatch,
    ) -> None:
        from ..normalization.lexical import ALGORITHM_VERSION, exact_fingerprint, normalize_search

        if not batch.normalization_runs:
            return
        candidate_spec = _SPECS_BY_APPEND_ATTR["candidates"]
        span_spec = _SPECS_BY_APPEND_ATTR["evidence_spans"]
        source_spec = _SPECS_BY_APPEND_ATTR["sources"]
        revision_spec = _SPECS_BY_APPEND_ATTR["document_revisions"]
        assessment_spec = _SPECS_BY_APPEND_ATTR["evidence_assessments"]
        pending_candidates = {(item.candidate_id,): item for item in (*batch.candidates, *batch.replace_candidates)}
        pending_spans = {(item.span_id,): item for item in batch.evidence_spans}
        pending_sources = {(item.source_id, item.source_revision): item for item in batch.sources}
        pending_revisions = {(item.document_id, item.revision_id): item for item in batch.document_revisions}
        pending_assessments = {(item.assessment_id,): item for item in batch.evidence_assessments}

        for artifact in batch.normalization_runs:
            run_row = self._run_row(connection, project_id, artifact.run_id)
            if run_row is None:
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "normalization run was not found")
            run = self._decode_run_row(run_row, project_id=project_id, run_id=artifact.run_id)
            if (run.kind != "candidate-normalization" or run.status is not RunStatus.RUNNING or
                    (run.input_sha256, run.config_sha256, run.policy_sha256) !=
                    (artifact.input_sha256, artifact.config_sha256, artifact.policy_sha256)):
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "normalization run identity or digests differ")
            for view in artifact.views:
                candidate = self._require_reference(
                    connection, candidate_spec, project_id, (view.candidate_id,),
                    pending_candidates, "normalization candidate",
                )
                assert isinstance(candidate, Candidate)
                if canonical_sha256(candidate.to_dict()) != view.candidate_digest_sha256:
                    raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "normalization candidate version changed")
                if (
                    view.original_statement != candidate.suggested_statement
                    or view.search_statement != normalize_search(candidate.suggested_statement)
                    or view.algorithm_version != ALGORITHM_VERSION
                    or view.fingerprint_sha256 != exact_fingerprint(candidate, language=view.language)
                    or view.content_type != (candidate.suggested_type.value if candidate.suggested_type else None)
                    or view.modality != (candidate.suggested_modality.value if candidate.suggested_modality else None)
                    or view.scope != candidate.suggested_scope
                    or view.conditions != candidate.conditions
                    or view.exceptions != candidate.exceptions
                    or view.doubts != candidate.doubts
                    or view.origin_kind != candidate.origin.kind.value
                    or view.candidate_status != candidate.status.value
                    or view.rationale != candidate.rationale
                ):
                    raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "normalization view differs from candidate")
                if tuple(ref.span_id for ref in view.sources) != tuple(sorted(candidate.origin.evidence_span_ids)):
                    raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "normalization omitted candidate evidence")
                for ref in view.sources:
                    span = self._require_reference(
                        connection, span_spec, project_id, (ref.span_id,),
                        pending_spans, "normalization evidence span",
                    )
                    source = self._require_reference(
                        connection, source_spec, project_id,
                        (ref.source_id, ref.source_revision), pending_sources,
                        "normalization source revision",
                    )
                    revision = self._require_reference(
                        connection, revision_spec, project_id,
                        (ref.document_id, ref.revision_id), pending_revisions,
                        "normalization document revision",
                    )
                    if (
                        (span.source_id, span.source_revision, span.document_id, span.revision_id) !=
                        (ref.source_id, ref.source_revision, ref.document_id, ref.revision_id)
                        or canonical_sha256(span.to_dict()) != ref.span_digest_sha256
                        or canonical_sha256(source.to_dict()) != ref.source_digest_sha256
                        or canonical_sha256(revision.to_dict()) != ref.revision_digest_sha256
                    ):
                        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "normalization source lineage changed")
                for ref in view.assessments:
                    assessment = self._require_reference(
                        connection, assessment_spec, project_id, (ref.assessment_id,),
                        pending_assessments, "normalization assessment",
                    )
                    if (
                        assessment.candidate_id != view.candidate_id
                        or assessment.candidate_digest_sha256 != view.candidate_digest_sha256
                        or assessment.digest_sha256 != ref.digest_sha256
                        or assessment.verdict.value != ref.verdict
                    ):
                        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "normalization assessment lineage changed")

    def get_evidence_assessment(
        self, project_id: str, assessment_id: str
    ) -> EvidenceAssessment:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["evidence_assessments"],
            project_id,
            (assessment_id,),
        )
        assert isinstance(entity, EvidenceAssessment)
        return entity

    def list_evidence_assessments(
        self,
        project_id: str,
        *,
        candidate_id: str | None = None,
        source_id: str | None = None,
        run_id: str | None = None,
    ) -> tuple[EvidenceAssessment, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["evidence_assessments"], project_id
        )
        records = tuple(
            item for item in items if isinstance(item, EvidenceAssessment)
        )
        return tuple(
            item
            for item in records
            if (candidate_id is None or item.candidate_id == candidate_id)
            and (source_id is None or any(span.source_id == source_id for span in item.spans))
            and (
                run_id is None
                or item.run_id == run_id
                or item.provider_run_id == run_id
            )
        )

    def append_evidence_assessment(
        self,
        project_id: str,
        assessment: EvidenceAssessment,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState:
        return self.commit(
            project_id,
            EntityBatch(evidence_assessments=(assessment,)),
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    def get_gap_suggestion(self, project_id: str, gap_id: str) -> GapSuggestion:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["gap_suggestions"], project_id, (gap_id,)
        )
        assert isinstance(entity, GapSuggestion)
        return entity

    def list_gap_suggestions(
        self,
        project_id: str,
        *,
        run_id: str | None = None,
        topic: str | None = None,
        coverage: str | None = None,
        source_id: str | None = None,
    ) -> tuple[GapSuggestion, ...]:
        from ..extraction.models import GapCoverage

        coverage_value: GapCoverage | None = None
        if coverage is not None:
            coverage_value = (
                coverage if isinstance(coverage, GapCoverage) else GapCoverage(coverage)
            )
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["gap_suggestions"], project_id
        )
        return tuple(
            item
            for item in items
            if isinstance(item, GapSuggestion)
            and (run_id is None or item.run_id == run_id)
            and (topic is None or item.topic == topic)
            and (coverage_value is None or item.coverage is coverage_value)
            and (
                source_id is None
                or any(
                    inspected.source_id == source_id
                    for inspected in item.inspected_sources
                )
            )
        )

    def append_gap_suggestion(
        self,
        project_id: str,
        suggestion: GapSuggestion,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState:
        return self.commit(
            project_id,
            EntityBatch(gap_suggestions=(suggestion,)),
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    def _validate_conflict_run_references(self, connection, project_id, batch):
        for artifact in batch.conflict_runs:
            row = self._run_row(connection, project_id, artifact.run_id)
            if row is None:
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflict run missing")
            run = self._decode_run_row(row, project_id=project_id, run_id=artifact.run_id)
            if (run.kind != "conflict-analysis" or run.status is not RunStatus.RUNNING or
                (run.input_sha256, run.config_sha256, run.policy_sha256) !=
                (artifact.input_sha256, artifact.config_sha256, artifact.policy_sha256)):
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflict run mismatch")
            records = {x.conflict_id: x for x in batch.conflicts}
            if set(records) != {analysis.conflict_id for analysis in artifact.analyses}:
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflict records differ from analysis")
            for analysis in artifact.analyses:
                record = records.get(analysis.conflict_id)
                if (record is None or record.revision_ids != analysis.revision_ids or
                    record.kind != analysis.kind or record.status.value != "suspected" or
                    record.severity != analysis.severity or record.applicability != analysis.applicability or
                    record.options != tuple(item.action for item in analysis.suggestions) or
                    record.uncertainty_notes != "Hallazgo provisional; compatibilidad y autoridad no verificadas." or
                    record.witness_condition is not None or record.resolution_summary is not None):
                    raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflict record mismatch")
                for revision_id, digest in zip(analysis.revision_ids, analysis.revision_digests):
                    revision = self._require_reference(connection, _SPECS_BY_APPEND_ATTR["revisions"], project_id, (revision_id,), {}, "conflict revision")
                    if canonical_sha256(revision.to_dict()) != digest:
                        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "conflict revision mismatch")

    def _validate_witness_references(self, connection, project_id, batch, *, graph=None):
        if not batch.conflict_witnesses:
            return
        from ..conflicts.service import _graph_content
        from ..conflicts.witness import verify_witness
        if graph is None:
            raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "witness graph required")
        for record in batch.conflict_witnesses:
            if record.schema_version != '1.1':
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "new witnesses require verifiable assumptions")
            artifact = self._require_reference(connection, _SPECS_BY_APPEND_ATTR["conflict_runs"],
                project_id, (record.run_id,), {}, "witness analysis run")
            run_row = self._run_row(connection, project_id, record.run_id)
            if run_row is None:
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "witness run missing")
            run = self._decode_run_row(run_row, project_id=project_id, run_id=record.run_id)
            if (run.kind != "conflict-analysis" or run.status is not RunStatus.COMPLETED or
                (run.input_sha256, run.config_sha256, run.policy_sha256) !=
                (artifact.input_sha256, artifact.config_sha256, artifact.policy_sha256) or
                not any(item.artifact_type == "conflict-run" and item.artifact_id == record.run_id and
                        item.digest_sha256 == artifact.digest_sha256 for item in run.outputs) or
                artifact.graph_content_sha256 != _graph_content(graph)):
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "witness run is incomplete or historical")
            analysis = next((a for a in artifact.analyses if a.analysis_id == record.witness.analysis_id), None)
            if analysis is None or analysis.revision_ids != record.witness.revision_ids:
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "witness analysis mismatch")
            try:
                checked = verify_witness(analysis, graph, scope=record.witness.scope,
                    facts=record.base_facts, predicates=record.witness.predicates,
                    condition_truth={(rid, clause): truth for rid, clause, truth in record.condition_truth},
                    exception_truth={(rid, clause): truth for rid, clause, truth in record.exception_truth})
            except (ValueError, TypeError) as exc:
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "invalid witness assumptions") from exc
            if checked != record.witness:
                raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "witness differs from verified assumptions")

    def get_conflict_witness(self, project_id: str, witness_id: str) -> WitnessRecord:
        entity = self._get_one(_SPECS_BY_APPEND_ATTR["conflict_witnesses"], project_id, (witness_id,))
        assert isinstance(entity, WitnessRecord)
        return entity

    def list_conflict_witnesses(self, project_id: str, *, run_id: str | None = None,
                                analysis_id: str | None = None) -> tuple[WitnessRecord, ...]:
        items = self._list_filtered(_SPECS_BY_APPEND_ATTR["conflict_witnesses"], project_id)
        return tuple(x for x in items if (run_id is None or x.run_id == run_id)
                     and (analysis_id is None or x.witness.analysis_id == analysis_id))

    def get_conflict_run(self, project_id: str, run_id: str) -> ConflictRun:
        entity = self._get_one(_SPECS_BY_APPEND_ATTR["conflict_runs"], project_id, (run_id,))
        assert isinstance(entity, ConflictRun)
        return entity

    def list_conflict_runs(self, project_id: str) -> tuple[ConflictRun, ...]:
        return tuple(self._list_filtered(_SPECS_BY_APPEND_ATTR["conflict_runs"], project_id))

    def get_normalization_run(
        self, project_id: str, run_id: str
    ) -> NormalizationRun:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["normalization_runs"], project_id, (run_id,)
        )
        assert isinstance(entity, NormalizationRun)
        return entity

    def list_normalization_runs(
        self,
        project_id: str,
        *,
        candidate_id: str | None = None,
        source_id: str | None = None,
        scope: str | None = None,
        modality: str | None = None,
        status: str | None = None,
    ) -> tuple[NormalizationRun, ...]:
        items = self._list_filtered(_SPECS_BY_APPEND_ATTR["normalization_runs"], project_id)
        return tuple(
            item for item in items
            if isinstance(item, NormalizationRun)
            and (status is None or (status == "review_required" and bool(item.pairs or item.clusters or item.atomizations)))
            and any(
                (candidate_id is None or view.candidate_id == candidate_id)
                and (source_id is None or any(ref.source_id == source_id for ref in view.sources))
                and (scope is None or view.scope == scope)
                and (modality is None or view.modality == modality)
                for view in item.views
            )
            if item.views or all(value is None for value in (candidate_id, source_id, scope, modality))
        )

    def append_normalization_run(
        self,
        project_id: str,
        result: NormalizationRun,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ) -> RepositoryState:
        return self.commit(
            project_id, EntityBatch(normalization_runs=(result,)),
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    # ------------------------------------------------------------------
    # Synthesis compositions and intrinsic validation reports (CAI-11)
    # ------------------------------------------------------------------
    def _validate_synthesis_references(
        self,
        connection: sqlite3.Connection,
        project_id: str,
        batch: EntityBatch,
    ) -> None:
        if not batch.draft_compositions and not batch.intrinsic_reports:
            return
        from ..synthesis.models import (
            CompositionBasis,
            draft_content_digest,
            legacy_draft_content_digest,
        )

        allowed = EntityBatch(
            drafts=batch.drafts,
            draft_compositions=batch.draft_compositions,
            intrinsic_reports=batch.intrinsic_reports,
        )
        if batch != allowed:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_BATCH,
                "synthesis artifacts cannot be mixed with unrelated mutations",
            )
        if batch.draft_compositions and not batch.drafts:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_BATCH,
                "a new composition requires its new draft in the same batch",
            )
        if any(
            draft.status.value in ("validated", "ready_for_ratification")
            for draft in batch.drafts
        ):
            raise PersistenceError(
                PersistenceErrorCode.REFERENCE_MISMATCH,
                "synthesis cannot create a validated or ratifiable draft",
            )

        draft_spec = _SPECS_BY_APPEND_ATTR["drafts"]
        comp_spec = _SPECS_BY_APPEND_ATTR["draft_compositions"]
        report_spec = _SPECS_BY_APPEND_ATTR["intrinsic_reports"]
        revision_spec = _SPECS_BY_APPEND_ATTR["revisions"]
        principle_spec = _SPECS_BY_APPEND_ATTR["principles"]
        span_spec = _SPECS_BY_APPEND_ATTR["evidence_spans"]
        source_spec = _SPECS_BY_APPEND_ATTR["sources"]
        document_spec = _SPECS_BY_APPEND_ATTR["document_revisions"]

        pending_drafts = {(item.draft_id,): item for item in batch.drafts}
        pending_comps = {(item.composition_id,): item for item in batch.draft_compositions}
        pending_reports = {(item.report_id,): item for item in batch.intrinsic_reports}
        pending_spans = {(item.span_id,): item for item in batch.evidence_spans}
        pending_sources = {
            (item.source_id, item.source_revision): item for item in batch.sources
        }
        pending_documents = {
            (item.document_id, item.revision_id): item for item in batch.document_revisions
        }

        def lookup(spec: _EntitySpec, key: tuple[str, ...], pending: dict[tuple[str, ...], object]) -> object | None:
            return self._lookup_entity(connection, spec, project_id, key, pending)

        revisions = tuple(
            item
            for item in self._fetch_all(connection, revision_spec, project_id)
            if isinstance(item, PrincipleRevision)
        )
        revisions_by_id = {item.revision_id: item for item in revisions}
        principles = {item.principle_id for item in self._fetch_all(connection, principle_spec, project_id)}
        children = {
            item.parent_revision_id
            for item in revisions
            if item.parent_revision_id is not None
        }
        all_approved_current = tuple(
            sorted(
                item.revision_id
                for item in revisions
                if item.review_status.value == "approved"
                and item.revision_id not in children
            )
        )

        def check_source_refs(entry: object, refs: tuple[object, ...]) -> None:
            for ref in refs:
                span = lookup(span_spec, (ref.span_id,), pending_spans)
                source = lookup(
                    source_spec, (ref.source_id, ref.source_revision), pending_sources
                )
                document = lookup(
                    document_spec, (ref.document_id, ref.revision_id), pending_documents
                )
                if span is None or source is None or document is None:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "composition provenance source reference is missing",
                    )
                assert isinstance(span, EvidenceSpan)
                assert isinstance(source, SourceRecord)
                assert isinstance(document, DocumentRevision)
                if (
                    canonical_sha256(span.to_dict()) != ref.span_digest_sha256
                    or canonical_sha256(source.to_dict()) != ref.source_digest_sha256
                    or canonical_sha256(document.to_dict()) != ref.revision_digest_sha256
                    or (span.source_id, span.source_revision, span.document_id, span.revision_id)
                    != (ref.source_id, ref.source_revision, ref.document_id, ref.revision_id)
                    or source.document_id != document.document_id
                    or document.source_id != source.source_id
                    or document.source_revision != source.source_revision
                ):
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "composition provenance source reference is stale or inconsistent",
                    )

        for composition in batch.draft_compositions:
            if composition.project_id != project_id:
                raise PersistenceError(
                    PersistenceErrorCode.PROJECT_MISMATCH,
                    "composition belongs to another project",
                )
            draft = lookup(draft_spec, (composition.draft_id,), pending_drafts)
            if draft is None:
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "composition draft was not found",
                )
            assert isinstance(draft, ConstitutionDraft)
            if (
                draft.project_id != project_id
                or draft.policy_ref != composition.policy_ref
                or draft.manifest != composition.manifest
                or draft.parent_release_id != composition.configuration.parent_release_id
                or (
                    composition.configuration.draft_id is not None
                    and composition.configuration.draft_id != draft.draft_id
                )
                or draft_content_digest(draft, composition.sections)
                != composition.draft_content_sha256
            ):
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "composition does not match its exact draft content or policy",
                )
            if composition.configuration.selection_mode.value == "all_approved_current":
                if composition.selected_revision_ids != all_approved_current:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "all_approved_current composition selection is stale",
                    )

            comp_revision_keys: set[tuple[str, str, str, str]] = set()
            for item in composition.revisions:
                revision = revisions_by_id.get(item.revision_id)
                if revision is None or revision.principle_id not in principles:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "composition revision or principle was not found",
                    )
                if revision.revision_id in children:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "composition may include only current revisions",
                    )
                if revision.review_status.value != "approved":
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "composition may include only approved revisions",
                    )
                if (
                    revision.principle_id != item.principle_id
                    or canonical_sha256(revision.to_dict()) != item.revision_digest_sha256
                    or type(revision).__name__ != "PrincipleRevision"
                ):
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "composition revision digest or identity is stale",
                    )
                from ..synthesis.models import classify_content_type

                if classify_content_type(revision.type) is not item.section:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "composition revision section is not canonical",
                    )
                comp_revision_keys.add(
                    (
                        item.principle_id,
                        item.revision_id,
                        item.revision_digest_sha256,
                        item.section.value,
                    )
                )

            approved_entries: set[tuple[str, str, str, str]] = set()
            seen_revision_entries: set[str] = set()
            for section in composition.sections:
                for entry in section.entries:
                    if entry.basis is not CompositionBasis.APPROVED_REVISION:
                        continue
                    assert entry.revision_id is not None and entry.principle_id is not None
                    if entry.revision_id in seen_revision_entries:
                        raise PersistenceError(
                            PersistenceErrorCode.REFERENCE_MISMATCH,
                            "duplicate approved composition entry",
                        )
                    seen_revision_entries.add(entry.revision_id)
                    revision = revisions_by_id.get(entry.revision_id)
                    if revision is None:
                        raise PersistenceError(
                            PersistenceErrorCode.REFERENCE_MISMATCH,
                            "composition entry revision was not found",
                        )
                    expected_pairs = (
                        (revision.principle_id, entry.principle_id),
                        (revision.text, entry.text),
                        (revision.type, entry.content_type),
                        (revision.modality, entry.modality),
                        (revision.language, entry.language),
                        (revision.scope, entry.scope),
                        (revision.conditions, entry.conditions),
                        (revision.exceptions, entry.exceptions),
                        (revision.authority_ref, entry.authority_ref),
                        (revision.origin.kind, entry.origin_kind),
                        (revision.label, entry.label),
                        (revision.title, entry.title),
                        (
                            tuple(sorted(revision.origin.evidence_span_ids)),
                            tuple(sorted(entry.origin_span_ids)),
                        ),
                        (canonical_sha256(revision.to_dict()), entry.revision_digest_sha256),
                    )
                    if any(left != right for left, right in expected_pairs):
                        raise PersistenceError(
                            PersistenceErrorCode.REFERENCE_MISMATCH,
                            "composition entry was rewritten or is stale for its revision",
                        )
                    check_source_refs(entry, entry.source_refs)
                    approved_entries.add(
                        (
                            entry.principle_id,
                            entry.revision_id,
                            entry.revision_digest_sha256 or "",
                            section.section.value,
                        )
                    )
            if approved_entries != comp_revision_keys:
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "composition approved entries differ from revision inventory",
                )

        for report in batch.intrinsic_reports:
            if report.project_id != project_id:
                raise PersistenceError(
                    PersistenceErrorCode.PROJECT_MISMATCH,
                    "intrinsic report belongs to another project",
                )
            draft = lookup(draft_spec, (report.draft_id,), pending_drafts)
            if draft is None:
                raise PersistenceError(
                    PersistenceErrorCode.REFERENCE_MISMATCH,
                    "intrinsic report draft was not found",
                )
            assert isinstance(draft, ConstitutionDraft)
            composition = None
            if report.composition_id is not None:
                composition = lookup(
                    comp_spec,
                    (report.composition_id,),
                    pending_comps,
                )
                if composition is None or not isinstance(composition, DraftComposition):
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "intrinsic report composition was not found",
                    )
                initial_synthesis = bool(batch.drafts or batch.draft_compositions)
                mismatches = (
                    composition.project_id != project_id
                    or composition.draft_id != report.draft_id
                    or composition.composition_id != report.composition_id
                    or composition.digest_sha256 != report.composition_digest_sha256
                    or draft_content_digest(draft, composition.sections)
                    != report.draft_content_sha256
                    or composition.configuration.digest_sha256
                    != report.configuration_sha256
                    or composition.configuration.rules_version != report.rules_version
                    or composition.policy_ref != report.policy_ref
                )
                if initial_synthesis:
                    # A brand-new draft/composition must exactly match the
                    # report' frozen content and policy. Revalidation reports
                    # against an older immutable composition may instead record
                    # blocker findings for later draft edits.
                    mismatches = mismatches or (
                        composition.draft_content_sha256 != report.draft_content_sha256
                        or draft.policy_ref != report.policy_ref
                        or draft.manifest != composition.manifest
                        or draft.parent_release_id
                        != composition.configuration.parent_release_id
                    )
                if mismatches:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "intrinsic report does not exactly link its composition, draft, config and policy",
                    )
            else:
                if report.draft_content_sha256 != legacy_draft_content_digest(draft):
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "legacy draft report content digest is stale",
                    )
                if draft.status.value in ("validated", "ready_for_ratification"):
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "legacy draft cannot carry a validated state in synthesis",
                    )

        if batch.drafts:
            pending_report_list = list(batch.intrinsic_reports)
            for draft in batch.drafts:
                reports_for_draft = [
                    item for item in pending_report_list if item.draft_id == draft.draft_id
                ]
                if len(reports_for_draft) != 1:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "a synthesized draft requires exactly one initial intrinsic report",
                    )
                report = reports_for_draft[0]
                expected_status = "blocked" if report.blocked else "reviewable"
                if draft.status.value != expected_status:
                    raise PersistenceError(
                        PersistenceErrorCode.REFERENCE_MISMATCH,
                        "draft status does not match its intrinsic report",
                    )

    def commit_synthesis(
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
        allowed = EntityBatch(
            drafts=batch.drafts,
            draft_compositions=batch.draft_compositions,
            intrinsic_reports=batch.intrinsic_reports,
        )
        if batch != allowed or not (
            batch.draft_compositions or batch.intrinsic_reports
        ):
            raise PersistenceError(
                PersistenceErrorCode.INVALID_BATCH,
                "commit_synthesis accepts only drafts, compositions and intrinsic reports",
            )
        previous = getattr(self, "_allow_synthesis_commit", False)
        self._allow_synthesis_commit = True
        try:
            return self.commit(
                project_id,
                batch,
                expected_revision=expected_revision,
                expected_digest=expected_digest,
            )
        finally:
            self._allow_synthesis_commit = previous

    def get_draft_composition(
        self, project_id: str, composition_id: str
    ) -> DraftComposition:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["draft_compositions"],
            project_id,
            (composition_id,),
        )
        assert isinstance(entity, DraftComposition)
        return entity

    def get_composition(self, project_id: str, composition_id: str) -> DraftComposition:
        return self.get_draft_composition(project_id, composition_id)

    def list_draft_compositions(
        self, project_id: str, *, draft_id: str | None = None
    ) -> tuple[DraftComposition, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["draft_compositions"], project_id
        )
        return tuple(
            item
            for item in items
            if isinstance(item, DraftComposition)
            and (draft_id is None or item.draft_id == draft_id)
        )

    def list_compositions(
        self, project_id: str, *, draft_id: str | None = None
    ) -> tuple[DraftComposition, ...]:
        return self.list_draft_compositions(project_id, draft_id=draft_id)

    def get_intrinsic_validation_report(
        self, project_id: str, report_id: str
    ) -> IntrinsicValidationReport:
        entity = self._get_one(
            _SPECS_BY_APPEND_ATTR["intrinsic_reports"],
            project_id,
            (report_id,),
        )
        assert isinstance(entity, IntrinsicValidationReport)
        return entity

    def get_intrinsic_report(
        self, project_id: str, report_id: str
    ) -> IntrinsicValidationReport:
        return self.get_intrinsic_validation_report(project_id, report_id)

    def list_intrinsic_validation_reports(
        self,
        project_id: str,
        *,
        draft_id: str | None = None,
        composition_id: str | None = None,
        draft_content_sha256: str | None = None,
    ) -> tuple[IntrinsicValidationReport, ...]:
        items = self._list_filtered(
            _SPECS_BY_APPEND_ATTR["intrinsic_reports"], project_id
        )
        return tuple(
            item
            for item in items
            if isinstance(item, IntrinsicValidationReport)
            and (draft_id is None or item.draft_id == draft_id)
            and (composition_id is None or item.composition_id == composition_id)
            and (
                draft_content_sha256 is None
                or item.draft_content_sha256 == draft_content_sha256
            )
        )

    def list_intrinsic_reports(
        self,
        project_id: str,
        *,
        draft_id: str | None = None,
        composition_id: str | None = None,
        draft_content_sha256: str | None = None,
    ) -> tuple[IntrinsicValidationReport, ...]:
        return self.list_intrinsic_validation_reports(
            project_id,
            draft_id=draft_id,
            composition_id=composition_id,
            draft_content_sha256=draft_content_sha256,
        )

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
            if command.kind == 'inference-evaluation':
                # Serialize child run creation with paired-protocol reservation.
                from ..evaluation.repository import _load as load_evaluation
                paired_rows = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='paired_protocol'", (command.project_id,)).fetchall()
                for paired_row in paired_rows:
                    paired = load_evaluation(connection, command.project_id, paired_row['artifact_id'], 'paired_protocol')
                    if command.config_sha256 not in (canonical_sha256(paired['left_config']), canonical_sha256(paired['right_config'])):
                        continue
                    paired_digest = canonical_sha256(paired)
                    try:
                        opening = load_evaluation(connection, command.project_id, 'paired-open-' + paired_digest[:32], 'paired_test_opening')
                    except PersistenceError as exc:
                        if exc.code == PersistenceErrorCode.ENTITY_NOT_FOUND.value:
                            raise PersistenceError(PersistenceErrorCode.SPLIT_ACCESS_DENIED, 'paired gate must open before child run creation') from exc
                        raise
                    if opening['paired_protocol_digest'] != paired_digest or command.run_id not in opening['child_run_ids']:
                        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, 'child run differs from paired opening')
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
