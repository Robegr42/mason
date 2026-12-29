"""Thin local CLI for the governance API; actors are selected, not authenticated."""
from __future__ import annotations
import json
import typer
from ..persistence import SQLiteStore
from ..persistence.errors import PersistenceError
from .query import explain_review_error, review_task_detail, review_task_listing, task_diagnostics

constitution_app = typer.Typer(no_args_is_help=True, help='Constitutional workflows (local actor selection).')
review_app = typer.Typer(no_args_is_help=True, help='Review queue and human decisions.')
constitution_app.add_typer(review_app, name='review')
from ..modules.cli import modules_app
constitution_app.add_typer(modules_app, name='modules')

_DECISION_ACTIONS = (
    'approve', 'reject', 'resolve_conflict', 'confirm_conflict', 'open_conflict',
    'dismiss_conflict', 'activate_relation', 'assign_authority', 'validate_draft',
    'authorize_composition',
)
_CANCELLED = {'cancelled': True, 'mutation_applied': False, 'decision_emitted': False}


def _emit_cancelled():
    typer.echo(json.dumps(_CANCELLED, ensure_ascii=False))


def _fail(store, project, task, actor, exc, *, action=None, expected_revision=None):
    payload = explain_review_error(store, project, task, actor, exc, action=action,
                                   expected_revision=expected_revision)
    typer.echo(json.dumps(payload, ensure_ascii=False), err=True)
    raise typer.Exit(code=1)


def _member(store, project, actor):
    if not store.get_governance_policy(project).roles_for(actor):
        raise typer.BadParameter('actor is not assigned in the current local policy')


@review_app.command('list')
def list_tasks(database: str, project: str, actor: str, state: str = typer.Option(None)):
    with SQLiteStore(database) as store:
        try:
            items = review_task_listing(store, project, actor_id=actor, state=state)
        except (PersistenceError, ValueError) as exc:
            _fail(store, project, None, actor, exc, action='list')
        typer.echo(json.dumps(items, ensure_ascii=False))


@review_app.command('detail')
def detail(database: str, project: str, task: str, actor: str,
           purpose: str = typer.Option(None, help='Finalidad explícita (induction/evaluation/training) para contenido restringido.')):
    with SQLiteStore(database) as store:
        try:
            result = review_task_detail(store, project, task, actor_id=actor, purpose=purpose)
        except (PersistenceError, ValueError) as exc:
            _fail(store, project, task, actor, exc, action='detail')
        typer.echo(json.dumps(result, ensure_ascii=False))


def _transition(database, project, task, actor, event, reason, expected_revision, action):
    with SQLiteStore(database) as store:
        try:
            result = store.transition_review_task(project, task, actor_id=actor, event_id=event,
                action=action, reason=reason, expected_revision=expected_revision)
        except (PersistenceError, ValueError) as exc:
            _fail(store, project, task, actor, exc, action=action, expected_revision=expected_revision)
        typer.echo(json.dumps({'revision': result.revision, 'digest': result.digest_sha256,
                               'action': action, 'task_id': task}, ensure_ascii=False))


@review_app.command('claim')
def claim(database: str, project: str, task: str, actor: str, event: str, reason: str, expected_revision: int):
    _transition(database, project, task, actor, event, reason, expected_revision, 'claim')


@review_app.command('defer')
def defer(database: str, project: str, task: str, actor: str, event: str, reason: str, expected_revision: int):
    _transition(database, project, task, actor, event, reason, expected_revision, 'defer')


@review_app.command('resume')
def resume(database: str, project: str, task: str, actor: str, event: str, reason: str, expected_revision: int):
    _transition(database, project, task, actor, event, reason, expected_revision, 'resume')


@review_app.command('decide')
def decide(database: str, project: str, task: str, actor: str, event: str, action: str,
           justification: str, expected_revision: int, new_revision_id: str = typer.Option(None),
           parent_decision_id: str = typer.Option(None), authority_ref: str = typer.Option(None)):
    with SQLiteStore(database) as store:
        try:
            result = store.submit_review(project, task, actor_id=actor, event_id=event, action=action,
                justification=justification, expected_revision=expected_revision,
                new_revision_id=new_revision_id, parent_decision_id=parent_decision_id,
                authority_ref=authority_ref)
        except (PersistenceError, ValueError) as exc:
            _fail(store, project, task, actor, exc, action='decide:' + action,
                  expected_revision=expected_revision)
        typer.echo(json.dumps({'revision': result.revision, 'digest': result.digest_sha256,
                               'action': action, 'task_id': task}, ensure_ascii=False))


