"""Explicit adapters from existing artifacts to local review tasks."""
from __future__ import annotations
from .models import ReviewTask


def queue_review(*, store, project_id, task_id, target_type, target_id, actor_id,
                 event_id, reason, expected_revision, priority=50, source_ids=(), evidence_refs=(), options=()):
    """Create a task for the exact current target; commit rechecks all digests."""
    task=store.prepare_review_task(project_id=project_id,task_id=task_id,target_type=target_type,
        target_id=target_id,actor_id=actor_id,reason=reason,expected_revision=expected_revision,
        priority=priority,source_ids=tuple(source_ids),evidence_refs=tuple(evidence_refs),options=tuple(options))
    store.create_review_task(task,event_id=event_id,expected_revision=expected_revision)
    return task


def queue_conflict(*, store, project_id, run_id, analysis_id, task_id, actor_id,
                   event_id, expected_revision, policy_sha256):
    from ..conflicts import load_conflict_result, conflict_run_is_current
    run=load_conflict_result(store,project_id,run_id)
    if not conflict_run_is_current(store,run,policy_sha256=policy_sha256): raise ValueError('conflict analysis is historical')
    analysis=next((x for x in run.analyses if x.analysis_id == analysis_id),None)
    if analysis is None: raise ValueError('conflict analysis not found')
    return queue_review(store=store,project_id=project_id,task_id=task_id,target_type='conflict',
        target_id=analysis.conflict_id,actor_id=actor_id,event_id=event_id,expected_revision=expected_revision,
        reason='Revisar conflicto sospechado: '+analysis.kind.value,source_ids=analysis.source_ids,
        evidence_refs=tuple((x.source_id,x.source_revision,x.source_digest_sha256,x.span_id,x.span_digest_sha256) for x in analysis.source_refs),
        options=tuple(x.action for x in analysis.suggestions))


def queue_graph_target(*, store, graph, task_id, target_type, target_id, actor_id,
                       event_id, expected_revision):
    from ..graph import graph_is_current
    if target_type not in ('principle_revision','relation') or not graph_is_current(store,graph):
        raise ValueError('graph target must be current and reviewable')
    if target_type == 'principle_revision':
        node=next((x for x in graph.nodes if x.revision_id == target_id and x.current),None)
        if node is None: raise ValueError('graph revision is unavailable')
        source_ids=node.source_ids
        refs=node.source_refs
    else:
        edge=next((x for x in graph.edges if x.relation_id == target_id and x.current),None)
        if edge is None: raise ValueError('graph relation is unavailable')
        selected=[node for node in graph.nodes if node.revision_id in (edge.from_revision_id,edge.to_revision_id)]
        source_ids=tuple(sorted({source for node in selected for source in node.source_ids}))
        refs=tuple({ref.span_id:ref for node in selected for ref in node.source_refs}.values())
    return queue_review(store=store,project_id=graph.project_id,task_id=task_id,target_type=target_type,
        target_id=target_id,actor_id=actor_id,event_id=event_id,expected_revision=expected_revision,
        reason='Revisar elemento del grafo constitucional',source_ids=source_ids,
        evidence_refs=tuple((x.source_id,x.source_revision,x.source_digest_sha256,x.span_id,x.span_digest_sha256) for x in refs))


def queue_normalization(*, store, project_id, run_id, suggestion_id, task_id, actor_id,
                        event_id, expected_revision, policy_sha256):
    from ..normalization.service import load_normalization_result, normalization_is_current
    run=load_normalization_result(store,project_id,run_id)
    if not normalization_is_current(store,run,current_policy_sha256=policy_sha256): raise ValueError('normalization result is historical')
    suggestion=next((x for x in (*run.pairs,*run.clusters,*run.atomizations)
                     if getattr(x,'pair_id',getattr(x,'cluster_id',getattr(x,'suggestion_id',None))) == suggestion_id),None)
    if suggestion is None: raise ValueError('normalization suggestion not found')
    if hasattr(suggestion,'member_ids'): members=suggestion.member_ids
    elif hasattr(suggestion,'left_candidate_id'): members=(suggestion.left_candidate_id,suggestion.right_candidate_id)
    else: members=(suggestion.candidate_id,)
    refs=tuple({ref.span_id:ref for view in run.views if view.candidate_id in members for ref in view.sources}.values())
    sources=tuple(sorted({ref.source_id for ref in refs}))
    return queue_review(store=store,project_id=project_id,task_id=task_id,target_type='normalization_suggestion',
        target_id=suggestion_id,actor_id=actor_id,event_id=event_id,expected_revision=expected_revision,
        reason='Revisar sugerencia de normalización',source_ids=sources,
        evidence_refs=tuple((x.source_id,x.source_revision,x.source_digest_sha256,x.span_id,x.span_digest_sha256) for x in refs),options=('aprobar','rechazar'))
