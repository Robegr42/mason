"""Ruta opt-in de inducción de valores declarados (CAI-06)."""

from __future__ import annotations

from typing import Callable

from ..core.models import ContentType, OriginKind
from ..persistence import PersistenceStore
from ..prompts import T_VALUE_01
from ..providers import ExecutionLimits, ExecutionPolicy, Provider, ProviderExecutor
from ..sources import CuratedDocument, DocumentReader
from mason.contracts import SourceRecord

from .implicit import ProposalResult, _run_proposal_route


def extract_values(
    *,
    store: PersistenceStore,
    reader: DocumentReader,
    source: SourceRecord,
    document: CuratedDocument,
    provider: Provider,
    policy: ExecutionPolicy,
    project_scope: str,
    run_id: str,
    enabled: bool = False,
    executor: ProviderExecutor | None = None,
    settings: dict[str, object] | None = None,
    limits: ExecutionLimits | None = None,
    should_cancel: Callable[[], bool] | None = None,
    now: Callable[[], str] | None = None,
) -> ProposalResult:
    """Ruta opt-in; los valores nunca pasan a obligación por defecto."""
    return _run_proposal_route(
        store=store, reader=reader, source=source, document=document,
        provider=provider, policy=policy, project_scope=project_scope,
        run_id=run_id, enabled=enabled, template=T_VALUE_01,
        origin_kind=OriginKind.VALUE_INDUCTION,
        content_type=ContentType.VALUE,
        route="value-extraction", executor=executor, settings=settings,
        limits=limits, should_cancel=should_cancel, now=now,
    )