def _reopen_in_store(store, project, previous_task, new_task, actor, event, reason,
                     expected_revision, target_id=None, priority=None):
    from .review import queue_review
    policy = store.get_governance_policy(project)
    if not policy.roles_for(actor):
        raise PersistenceError('GOVERNANCE_DENIED', 'actor is not assigned in the current local policy')
    old, old_state, _ = store.get_review_task(project, previous_task)
    info = task_diagnostics(store, project, previous_task, actor_id=actor)
    if old_state in ('queued', 'claimed', 'deferred') and info['fresh']:
        raise PersistenceError('INVALID_TRANSITION', 'task is still active; use its existing transition commands instead of reopen')
    if priority is not None and (type(priority) is not int or not 0 <= priority <= 100):
        raise ValueError('priority must be an integer between 0 and 100')
    resolved_target = target_id or old.target_id
    chosen_priority = old.priority if priority is None else priority
    created = queue_review(store=store, project_id=project, task_id=new_task,
        target_type=old.target_type, target_id=resolved_target, actor_id=actor, event_id=event,
        reason=reason, expected_revision=expected_revision, priority=chosen_priority,
        options=old.options)
    state = store.get_state(project)
    return {'previous_task_id': previous_task, 'previous_state': old_state,
            'task_id': created.task_id, 'target_type': created.target_type,
            'target_id': created.target_id, 'target_digest': created.target_digest,
            'policy_digest': created.policy_digest, 'revision': state.revision,
            'digest': state.digest_sha256}


@review_app.command('reopen')
def reopen(database: str, project: str, previous_task: str, new_task: str, actor: str,
           event: str, reason: str, expected_revision: int,
           target_id: str = typer.Option(None, '--target-id', help='Objetivo vigente si el anterior es histórico.'),
           priority: int = typer.Option(None, '--priority', help='Prioridad de la nueva tarea (0-100).')):
    with SQLiteStore(database) as store:
        try:
            result = _reopen_in_store(store, project, previous_task, new_task, actor, event,
                reason, expected_revision, target_id=target_id, priority=priority)
        except (PersistenceError, ValueError) as exc:
            _fail(store, project, previous_task, actor, exc, action='reopen',
                  expected_revision=expected_revision)
        typer.echo(json.dumps(result, ensure_ascii=False))


