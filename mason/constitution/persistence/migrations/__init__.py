"""Migraciones físicas versionadas del almacén SQLite (CAI-02)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Callable

from ..errors import PersistenceError, PersistenceErrorCode
from . import m0001_initial, m0002_assessments_gaps, m0003_normalization, m0004_conflicts, m0005_witnesses, m0006_governance, m0007_synthesis, m0008_releases, m0009_preferences, m0010_icai, m0011_gcai, m0012_active_learning, m0013_evaluation, m0014_judgments, m0015_inference, m0016_comparisons, m0017_training_data, m0018_formalization, m0019_modules


@dataclass(frozen=True, kw_only=True, slots=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=m0001_initial.VERSION,
        name=m0001_initial.NAME,
        statements=m0001_initial.STATEMENTS,
    ),
    Migration(
        version=m0002_assessments_gaps.VERSION,
        name=m0002_assessments_gaps.NAME,
        statements=m0002_assessments_gaps.STATEMENTS,
    ),
    Migration(
        version=m0003_normalization.VERSION,
        name=m0003_normalization.NAME,
        statements=m0003_normalization.STATEMENTS,
    ),
    Migration(version=m0004_conflicts.VERSION, name=m0004_conflicts.NAME, statements=m0004_conflicts.STATEMENTS),
    Migration(version=m0005_witnesses.VERSION, name=m0005_witnesses.NAME, statements=m0005_witnesses.STATEMENTS),
    Migration(version=m0006_governance.VERSION, name=m0006_governance.NAME, statements=m0006_governance.STATEMENTS),
    Migration(version=m0007_synthesis.VERSION, name=m0007_synthesis.NAME, statements=m0007_synthesis.STATEMENTS),
    Migration(version=m0008_releases.VERSION, name=m0008_releases.NAME, statements=m0008_releases.STATEMENTS),
    Migration(version=m0009_preferences.VERSION, name=m0009_preferences.NAME, statements=m0009_preferences.STATEMENTS),
    Migration(version=m0010_icai.VERSION, name=m0010_icai.NAME, statements=m0010_icai.STATEMENTS),
    Migration(version=m0011_gcai.VERSION, name=m0011_gcai.NAME, statements=m0011_gcai.STATEMENTS),
    Migration(version=m0012_active_learning.VERSION, name=m0012_active_learning.NAME, statements=m0012_active_learning.STATEMENTS),
    Migration(version=m0013_evaluation.VERSION, name=m0013_evaluation.NAME, statements=m0013_evaluation.STATEMENTS),
    Migration(version=m0014_judgments.VERSION, name=m0014_judgments.NAME, statements=m0014_judgments.STATEMENTS),
    Migration(version=m0015_inference.VERSION, name=m0015_inference.NAME, statements=m0015_inference.STATEMENTS),
    Migration(version=m0016_comparisons.VERSION, name=m0016_comparisons.NAME, statements=m0016_comparisons.STATEMENTS),
    Migration(version=m0017_training_data.VERSION, name=m0017_training_data.NAME, statements=m0017_training_data.STATEMENTS),
    Migration(version=m0018_formalization.VERSION, name=m0018_formalization.NAME, statements=m0018_formalization.STATEMENTS),
    Migration(version=m0019_modules.VERSION, name=m0019_modules.NAME, statements=m0019_modules.STATEMENTS),
)

CURRENT_PHYSICAL_SCHEMA_VERSION = max(item.version for item in MIGRATIONS)

_META_VERSION_KEY = "physical_schema_version"


def apply_migrations(
    connection: sqlite3.Connection,
    *,
    now: Callable[[], str],
) -> int:
    """Aplica migraciones pendientes en una transacción o falla explícitamente."""

    try:
        connection.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        raise PersistenceError(
            PersistenceErrorCode.STORE_ERROR,
            f"cannot begin migration transaction: {exc}",
        ) from exc
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS store_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        row = connection.execute(
            "SELECT value FROM store_meta WHERE key = ?",
            (_META_VERSION_KEY,),
        ).fetchone()
        if row is None:
            existing_tables = connection.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'table'
                  AND name NOT LIKE 'sqlite_%'
                  AND name != 'store_meta'
                """
            ).fetchall()
            if existing_tables:
                raise PersistenceError(
                    PersistenceErrorCode.CORRUPT_STORE,
                    "store has tables but no physical schema version",
                )
            current_version = 0
        else:
            raw_version = row[0]
            try:
                current_version = int(raw_version)
            except (TypeError, ValueError) as exc:
                raise PersistenceError(
                    PersistenceErrorCode.CORRUPT_STORE,
                    "physical schema version is not an integer",
                ) from exc
            if current_version < 0:
                raise PersistenceError(
                    PersistenceErrorCode.CORRUPT_STORE,
                    "physical schema version is negative",
                )

        if current_version > CURRENT_PHYSICAL_SCHEMA_VERSION:
            raise PersistenceError(
                PersistenceErrorCode.UNSUPPORTED_STORE_SCHEMA,
                (
                    f"store physical schema version {current_version} is newer than "
                    f"supported version {CURRENT_PHYSICAL_SCHEMA_VERSION}"
                ),
            )

        # If a branch was merged with intermediate migrations (for example
        # CAI-21/CAI-23 allocating 0017/0018 before CAI-24's 0019), a store
        # created on the branch-only schema at 19 would silently skip those
        # migrations.  Fail closed instead of accepting an ambiguous history.
        for migration in MIGRATIONS:
            if migration.version <= current_version:
                recorded = connection.execute(
                    "SELECT value FROM store_meta WHERE key = ?",
                    (f"migration:{migration.version}:name",),
                ).fetchone()
                if recorded is None or recorded[0] != migration.name:
                    raise PersistenceError(
                        PersistenceErrorCode.CORRUPT_STORE,
                        (
                            f"store physical schema version {current_version} lacks "
                            f"consistent migration {migration.version} ({migration.name}); "
                            "migration order is ambiguous and requires an explicit migration plan"
                        ),
                    )

        for migration in MIGRATIONS:
            if migration.version <= current_version:
                continue
            for statement in migration.statements:
                connection.execute(statement)
            connection.execute(
                """
                INSERT INTO store_meta(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (_META_VERSION_KEY, str(migration.version)),
            )
            connection.execute(
                """
                INSERT INTO store_meta(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (f"migration:{migration.version}:name", migration.name),
            )
            connection.execute(
                """
                INSERT INTO store_meta(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (f"migration:{migration.version}:applied_at", now()),
            )
            current_version = migration.version
        connection.execute("COMMIT")
        return current_version
    except BaseException as exc:
        try:
            connection.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        if isinstance(exc, PersistenceError):
            raise
        if isinstance(exc, sqlite3.Error):
            raise PersistenceError(
                PersistenceErrorCode.CORRUPT_STORE,
                f"failed to apply migrations: {exc}",
            ) from exc
        raise
