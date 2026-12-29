"""Thin local CLI for CAI-24 module manifests, composition and variants."""
from __future__ import annotations

import json
from pathlib import Path

import typer

from ..persistence import SQLiteStore

modules_app = typer.Typer(no_args_is_help=True, help="Módulos, overlays, composición y variantes idiomáticas.")


def _member(store, project: str, actor: str) -> None:
    if not store.get_governance_policy(project).roles_for(actor):
        raise typer.BadParameter("actor is not assigned in the current local policy")


@modules_app.command("register-manifest")
def register_manifest(database: str, project: str, path: str, actor: str, event: str, expected_revision: int):
    from .models import ModuleManifest
    from .service import register_module_manifest
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    manifest = ModuleManifest.from_dict(payload)
    with SQLiteStore(database) as store:
        result = register_module_manifest(store, project, manifest, actor_id=actor,
                                          event_id=event, expected_revision=expected_revision)
        typer.echo(json.dumps({"manifest_id": result.manifest_id, "digest_sha256": result.digest_sha256,
                               "revision": store.get_state(project).revision}))


@modules_app.command("register-rule")
def register_rule(database: str, project: str, path: str, actor: str, event: str, expected_revision: int):
    from .models import CompositionRule
    from .service import register_composition_rule
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    rule = CompositionRule.from_dict(payload)
    with SQLiteStore(database) as store:
        result = register_composition_rule(store, project, rule, actor_id=actor,
                                           event_id=event, expected_revision=expected_revision)
        typer.echo(json.dumps({"rule_id": result.rule_id, "digest_sha256": result.digest_sha256,
                               "revision": store.get_state(project).revision}))


@modules_app.command("freeze-policy")
def freeze_policy(database: str, project: str, path: str, actor: str, event: str, expected_revision: int):
    from .models import CompositionPolicy
    from .service import freeze_composition_policy
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    policy = CompositionPolicy.from_dict(payload)
    with SQLiteStore(database) as store:
        result = freeze_composition_policy(store, project, policy, actor_id=actor,
                                           event_id=event, expected_revision=expected_revision)
        typer.echo(json.dumps({"policy_id": result.policy_id, "digest_sha256": result.digest_sha256,
                               "revision": store.get_state(project).revision}))


@modules_app.command("compose")
def compose(database: str, project: str, policy_id: str, actor: str, event: str, expected_revision: int):
    from .service import compose_project_modules
    with SQLiteStore(database) as store:
        view = compose_project_modules(store, project, policy_id, actor_id=actor,
                                       event_id=event, expected_revision=expected_revision)
        typer.echo(json.dumps(view.to_dict(), ensure_ascii=False))


@modules_app.command("show-view")
def show_view(database: str, project: str, view_id: str, actor: str):
    from .service import get_composition_view
    with SQLiteStore(database) as store:
        _member(store, project, actor)
        typer.echo(json.dumps(get_composition_view(store, project, view_id).to_dict(), ensure_ascii=False))


@modules_app.command("list-views")
def list_views(database: str, project: str, actor: str):
    from .service import list_composition_views
    with SQLiteStore(database) as store:
        _member(store, project, actor)
        typer.echo(json.dumps([item.to_dict() for item in list_composition_views(store, project)], ensure_ascii=False))


@modules_app.command("create-draft")
def create_draft(database: str, project: str, view_id: str, view_digest: str, actor: str,
                 event: str, reason: str, expected_revision: int, policy_id: str, policy_version: str,
                 policy_digest: str):
    from ..core.models import PolicyReference
    from .service import create_authorized_composition_draft
    with SQLiteStore(database) as store:
        result = create_authorized_composition_draft(
            store, project, view_id, view_digest, actor_id=actor, event_id=event, reason=reason,
            expected_revision=expected_revision,
            draft_policy_ref=PolicyReference(policy_id=policy_id, version=policy_version,
                                             digest_sha256=policy_digest),
        )
        typer.echo(json.dumps({"draft_id": result.draft.draft_id, "composition_id": result.composition.composition_id,
                               "report_id": result.report.report_id, "link_id": result.link.link_id}))


@modules_app.command("register-variant")
def register_variant(database: str, project: str, path: str, actor: str, event: str, expected_revision: int):
    from .models import LanguageVariant
    from .service import register_language_variant
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    variant = LanguageVariant.from_dict(payload)
    with SQLiteStore(database) as store:
        result = register_language_variant(store, project, variant, actor_id=actor,
                                           event_id=event, expected_revision=expected_revision)
        typer.echo(json.dumps({"variant_id": result.variant_id, "digest_sha256": result.digest_sha256,
                               "revision": store.get_state(project).revision}))


__all__ = ["modules_app"]