def _format_detail(detail):
    task = detail['task']
    freshness = detail['freshness']
    lines = [
        f"Tarea {task['task_id']}: estado={detail['state']} prioridad={task['priority']} "
        f"asignado={detail['assigned_actor'] or '-'}",
        f"Objetivo: {task['target_type']}/{task['target_id']} digest={task['target_digest']}",
        f"Motivo: {task['reason']}",
        f"Política: {detail['policy']['policy_id']} v{detail['policy']['version']} "
        f"vigente_para_tarea={detail['policy']['current_for_task']} roles={detail['policy']['actor_roles']}",
        f"Autoría: creador={task['created_by']} autores_conocidos={detail['authorship']['known_target_authors']} "
        f"separacion={detail['authorship']['separate_author']} bloqueado={detail['authorship']['actor_blocked_by_separate_author']}",
        f"Vigencia: fresh={freshness['fresh']} usable={freshness['usable_by_actor']} "
        f"diagnosticos={[d['code'] for d in freshness['diagnostics']]}",
        f"Guía: {freshness['state_guidance']}",
    ]
    if freshness['reopen_hint']:
        lines.append(f"Reapertura: {freshness['reopen_hint']}")
    if task['options']:
        lines.append('Opciones: ' + '; '.join(task['options']))
    evidence = detail['evidence']
    lines.append(f"Evidencia: {evidence['authorized_count']}/{evidence['span_count']} spans autorizados")
    for item in evidence['spans']:
        if item.get('authorized'):
            span = item.get('span', {})
            excerpt = span.get('excerpt')
            lines.append(f"  - {item['source_id']}@{item['source_revision']} {item['span_id']}: "
                         + (repr(excerpt) if excerpt is not None else '[sin extracto]'))
        else:
            lines.append(f"  - {item['source_id']}@{item['source_revision']} {item['span_id']}: [oculto o no autorizado]")
    conflict = detail.get('conflict')
    if conflict and conflict.get('available'):
        record = conflict['conflict']
        lines.append(f"Conflicto: {record.get('conflict_id')} estado={record.get('status')} tipo={record.get('kind')} "
                     f"severidad={record.get('severity')} aplicabilidad={record.get('applicability')}")
        for analysis in conflict.get('analyses', ()):
            lines.append(f"  Análisis {analysis['analysis_id']} ({analysis['kind']}): "
                         f"opciones={[x['action'] for x in analysis.get('suggestions', ())]}")
        for witness in conflict.get('witnesses', ()):
            lines.append(f"  Testigo {witness['witness_id']}: validez={witness['witness']['validity']} "
                         f"aplicabilidad={witness['witness']['applicability']}")
    for statement in detail.get('statements', ()):
        if statement.get('text_visible'):
            versions = statement.get('versions', [statement])
            objections = [item for version in versions for item in version.get('objections', ())]
            lines.append(f"Aportación {statement['statement_id']} ({statement['actor_id']}): "
                         f"{statement['text']} objeciones={objections} versiones={len(versions)}")
        else:
            lines.append(f"Aportación {statement['statement_id']}: [oculta; solo metadatos]")
    for case in detail.get('cases', ()):
        lines.append(f"Caso {case['case_id']} (vigente={case.get('current')}): resultado={case['outcome']} "
                     f"justificación={case['justification']} disenso={case.get('dissent', [])}")
    for decision in detail.get('review_decisions', ()):
        lines.append(f"Decisión {decision['event_id']} ({decision['action']}): {decision['justification']}")
    differences = detail.get('differences') or {}
    if differences.get('available'):
        lines.append('Diferencias disponibles: ' + json.dumps(differences, ensure_ascii=False))
    else:
        lines.append('Diferencias: ' + str(differences.get('reason', 'no disponibles')))
    return '\n'.join(lines)


def _ask_required(label):
    while True:
        value = typer.prompt(label)
        if value.strip():
            return value.strip()
        typer.echo('El valor es obligatorio.')


def _ask_int(label):
    while True:
        raw = _ask_required(label)
        try:
            return int(raw)
        except ValueError:
            typer.echo('Introduce un entero válido.')


def _ask_choice(label, choices):
    normal = [choice.casefold() for choice in choices]
    while True:
        raw = typer.prompt(label + ' (' + '/'.join(choices) + ')')
        value = raw.strip()
        if value.casefold() in normal:
            return choices[normal.index(value.casefold())]
        if value.casefold() in ('cancelar', 'cancel', 'q'):
            return 'cancelar'
        typer.echo('Elección no válida; elige una de: ' + ', '.join(choices) + ' o cancelar.')


def _confirm_or_cancel(question):
    if typer.confirm(question, default=False):
        return True
    _emit_cancelled()
    return False


