"""Append-only persistence and CAS for CAI-19 inference evaluation artifacts."""
from __future__ import annotations

import sqlite3

from mason.contracts.canonical import canonical_json_bytes, parse_json_object, sha256_bytes

from .errors import PersistenceError, PersistenceErrorCode


def _records():
    # Load inference types only when storage is used, avoiding a provider/store cycle.
    from ..inference.models import (
        EvalRun, InferenceConfig, InferenceTestBinding, PromptCompilation,
        ReflectStep, TargetCallRecord,
    )
    return {
        "inference_configs": ("config_id", InferenceConfig),
        "prompt_compilations": ("compilation_id", PromptCompilation),
        "inference_target_calls": ("call_id", TargetCallRecord),
        "reflect_steps": ("step_id", ReflectStep),
        "eval_runs": ("run_id", EvalRun),
        "inference_test_bindings": ("eval_run_id", InferenceTestBinding),
    }



class InferenceStoreMixin:
    def _prepare_inference_record(self, table: str, project_id: str, record: object):
        if table not in _records():
            raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, "unknown inference table")
        id_attr, cls = _records()[table]
        if not isinstance(record, cls):
            raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, f"expected {cls.__name__}")
        if getattr(record, "project_id", None) != project_id:
            raise PersistenceError(PersistenceErrorCode.PROJECT_MISMATCH, "record belongs to another project")
        raw = canonical_json_bytes(record.to_dict())
        digest = sha256_bytes(raw)
        return table, id_attr, cls, getattr(record, id_attr), raw, digest, project_id

    @staticmethod
    def _insert_inference_record(connection, prepared) -> None:
        table, id_attr, cls, identifier, raw, digest, project_id = prepared
        columns = "project_id, %s, canonical_json, digest_sha256" % id_attr
        if table == "prompt_compilations":
            comp = None
            columns = "project_id, compilation_id, release_id, arm, case_revision_id, canonical_json, digest_sha256"
            # Retrieve metadata from the serialized record already in this helper.
            data = parse_json_object(raw)
            values = (
                project_id,
                identifier,
                data["release_id"],
                data["arm"],
                data["case_revision_id"],
                raw,
                digest,
            )
        elif table == "inference_target_calls":
            data = parse_json_object(raw)
            columns = "project_id, call_id, eval_run_id, arm, case_revision_id, stage, canonical_json, digest_sha256"
            values = (
                project_id,
                identifier,
                data["eval_run_id"],
                data["arm"],
                data["case_revision_id"],
                data["stage"],
                raw,
                digest,
            )
        elif table == "reflect_steps":
            data = parse_json_object(raw)
            columns = "project_id, step_id, eval_run_id, arm, case_revision_id, stage, canonical_json, digest_sha256"
            values = (
                project_id,
                identifier,
                data["eval_run_id"],
                data["arm"],
                data["case_revision_id"],
                data["stage"],
                raw,
                digest,
            )
        elif table == "eval_runs":
            data = parse_json_object(raw)
            columns = "project_id, run_id, protocol_id, canonical_json, digest_sha256"
            values = (project_id, identifier, data["protocol_id"], raw, digest)
        elif table == "inference_test_bindings":
            data = parse_json_object(raw)
            columns = (
                "project_id, protocol_id, eval_run_id, config_digest, case_set_digest, canonical_json, digest_sha256"
            )
            values = (
                project_id,
                data["protocol_id"],
                identifier,
                data["config_digest"],
                data["case_set_digest"],
                raw,
                digest,
            )
        else:
            values = (project_id, identifier, raw, digest)
        try:
            connection.execute(f"INSERT INTO {table}({columns}) VALUES({','.join('?' for _ in values)})", values)
        except sqlite3.IntegrityError as exc:
            raise PersistenceError(
                PersistenceErrorCode.DUPLICATE_ENTITY,
                f"{cls.__name__} {identifier!r} already exists",
            ) from exc

    def _append_inference_record(
        self,
        table: str,
        project_id: str,
        record: object,
        *,
        expected_revision: int | None,
        expected_digest: str | None,
    ):
        prepared = self._prepare_inference_record(table, project_id, record)
        with self._transaction() as connection:
            row = self._require_project_row(connection, project_id)
            self._validate_expected(connection, row, expected_revision, expected_digest)
            self._insert_inference_record(connection, prepared)
            return self._gov_bump(connection, row)

    def _decode_inference_row(self, table: str, project_id: str, row: sqlite3.Row):
        id_attr, cls = _records()[table]
        raw = bytes(row["canonical_json"])
        if sha256_bytes(raw) != row["digest_sha256"]:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{cls.__name__} digest mismatch")
        try:
            data = parse_json_object(raw)
            if canonical_json_bytes(data) != raw:
                raise ValueError("noncanonical record")
            record = cls.from_dict(data)
        except (ValueError, TypeError, KeyError) as exc:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{cls.__name__} cannot be decoded") from exc
        if getattr(record, "project_id", None) != project_id or getattr(record, id_attr, None) != row[id_attr]:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{cls.__name__} identity mismatch")
        if sha256_bytes(canonical_json_bytes(record.to_dict())) != row["digest_sha256"]:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{cls.__name__} is not canonical")
        return record

    def _get_inference_record(self, table: str, project_id: str, identifier: str):
        id_attr, cls = _records()[table]
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            if table == "inference_test_bindings":
                row = connection.execute(
                    "SELECT * FROM inference_test_bindings WHERE project_id=? AND protocol_id=?",
                    (project_id, identifier),
                ).fetchone()
            else:
                row = connection.execute(
                    f"SELECT * FROM {table} WHERE project_id=? AND {id_attr}=?",
                    (project_id, identifier),
                ).fetchone()
            if row is None:
                raise PersistenceError(
                    PersistenceErrorCode.ENTITY_NOT_FOUND,
                    f"{cls.__name__} {identifier!r} was not found",
                )
            return self._decode_inference_row(table, project_id, row)

    def _list_inference_records(self, table: str, project_id: str, **filters):
        id_attr, _ = _records()[table]
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            rows = connection.execute(
                f"SELECT * FROM {table} WHERE project_id=? ORDER BY {id_attr}",
                (project_id,),
            ).fetchall()
            records = [self._decode_inference_row(table, project_id, row) for row in rows]
        if not filters:
            return tuple(records)
        return tuple(
            item
            for item in records
            if all(getattr(item, name, None) == value for name, value in filters.items())
        )

    # -- inference configs ------------------------------------------------
    def append_inference_config(self, project_id, config, *, expected_revision=None, expected_digest=None):
        return self._append_inference_record(
            "inference_configs",
            project_id,
            config,
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    def get_inference_config(self, project_id, config_id):
        return self._get_inference_record("inference_configs", project_id, config_id)

    def list_inference_configs(self, project_id):
        return self._list_inference_records("inference_configs", project_id)

    # -- prompt compilations ----------------------------------------------
    def append_prompt_compilation(self, project_id, compilation, *, expected_revision=None, expected_digest=None):
        return self._append_inference_record(
            "prompt_compilations",
            project_id,
            compilation,
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    def get_prompt_compilation(self, project_id, compilation_id):
        return self._get_inference_record("prompt_compilations", project_id, compilation_id)

    def list_prompt_compilations(self, project_id, *, release_id=None, arm=None, case_revision_id=None):
        filters = {
            key: value
            for key, value in (
                ("release_id", release_id),
                ("arm", arm),
                ("case_revision_id", case_revision_id),
            )
            if value is not None
        }
        return self._list_inference_records("prompt_compilations", project_id, **filters)

    # -- target calls / responses -----------------------------------------
    def append_target_call(self, project_id, call, *, expected_revision=None, expected_digest=None):
        return self._append_inference_record(
            "inference_target_calls",
            project_id,
            call,
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    def get_target_call(self, project_id, call_id):
        return self._get_inference_record("inference_target_calls", project_id, call_id)

    def list_target_calls(
        self,
        project_id,
        *,
        eval_run_id=None,
        arm=None,
        case_revision_id=None,
        stage=None,
        status=None,
    ):
        filters = {
            key: value
            for key, value in (
                ("eval_run_id", eval_run_id),
                ("arm", arm),
                ("case_revision_id", case_revision_id),
                ("stage", stage),
                ("status", status),
            )
            if value is not None
        }
        return self._list_inference_records("inference_target_calls", project_id, **filters)

    # -- reflect steps -----------------------------------------------------
    def append_reflect_step(self, project_id, step, *, expected_revision=None, expected_digest=None):
        return self._append_inference_record(
            "reflect_steps",
            project_id,
            step,
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    def get_reflect_step(self, project_id, step_id):
        return self._get_inference_record("reflect_steps", project_id, step_id)

    def list_reflect_steps(self, project_id, *, eval_run_id=None, arm=None, case_revision_id=None, stage=None):
        filters = {
            key: value
            for key, value in (
                ("eval_run_id", eval_run_id),
                ("arm", arm),
                ("case_revision_id", case_revision_id),
                ("stage", stage),
            )
            if value is not None
        }
        return self._list_inference_records("reflect_steps", project_id, **filters)

    # -- eval runs ---------------------------------------------------------
    def append_eval_run(self, project_id, run, *, expected_revision=None, expected_digest=None):
        return self._append_inference_record(
            "eval_runs",
            project_id,
            run,
            expected_revision=expected_revision,
            expected_digest=expected_digest,
        )

    def get_eval_run(self, project_id, run_id):
        return self._get_inference_record("eval_runs", project_id, run_id)

    def list_eval_runs(self, project_id, *, protocol_id=None, split=None, status=None):
        filters = {
            key: value
            for key, value in (
                ("protocol_id", protocol_id),
                ("split", split),
                ("status", status),
            )
            if value is not None
        }
        return self._list_inference_records("eval_runs", project_id, **filters)

    # -- test bindings -----------------------------------------------------
    def bind_inference_test_run(
        self,
        project_id,
        binding,
        *,
        expected_revision=None,
        expected_digest=None,
    ):
        if not isinstance(binding, _records()["inference_test_bindings"][1]):
            raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, "expected InferenceTestBinding")
        prepared = self._prepare_inference_record("inference_test_bindings", project_id, binding)
        with self._transaction() as connection:
            row = self._require_project_row(connection, project_id)
            self._validate_expected(connection, row, expected_revision, expected_digest)
            opening = connection.execute(
                "SELECT canonical_json, digest_sha256 FROM evaluation_test_openings WHERE project_id=? AND protocol_id=?",
                (project_id, binding.protocol_id),
            ).fetchone()
            if opening is None:
                raise PersistenceError(PersistenceErrorCode.INVALID_TRANSITION, "test was not opened for this protocol")
            raw_opening = bytes(opening["canonical_json"])
            if sha256_bytes(raw_opening) != opening["digest_sha256"]:
                raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, "test opening digest mismatch")
            try:
                data = parse_json_object(raw_opening)
            except Exception as exc:
                raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, "test opening cannot be decoded") from exc
            if (
                data.get("record_type") != "evaluation_test_opening"
                or data.get("project_id") != project_id
                or data.get("protocol_id") != binding.protocol_id
                or data.get("protocol_digest") != binding.protocol_digest
                or data.get("dataset_id") != binding.dataset_id
                or data.get("dataset_digest") != binding.dataset_digest
                or data.get("actor_id") != binding.actor_id
            ):
                raise PersistenceError(PersistenceErrorCode.SPLIT_ACCESS_DENIED, "test binding does not match opening")
            existing_protocol = connection.execute(
                "SELECT eval_run_id, config_digest, case_set_digest, digest_sha256 FROM inference_test_bindings WHERE project_id=? AND protocol_id=?",
                (project_id, binding.protocol_id),
            ).fetchone()
            if existing_protocol is not None:
                raise PersistenceError(PersistenceErrorCode.DUPLICATE_ENTITY, "test opening is already bound to an EvalRun")
            existing_run = connection.execute(
                "SELECT protocol_id FROM inference_test_bindings WHERE project_id=? AND eval_run_id=?",
                (project_id, binding.eval_run_id),
            ).fetchone()
            if existing_run is not None:
                raise PersistenceError(PersistenceErrorCode.SPLIT_ACCESS_DENIED, "EvalRun is already bound to another test opening")
            self._insert_inference_record(connection, prepared)
            return self._gov_bump(connection, row)

    def get_inference_test_binding(self, project_id, protocol_id):
        return self._get_inference_record("inference_test_bindings", project_id, protocol_id)

    def get_inference_test_binding_for_run(self, project_id, eval_run_id):
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            row = connection.execute(
                "SELECT * FROM inference_test_bindings WHERE project_id=? AND eval_run_id=?",
                (project_id, eval_run_id),
            ).fetchone()
            if row is None:
                raise PersistenceError(PersistenceErrorCode.ENTITY_NOT_FOUND, "inference test binding was not found")
            return self._decode_inference_row("inference_test_bindings", project_id, row)
