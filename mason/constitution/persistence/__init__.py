"""Persistencia local y RunStore del subsistema constitucional (CAI-02).

La implementación usa solo la biblioteca estándar (``sqlite3``) y expone los
puertos ``ConstitutionRepository`` y ``RunStore``. El núcleo de CAI-01 no
importa este paquete.
"""

from .errors import PersistenceError, PersistenceErrorCode
from .ports import (
    ConstitutionRepository,
    EntityBatch,
    PersistenceStore,
    ProjectEvent,
    RepositoryState,
    RunStore,
)
from .runs import (
    RUN_STATUS_TRANSITIONS,
    RunCreate,
    RunOutputRef,
    RunRecord,
    RunStatus,
    RunUsage,
    load_run_from_json,
    run_digest,
    run_to_canonical_bytes,
)
from .sqlite import SQLiteStore

__all__ = [
    "RUN_STATUS_TRANSITIONS",
    "ConstitutionRepository",
    "EntityBatch",
    "PersistenceError",
    "PersistenceErrorCode",
    "PersistenceStore",
    "ProjectEvent",
    "RepositoryState",
    "RunCreate",
    "RunOutputRef",
    "RunRecord",
    "RunStatus",
    "RunStore",
    "RunUsage",
    "SQLiteStore",
    "load_run_from_json",
    "run_digest",
    "run_to_canonical_bytes",
]