def _guide_flow(store, project, actor, initial_task):
    if initial_task is None:
        listing = review_task_listing(store, project, actor_id=actor)
        for item in listing:
            typer.echo(json.dumps(item, ensure_ascii=False))
        initial_task = _ask_required('ID de tarea')
    detail = review_task_detail(store, project, initial_task, actor_id=actor)
    typer.echo(_format_detail(detail))
    state = detail['state']
    assigned = detail['assigned_actor']
    blockers = detail['freshness']['diagnostics']
    choices = []
    if state == 'queued':
        choices.append('claim')
    if state == 'claimed' and assigned == actor:
        choices.extend(['defer', 'decide'])
    if state == 'deferred' and assigned == actor:
        choices.append('resume')
    if any(item['scope'] == 'task' for item in blockers) or not detail['freshness']['fresh']:
        choices.append('reopen')
    choices.append('cancelar')
    action = _ask_choice('Acción', choices)
    if action == 'cancelar':
        _emit_cancelled()
        return None
    if action in ('claim', 'defer', 'resume'):
        event = _ask_required('ID de evento')
        reason = _ask_required('Razón')
        expected = _ask_int('Revisión esperada explícita')
        if not _confirm_or_cancel(f'¿Aplicar {action} sobre {initial_task}?'):
            return None
        result = store.transition_review_task(project, initial_task, actor_id=actor, event_id=event,
            action=action, reason=reason, expected_revision=expected)
        return {'revision': result.revision, 'digest': result.digest_sha256,
                'action': action, 'task_id': initial_task}
    if action == 'decide':
        permitted = [name for name in _DECISION_ACTIONS
                     if name in detail['policy']['permitted_actions']]
        if not permitted:
            raise PersistenceError('INVALID_TRANSITION',
                'no permitted decision action for this task; use the specific inquiry response command when applicable')
        decision = _ask_choice('Acción de decisión (sin valor preseleccionado)', permitted)
        if decision == 'cancelar':
            _emit_cancelled()
            return None
        new_revision_id = None
        authority_ref = None
        if detail['task']['target_type'] == 'principle_revision':
            new_revision_id = _ask_required('ID de nueva revisión')
            if decision == 'assign_authority':
                authority_ref = _ask_required('Referencia de autoridad explícita')
        parent_decision_id = typer.prompt('ID de decisión padre (opcional; vacío = ninguna)', default='').strip() or None
        event = _ask_required('ID de evento')
        justification = _ask_required('Justificación')
        expected = _ask_int('Revisión esperada explícita')
        if not _confirm_or_cancel(f'¿Aplicar decisión {decision} sobre {initial_task}?'):
            return None
        result = store.submit_review(project, initial_task, actor_id=actor, event_id=event,
            action=decision, justification=justification, expected_revision=expected,
            new_revision_id=new_revision_id, parent_decision_id=parent_decision_id,
            authority_ref=authority_ref)
        return {'revision': result.revision, 'digest': result.digest_sha256,
                'action': 'decide', 'decision': decision, 'task_id': initial_task}
    if action == 'reopen':
        new_task = _ask_required('ID de nueva tarea')
        target_id = typer.prompt('ID de objetivo (vacío = el mismo de la tarea anterior)', default='').strip() or None
        event = _ask_required('ID de evento')
        reason = _ask_required('Razón')
        expected = _ask_int('Revisión esperada explícita')
        if not _confirm_or_cancel(f'¿Reabrir {initial_task} como nueva tarea {new_task}?'):
            return None
        return _reopen_in_store(store, project, initial_task, new_task, actor, event, reason,
            expected, target_id=target_id)
    _emit_cancelled()
    return None


@review_app.command('guide')
def guide(database: str, project: str, actor: str,
          task: str = typer.Option(None, '--task', help='ID de tarea; si falta se pide tras listar.')):
    """Recorrido interactivo opt-in para claim/defer/resume/decide/reopen.

    No preselecciona ninguna decisión ni aprueba por confirmación silenciosa;
    cancelar o rechazar la confirmación no escribe ninguna decisión.
    """
    with SQLiteStore(database) as store:
        try:
            result = _guide_flow(store, project, actor, task)
        except (PersistenceError, ValueError) as exc:
            _fail(store, project, task, actor, exc, action='guide')
        except (typer.Abort, EOFError, KeyboardInterrupt):
            _emit_cancelled()
            return
        if result is not None:
            typer.echo(json.dumps(result, ensure_ascii=False))


@constitution_app.command('report')
def intrinsic_report(database: str, project: str, draft: str, actor: str):
    with SQLiteStore(database) as store:
        _member(store, project, actor)
        reports = store.list_intrinsic_reports(project, draft_id=draft)
        typer.echo(json.dumps([report.to_dict() for report in reports], ensure_ascii=False))


@constitution_app.command('release-diff')
def release_diff(database: str, project: str, before: str, after: str, actor: str):
    from ..releases import compare_snapshots, get_release
    with SQLiteStore(database) as store:
        _member(store, project, actor)
        left = get_release(store, project, before)
        right = get_release(store, project, after)
        typer.echo(compare_snapshots(left.snapshot, right.snapshot).to_bytes().decode('utf-8'))


