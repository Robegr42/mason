"""Thin local CLI for the governance API; actors are selected, not authenticated."""
from __future__ import annotations
import json
import typer
from ..persistence import SQLiteStore

constitution_app = typer.Typer(no_args_is_help=True, help='Constitutional workflows (local actor selection).')
review_app = typer.Typer(no_args_is_help=True, help='Review queue and human decisions.')
constitution_app.add_typer(review_app, name='review')


def _member(store, project, actor):
    if not store.get_governance_policy(project).roles_for(actor):
        raise typer.BadParameter('actor is not assigned in the current local policy')


@review_app.command('list')
def list_tasks(database: str, project: str, actor: str, state: str = typer.Option(None)):
    with SQLiteStore(database) as store:
        _member(store,project,actor)
        tasks=store.list_review_tasks(project,state=state)
        typer.echo(json.dumps([{'task_id':t.task_id,'state':status,'assigned_actor':assigned,
            'target_type':t.target_type,'target_id':t.target_id,'priority':t.priority} for t,status,assigned in tasks],ensure_ascii=False))


@review_app.command('detail')
def detail(database: str, project: str, task: str, actor: str):
    with SQLiteStore(database) as store:
        _member(store,project,actor)
        item,status,assigned=store.get_review_task(project,task)
        typer.echo(json.dumps({'task':item.to_dict(),'state':status,'assigned_actor':assigned},ensure_ascii=False))


def _transition(database,project,task,actor,event,reason,expected_revision,action):
    with SQLiteStore(database) as store:
        result=store.transition_review_task(project,task,actor_id=actor,event_id=event,
            action=action,reason=reason,expected_revision=expected_revision)
        typer.echo(json.dumps({'revision':result.revision,'digest':result.digest_sha256}))


@review_app.command('claim')
def claim(database: str, project: str, task: str, actor: str, event: str, reason: str, expected_revision: int):
    _transition(database,project,task,actor,event,reason,expected_revision,'claim')


@review_app.command('defer')
def defer(database: str, project: str, task: str, actor: str, event: str, reason: str, expected_revision: int):
    _transition(database,project,task,actor,event,reason,expected_revision,'defer')


@review_app.command('resume')
def resume(database: str, project: str, task: str, actor: str, event: str, reason: str, expected_revision: int):
    _transition(database,project,task,actor,event,reason,expected_revision,'resume')


@review_app.command('decide')
def decide(database: str, project: str, task: str, actor: str, event: str, action: str,
           justification: str, expected_revision: int, new_revision_id: str = typer.Option(None), parent_decision_id: str = typer.Option(None), authority_ref: str = typer.Option(None)):
    with SQLiteStore(database) as store:
        result=store.submit_review(project,task,actor_id=actor,event_id=event,action=action,
            justification=justification,expected_revision=expected_revision,new_revision_id=new_revision_id,parent_decision_id=parent_decision_id,authority_ref=authority_ref)
        typer.echo(json.dumps({'revision':result.revision,'digest':result.digest_sha256}))
