"""Append-only persistence of CAI-18 judgments, labels and reports.

Las operaciones se mezclan en ``SQLiteStore``. No importan modelos pesados ni
proveedores en tiempo de importación; cada método abre una transacción y exige
CAS de revisión/digest del proyecto. Toda escritura incrementa la revisión.
"""

from __future__ import annotations

import sqlite3

from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes

from .errors import PersistenceError, PersistenceErrorCode

_TABLES = {
    "judgment_runs": ("run_id", "JudgmentRun"),
    "principle_judgments": ("judgment_id", "PrincipleJudgment"),
    "ab_comparisons": ("comparison_id", "ABComparison"),
    "human_calibration_labels": ("label_id", "HumanCalibrationLabel"),
    "judgment_reports": ("report_id", "JudgmentReport"),
}


def _record_cls(name: str):
    from ..evaluation import judges, judgments, calibration, metrics

    classes = {
        "JudgmentRun": judgments.JudgmentRun,
        "PrincipleJudgment": judges.PrincipleJudgment,
        "ABComparison": judges.ABComparison,
        "HumanCalibrationLabel": calibration.HumanCalibrationLabel,
        "JudgmentReport": metrics.JudgmentReport,
    }
    return classes[name]


class JudgmentStoreMixin:
    def _prepare_judgment_record(self, table: str, project_id: str, record: object):
        if table not in _TABLES:
            raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, "unknown judgment table")
        identifier_attr, cls_name = _TABLES[table]
        cls = _record_cls(cls_name)
        if not isinstance(record, cls):
            raise PersistenceError(PersistenceErrorCode.INVALID_ENTITY, f"expected {cls_name}")
        if getattr(record, "project_id", None) != project_id:
            raise PersistenceError(PersistenceErrorCode.PROJECT_MISMATCH, "record belongs to another project")
        data = record.to_dict()
        raw = canonical_json_bytes(data)
        digest = sha256_bytes(raw)
        identifier = getattr(record, identifier_attr)
        return table, identifier_attr, cls_name, identifier, raw, digest, project_id

    @staticmethod
    def _insert_judgment_record(connection, prepared) -> None:
        table, identifier_attr, cls_name, identifier, raw, digest, project_id = prepared
        try:
            connection.execute(
                f"INSERT INTO {table}(project_id,{identifier_attr},canonical_json,digest_sha256) VALUES(?,?,?,?)",
                (project_id, identifier, raw, digest),
            )
        except sqlite3.IntegrityError as exc:
            raise PersistenceError(
                PersistenceErrorCode.DUPLICATE_ENTITY,
                f"{cls_name} {identifier!r} already exists",
            ) from exc

    def _append_judgment_record(
        self,
        table: str,
        project_id: str,
        record: object,
        *,
        expected_revision: int | None,
        expected_digest: str | None,
    ):
        prepared = self._prepare_judgment_record(table, project_id, record)
        with self._transaction() as connection:
            row = self._require_project_row(connection, project_id)
            self._validate_expected(connection, row, expected_revision, expected_digest)
            self._insert_judgment_record(connection, prepared)
            return self._gov_bump(connection, row)

    def append_judgment_result(
        self,
        project_id: str,
        judgment_run,
        record,
        *,
        expected_revision: int | None = None,
        expected_digest: str | None = None,
    ):
        """Inserta run y artefacto en una única transacción CAS."""

        record_cls = type(record)
        if record_cls is _record_cls("PrincipleJudgment"):
            artifact_table = "principle_judgments"
        elif record_cls is _record_cls("ABComparison"):
            artifact_table = "ab_comparisons"
        else:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_ENTITY,
                "expected PrincipleJudgment or ABComparison",
            )
        run_prepared = self._prepare_judgment_record(
            "judgment_runs", project_id, judgment_run
        )
        artifact_prepared = self._prepare_judgment_record(
            artifact_table, project_id, record
        )
        with self._transaction() as connection:
            row = self._require_project_row(connection, project_id)
            self._validate_expected(connection, row, expected_revision, expected_digest)
            self._insert_judgment_record(connection, run_prepared)
            self._insert_judgment_record(connection, artifact_prepared)
            return self._gov_bump(connection, row)

    def _decode_judgment_row(self, table: str, project_id: str, row: sqlite3.Row):
        identifier_attr, cls_name = _TABLES[table]
        cls = _record_cls(cls_name)
        raw = bytes(row["canonical_json"])
        if sha256_bytes(raw) != row["digest_sha256"]:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{cls_name} digest mismatch")
        try:
            data = parse_json_object(raw)
            if canonical_json_bytes(data) != raw:
                raise ValueError("noncanonical record")
            record = cls.from_dict(data)
        except (ValueError, TypeError, KeyError) as exc:
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_RECORD,
                f"{cls_name} cannot be decoded",
            ) from exc
        if (
            getattr(record, "project_id", None) != project_id
            or getattr(record, identifier_attr, None) != row[identifier_attr]
        ):
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{cls_name} identity mismatch")
        if sha256_bytes(canonical_json_bytes(record.to_dict())) != row["digest_sha256"]:
            raise PersistenceError(PersistenceErrorCode.CORRUPT_RECORD, f"{cls_name} is not canonical")
        return record

    def _get_judgment_record(self, table: str, project_id: str, identifier: str):
        identifier_attr, cls_name = _TABLES[table]
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            row = connection.execute(
                f"SELECT * FROM {table} WHERE project_id=? AND {identifier_attr}=?",
                (project_id, identifier),
            ).fetchone()
            if row is None:
                raise PersistenceError(
                    PersistenceErrorCode.ENTITY_NOT_FOUND,
                    f"{cls_name} {identifier!r} was not found",
                )
            return self._decode_judgment_row(table, project_id, row)

    def _list_judgment_records(self, table: str, project_id: str, **filters):
        identifier_attr, _ = _TABLES[table]
        with self._read_transaction() as connection:
            self._require_project_row(connection, project_id)
            rows = connection.execute(
                f"SELECT * FROM {table} WHERE project_id=? ORDER BY {identifier_attr}",
                (project_id,),
            ).fetchall()
            records = [self._decode_judgment_row(table, project_id, row) for row in rows]
        if not filters:
            return tuple(records)
        return tuple(
            item
            for item in records
            if all(getattr(item, name, None) == value for name, value in filters.items())
        )

    # -- JudgmentRun ---------------------------------------------------
    def append_judgment_run(self, project_id, run, *, expected_revision=None, expected_digest=None):
        return self._append_judgment_record(
            "judgment_runs", project_id, run,
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    def get_judgment_run(self, project_id, run_id):
        return self._get_judgment_record("judgment_runs", project_id, run_id)

    def list_judgment_runs(self, project_id, *, kind=None, status=None, split=None):
        filters = {key: value for key, value in (("kind", kind), ("status", status), ("split", split)) if value is not None}
        return self._list_judgment_records("judgment_runs", project_id, **filters)

    # -- PrincipleJudgment --------------------------------------------
    def append_principle_judgment(self, project_id, judgment, *, expected_revision=None, expected_digest=None):
        return self._append_judgment_record(
            "principle_judgments", project_id, judgment,
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    def append_judgment(self, project_id, judgment, *, expected_revision=None, expected_digest=None):
        return self.append_principle_judgment(
            project_id, judgment,
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    def get_principle_judgment(self, project_id, judgment_id):
        return self._get_judgment_record("principle_judgments", project_id, judgment_id)

    def get_judgment(self, project_id, judgment_id):
        return self.get_principle_judgment(project_id, judgment_id)

    def list_principle_judgments(self, project_id, *, run_id=None, response_id=None,
                                 case_revision_id=None, split=None, principle_id=None,
                                 family_id=None):
        filters = {key: value for key, value in (
            ("run_id", run_id), ("response_id", response_id), ("case_revision_id", case_revision_id),
            ("split", split), ("principle_id", principle_id), ("family_id", family_id),
        ) if value is not None}
        return self._list_judgment_records("principle_judgments", project_id, **filters)

    def list_judgments(self, project_id, **filters):
        return self.list_principle_judgments(project_id, **filters)

    # -- ABComparison --------------------------------------------------
    def append_ab_comparison(self, project_id, comparison, *, expected_revision=None, expected_digest=None):
        return self._append_judgment_record(
            "ab_comparisons", project_id, comparison,
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    def append_comparison(self, project_id, comparison, *, expected_revision=None, expected_digest=None):
        return self.append_ab_comparison(
            project_id, comparison,
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    def get_ab_comparison(self, project_id, comparison_id):
        return self._get_judgment_record("ab_comparisons", project_id, comparison_id)

    def get_comparison(self, project_id, comparison_id):
        return self.get_ab_comparison(project_id, comparison_id)

    def list_ab_comparisons(self, project_id, *, run_id=None, status=None, split=None,
                            case_revision_id=None, family_id=None):
        filters = {key: value for key, value in (
            ("run_id", run_id), ("status", status), ("split", split),
            ("case_revision_id", case_revision_id), ("family_id", family_id),
        ) if value is not None}
        return self._list_judgment_records("ab_comparisons", project_id, **filters)

    def list_comparisons(self, project_id, **filters):
        return self.list_ab_comparisons(project_id, **filters)

    # -- HumanCalibrationLabel ----------------------------------------
    def append_human_calibration_label(self, project_id, label, *, expected_revision=None, expected_digest=None):
        return self._append_judgment_record(
            "human_calibration_labels", project_id, label,
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    def append_human_label(self, project_id, label, *, expected_revision=None, expected_digest=None):
        return self.append_human_calibration_label(
            project_id, label,
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    def get_human_calibration_label(self, project_id, label_id):
        return self._get_judgment_record("human_calibration_labels", project_id, label_id)

    def get_human_label(self, project_id, label_id):
        return self.get_human_calibration_label(project_id, label_id)

    def list_human_calibration_labels(self, project_id, *, dataset_id=None, split=None,
                                      case_revision_id=None, response_id=None, actor_id=None,
                                      family_id=None):
        filters = {key: value for key, value in (
            ("dataset_id", dataset_id), ("split", split), ("case_revision_id", case_revision_id),
            ("response_id", response_id), ("actor_id", actor_id), ("family_id", family_id),
        ) if value is not None}
        return self._list_judgment_records("human_calibration_labels", project_id, **filters)

    def list_human_labels(self, project_id, **filters):
        return self.list_human_calibration_labels(project_id, **filters)

    # -- JudgmentReport ------------------------------------------------
    def append_judgment_report(self, project_id, report, *, expected_revision=None, expected_digest=None):
        return self._append_judgment_record(
            "judgment_reports", project_id, report,
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    def append_report(self, project_id, report, *, expected_revision=None, expected_digest=None):
        return self.append_judgment_report(
            project_id, report,
            expected_revision=expected_revision, expected_digest=expected_digest,
        )

    def get_judgment_report(self, project_id, report_id):
        return self._get_judgment_record("judgment_reports", project_id, report_id)

    def get_report(self, project_id, report_id):
        return self.get_judgment_report(project_id, report_id)

    def list_judgment_reports(self, project_id, *, dataset_id=None, split=None, run_id=None):
        filters = {key: value for key, value in (
            ("dataset_id", dataset_id), ("split", split), ("run_id", run_id),
        ) if value is not None}
        return self._list_judgment_records("judgment_reports", project_id, **filters)

    def list_reports(self, project_id, **filters):
        return self.list_judgment_reports(project_id, **filters)


__all__ = ["JudgmentStoreMixin"]