@constitution_app.command('prepare-ratification')
def prepare_release(database: str, project: str, draft: str, actor: str, event: str, reason: str, expected_revision: int):
    from ..releases import prepare_ratification
    with SQLiteStore(database) as store:
        state = prepare_ratification(store, project, draft, actor_id=actor, event_id=event,
                                     reason=reason, expected_revision=expected_revision)
        typer.echo(json.dumps({'revision':state.revision, 'digest':state.digest_sha256}))


@constitution_app.command('ratify')
def ratify_release(database: str, project: str, draft: str, actor: str, event: str, release: str,
                   version: str, changelog: str, classification: str, reason: str, expected_revision: int,
                   activate: bool = typer.Option(False, '--activate')):
    from ..releases import ratify
    with SQLiteStore(database) as store:
        result = ratify(store, project, draft, actor_id=actor, event_id=event, release_id=release,
                        version=version, changelog=changelog, change_classification=classification,
                        reason=reason, expected_revision=expected_revision, confirmed_activation=activate)
        typer.echo(json.dumps({'release_id':result.release_id, 'digest':result.digest_sha256}))


@constitution_app.command('export-release')
def export_constitution_release(database: str, project: str, release: str, actor: str, root: str,
                                name: str, dry_run: bool = typer.Option(False, '--dry-run')):
    from ..releases import export_release
    with SQLiteStore(database) as store:
        _member(store, project, actor)
        result = export_release(store, project, release, root=root, package_name=name, dry_run=dry_run)
        if dry_run:
            from mason.contracts.canonical import sha256_bytes
            typer.echo(json.dumps({name:sha256_bytes(data) for name,data in result.items()}))
        else:
            typer.echo(str(result))


@constitution_app.command('ratification-preview')
def ratification_preview(database: str, project: str, draft: str, actor: str):
    from ..releases import preview_ratification
    with SQLiteStore(database) as store:
        typer.echo(json.dumps(preview_ratification(store, project, draft, actor_id=actor), ensure_ascii=False))


@constitution_app.command('bind-ratification-policy')
def bind_policy(database: str, project: str, actor: str, event: str, reason: str, expected_revision: int):
    from ..releases import bind_ratification_policy
    with SQLiteStore(database) as store:
        state = bind_ratification_policy(store, project, actor_id=actor, event_id=event,
                                         reason=reason, expected_revision=expected_revision)
        typer.echo(json.dumps({'revision':state.revision, 'digest':state.digest_sha256}))


mvp_app = typer.Typer(no_args_is_help=True, help='Demostración sintética offline con revisión humana.')
constitution_app.add_typer(mvp_app, name='mvp-demo')


@mvp_app.command('start')
def mvp_start(directory: str):
    from ..mvp.demo import start
    typer.echo(json.dumps(start(directory), ensure_ascii=False))


@mvp_app.command('status')
def mvp_status(database: str):
    from ..mvp.demo import PROJECT_ID, RUN_ID
    with SQLiteStore(database) as store:
        typer.echo(json.dumps({'project_id':PROJECT_ID, 'revision':store.get_state(PROJECT_ID).revision,
            'candidates':[c.to_dict() for c in store.list_candidates(PROJECT_ID)],
            'normalization':store.get_normalization_run(PROJECT_ID, RUN_ID).to_dict(),
            'tasks':[{'task':task.to_dict(), 'state':state, 'assigned_actor':actor}
                     for task,state,actor in store.list_review_tasks(PROJECT_ID)],
            'revisions':[revision.to_dict() for revision in store.list_principle_revisions(PROJECT_ID)],
            'drafts':[draft.to_dict() for draft in store.list_drafts(PROJECT_ID)]}, ensure_ascii=False))


@mvp_app.command('queue-suggestion')
def mvp_queue_suggestion(database: str, suggestion_id: str, task_id: str, event_id: str):
    from ..mvp.demo import queue_suggestion
    with SQLiteStore(database) as store:
        typer.echo(json.dumps(queue_suggestion(store, suggestion_id, task_id, event_id).to_dict(), ensure_ascii=False))


@mvp_app.command('queue-candidate')
def mvp_queue_candidate(database: str, candidate_id: str, task_id: str, event_id: str):
    from ..mvp.demo import queue_candidate
    with SQLiteStore(database) as store:
        typer.echo(json.dumps(queue_candidate(store, candidate_id, task_id, event_id).to_dict(), ensure_ascii=False))


@mvp_app.command('propose')
def mvp_propose(database: str, candidate_id: str, principle_id: str, revision_id: str,
                content_type: str, modality: str, reason: str, event_id: str):
    from ..mvp.demo import propose
    with SQLiteStore(database) as store:
        result = propose(store, candidate_id, principle_id, revision_id, content_type=content_type,
                         modality=modality, reason=reason, event_id=event_id)
        typer.echo(json.dumps(result.to_dict(), ensure_ascii=False))


@mvp_app.command('queue-target')
def mvp_queue_target(database: str, target_type: str, target_id: str, task_id: str, event_id: str):
    from ..mvp.demo import queue_target
    with SQLiteStore(database) as store:
        typer.echo(json.dumps(queue_target(store, target_type, target_id, task_id, event_id).to_dict(), ensure_ascii=False))


@mvp_app.command('draft')
def mvp_draft(database: str, directory: str, revision_ids: str):
    from ..mvp.demo import build_draft
    with SQLiteStore(database) as store:
        result = build_draft(store, directory, [value.strip() for value in revision_ids.split(',') if value.strip()])
        typer.echo(json.dumps({'draft':result.draft.to_dict(), 'report':result.report.to_dict()}, ensure_ascii=False))


@mvp_app.command('record-conflict')
def mvp_record_conflict(database: str, conflict_id: str, revision_ids: str, kind: str, severity: str, description: str):
    from ..mvp.demo import record_conflict
    with SQLiteStore(database) as store:
        result = record_conflict(store, conflict_id, tuple(x.strip() for x in revision_ids.split(',') if x.strip()),
                                 kind=kind, severity=severity, description=description)
        typer.echo(json.dumps(result.to_dict(), ensure_ascii=False))


preferences_app = typer.Typer(no_args_is_help=True, help='Captura y particiones locales de preferencias.')
constitution_app.add_typer(preferences_app, name='preferences')


@preferences_app.command('import-jsonl')
def preferences_import(database: str, project: str, path: str, expected_revision: int):
    from ..preferences import import_jsonl
    with SQLiteStore(database) as store:
        state=import_jsonl(store,project,path,expected_revision=expected_revision)
        typer.echo(json.dumps({'revision':state.revision,'digest':state.digest_sha256}))


@preferences_app.command('summary')
def preferences_summary(database: str, project: str, actor: str, purpose: str):
    from ..preferences import summary
    with SQLiteStore(database) as store:
        typer.echo(json.dumps(summary(store,project,actor_id=actor,purpose=purpose)))


@preferences_app.command('freeze')
def preferences_freeze(database: str, project: str, dataset: str, actor: str, seed: str, expected_revision: int,
                       group_by_actor: bool = typer.Option(False, '--group-by-actor'),
                       group_by_document: bool = typer.Option(True, '--group-by-document/--no-group-by-document')):
    from ..preferences import create_dataset
    with SQLiteStore(database) as store:
        result=create_dataset(store,project,dataset,seed=seed,actor_id=actor,
            group_by_actor=group_by_actor,group_by_document=group_by_document,expected_revision=expected_revision)
        typer.echo(json.dumps({'dataset_id':result.dataset_id,'digest':result.digest_sha256,
            'counts':[list(x) for x in result.counts if x[0] != 'test'],
            'test_count':sum(x[4] for x in result.counts if x[0] == 'test')}))


@preferences_app.command('split-summary')
def preferences_split_summary(database: str, project: str, dataset: str, digest: str, actor: str,
                              split: str, use: str, confirmatory: bool = typer.Option(False, '--confirmatory')):
    from ..preferences import read_split
    with SQLiteStore(database) as store:
        items=read_split(store,project,dataset,manifest_digest=digest,split=split,use=use,actor_id=actor,confirmatory=confirmatory)
        typer.echo(json.dumps({'count':len(items),'split':split,'use':use}))


training_app = typer.Typer(no_args_is_help=True, help='Datos locales revisables para entrenamiento; no ejecuta un trainer.')
constitution_app.add_typer(training_app, name='training')


@training_app.command('consent-case')
def training_consent_case(database: str, project: str, dataset: str, digest: str, revision: str,
                          actor: str, event: str, reason: str, expected_revision: int,
                          granted: bool = typer.Option(..., '--grant/--withdraw')):
    from ..training_data.consent import record_case_consent
    with SQLiteStore(database) as store:
        result=record_case_consent(store,project_id=project,dataset_id=dataset,dataset_digest=digest,
            revision_id=revision,actor_id=actor,event_id=event,granted=granted,reason=reason,expected_revision=expected_revision)
        typer.echo(json.dumps(result,ensure_ascii=False))


@training_app.command('candidate-preference')
def training_candidate_preference(database: str, project: str, candidate: str, actor: str,
        dataset: str, digest: str, revision: str, preferences: str, preferences_digest: str,
        annotation: str, expected_revision: int):
    from ..training_data.repository import register_preference_candidate
    with SQLiteStore(database) as store:
        result=register_preference_candidate(store,project_id=project,candidate_id=candidate,author_id=actor,
            dataset_id=dataset,dataset_digest=digest,case_revision_id=revision,preference_dataset_id=preferences,
            preference_dataset_digest=preferences_digest,annotation_id=annotation,expected_revision=expected_revision)
        typer.echo(json.dumps({'candidate_id':candidate,'digest':result.digest_sha256}))


@training_app.command('build')
def training_build(database: str, project: str, dataset: str, actor: str, release: str, release_digest: str,
                   candidates: str, run: str, expected_revision: int,
                   preference_datasets: str = typer.Option('', help='Pares id:digest separados por comas.')):
    from ..training_data.datasets import build_dataset
    with SQLiteStore(database) as store:
        result=build_dataset(store,project_id=project,dataset_id=dataset,author_id=actor,release_id=release,
            release_digest=release_digest,candidate_ids=tuple(x.strip() for x in candidates.split(',') if x.strip()),
            run_id=run,expected_revision=expected_revision,
            preference_datasets=tuple(tuple(x.strip().rsplit(':',1)) for x in preference_datasets.split(',') if x.strip()))
        typer.echo(json.dumps({'dataset_id':dataset,'digest':result.digest_sha256,'status':'validated'}))


@training_app.command('queue')
def training_queue(database: str, project: str, target_type: str, target: str, task: str,
                   actor: str, event: str, expected_revision: int):
    from ..training_data.review import queue_candidate, queue_dataset
    if target_type not in ('candidate','dataset'): raise typer.BadParameter('expected candidate or dataset')
    with SQLiteStore(database) as store:
        kwargs={'project_id':project,'task_id':task,'actor_id':actor,'event_id':event,'expected_revision':expected_revision}
        result=(queue_candidate(store,candidate_id=target,**kwargs) if target_type=='candidate'
                else queue_dataset(store,dataset_id=target,**kwargs))
        typer.echo(json.dumps(result.to_dict(),ensure_ascii=False))


@training_app.command('review')
def training_review(database: str, project: str, task: str, actor: str, event: str, decision: str,
                    reason: str, expected_revision: int, applicable: bool = typer.Option(False, '--applicable'),
                    useful: bool = typer.Option(False, '--useful'), compliant: bool = typer.Option(False, '--compliant')):
    from ..training_data.review import review_candidate
    with SQLiteStore(database) as store:
        result=review_candidate(store,project_id=project,task_id=task,actor_id=actor,review_id=event,
            decision=decision,reason=reason,applicable=applicable,useful=useful,compliant=compliant,
            expected_revision=expected_revision)
        typer.echo(json.dumps(result,ensure_ascii=False))


@training_app.command('export')
def training_export(database: str, project: str, dataset: str, actor: str, root: str, package: str,
                    run: str, expected_revision: int):
    from ..training_data.export import export_dataset
    with SQLiteStore(database) as store:
        path=export_dataset(store,project_id=project,dataset_id=dataset,actor_id=actor,root=root,
                            package_name=package,run_id=run,expected_revision=expected_revision)
        typer.echo(json.dumps({'package':str(path)}))
