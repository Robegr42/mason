"""A bounded catalog of existing Mason commands and application services."""
from __future__ import annotations

import ast
import inspect
from functools import lru_cache
from pathlib import Path
from typing import Any


# Every module is named here deliberately. Browser input can select an entry in
# the resulting catalog; it cannot name an arbitrary Python module or callable.
SERVICE_MODULES: dict[str, tuple[str, ...]] = {
    "sources": ("bridge",),
    "extraction": ("explicit", "implicit", "values", "verification", "gaps"),
    "normalization": ("service",),
    "graph": ("service", "selection", "frozen_selection", "export"),
    "conflicts": ("service", "witness"),
    "governance": ("query", "review"),
    "synthesis": ("service",),
    "releases": ("service", "diff", "compile"),
    "preferences": ("service", "splits", "importers"),
    "icai": ("experiment", "generation", "clustering", "sampling", "metrics"),
    "gcai": ("generation", "candidates", "permissions", "comparison", "clustering"),
    "active_learning": ("pool", "rounds", "service", "deliberation", "report"),
    "evaluation": ("splits", "protocol", "review", "generation", "judge_service", "judgments",
                   "metrics", "calibration", "comparison", "paired_protocol", "alignment",
                   "pre_split_alignment", "failures", "tracking", "export"),
    "inference": ("experiment", "compiler", "selection", "reflect"),
    "training_data": ("datasets", "repository", "consent", "generation", "export", "review", "format"),
    "formalization": ("service",),
    "modules": ("service", "evaluation", "language", "composition"),
}

_INJECTED = frozenset({"store", "repo"})
_REJECTED_PARAMETERS = frozenset({"connection", "cursor"})
_PACKAGE = Path(__file__).resolve().parents[1] / "constitution"


def _simple_default(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (tuple, list)) and all(isinstance(item, (str, int, float, bool)) for item in value):
        return list(value)
    return repr(value)


def _ast_parameters(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[dict[str, Any]]:
    positional = [*node.args.posonlyargs, *node.args.args]
    defaults = [None] * (len(positional) - len(node.args.defaults)) + list(node.args.defaults)
    params: list[dict[str, Any]] = []
    for arg, default in zip(positional, defaults):
        if arg.arg in _INJECTED:
            continue
        params.append({"name": arg.arg, "kind": "argument", "required": default is None,
                       "annotation": ast.unparse(arg.annotation) if arg.annotation else "",
                       "default": ast.unparse(default) if default is not None else None})
    for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults):
        if arg.arg in _INJECTED:
            continue
        params.append({"name": arg.arg, "kind": "option", "required": default is None,
                       "annotation": ast.unparse(arg.annotation) if arg.annotation else "",
                       "default": ast.unparse(default) if default is not None else None})
    return params


@lru_cache(maxsize=1)
def service_catalog() -> tuple[dict[str, Any], ...]:
    entries: list[dict[str, Any]] = []
    for domain, modules in SERVICE_MODULES.items():
        for part in modules:
            path = _PACKAGE / domain / f"{part}.py"
            if not path.is_file():
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in tree.body:
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name.startswith("_"):
                    continue
                names = {arg.arg for arg in (*node.args.posonlyargs, *node.args.args,
                                            *node.args.kwonlyargs)}
                if names & _REJECTED_PARAMETERS:
                    continue
                entries.append({
                    "id": f"service:{domain}.{part}.{node.name}", "kind": "service", "domain": domain,
                    "label": node.name.replace("_", " "), "module": f"mason.constitution.{domain}.{part}",
                    "callable": node.name, "description": (ast.get_docstring(node) or "").split("\n")[0],
                    "params": _ast_parameters(node), "requires_database": bool(names & _INJECTED),
                    "available": True,
                })
    return tuple(entries)


@lru_cache(maxsize=1)
def repository_catalog() -> tuple[dict[str, Any], ...]:
    from mason.constitution.persistence import SQLiteStore

    entries = []
    for name in sorted(dir(SQLiteStore)):
        if name.startswith("_") or name == "close":
            continue
        method = getattr(SQLiteStore, name)
        if not callable(method):
            continue
        signature = inspect.signature(method)
        params = []
        for parameter in signature.parameters.values():
            if parameter.name == "self":
                continue
            params.append({
                "name": parameter.name,
                "kind": "option" if parameter.kind is inspect.Parameter.KEYWORD_ONLY else "argument",
                "required": parameter.default is inspect.Parameter.empty,
                "annotation": "" if parameter.annotation is inspect.Parameter.empty else str(parameter.annotation),
                "default": None if parameter.default is inspect.Parameter.empty else _simple_default(parameter.default),
            })
        entries.append({"id": f"repository:{name}", "kind": "repository", "domain": "repository",
                        "label": name.replace("_", " "), "module": "mason.constitution.persistence.SQLiteStore",
                        "callable": name, "description": (inspect.getdoc(method) or "").split("\n")[0],
                        "params": params, "requires_database": True, "available": False,
                        "unavailable_reason": "El repositorio interno no aplica por sí solo la política de visibilidad; usa un servicio o comando de aplicación."})
    return tuple(entries)


@lru_cache(maxsize=1)
def command_catalog() -> tuple[dict[str, Any], ...]:
    # Typer introspection is lazy; importing the web server does not import
    # Transformers, torch or any model weights.
    from typer.main import get_command
    from mason.cli import app

    entries = []

    def visit(command: Any, path: tuple[str, ...] = ()) -> None:
        if hasattr(command, "commands"):
            for name, child in command.commands.items():
                visit(child, (*path, name))
            return
        params = []
        for parameter in command.params:
            if path == ("chat",) and parameter.name == "allow_api":
                continue
            params.append({
                "name": parameter.name,
                "kind": parameter.param_type_name,
                "required": bool(parameter.required),
                "default": _simple_default(parameter.default),
                "type": str(parameter.type),
                "opts": list(parameter.opts),
                "secondary_opts": list(getattr(parameter, "secondary_opts", ())),
                "is_flag": bool(getattr(parameter, "is_flag", False)),
                "multiple": bool(getattr(parameter, "multiple", False)),
                "nargs": parameter.nargs,
                "help": getattr(parameter, "help", None) or "",
            })
        description = (command.help or "").split("\n")[0]
        if path == ("chat",):
            description = "Chat local de un turno. Para elegir una API usa Conversar."
            for param in params:
                if param["name"] == "model_path":
                    param["help"] = "Directorio local de Transformers."
        unavailable = path in (("export",), ("web",), ("constitution", "review", "guide"))
        entries.append({"id": "cli:" + "/".join(path), "kind": "cli", "domain": path[1] if len(path) > 1 else "mason",
                        "label": " ".join(path), "description": description,
                        "path": list(path), "params": params, "requires_database": any(p["name"] == "database" for p in params),
                        "available": not unavailable,
                        "unavailable_reason": ("El exportador GGUF todavía termina en NotImplemented." if path == ("export",)
                                               else "La web ya está en ejecución; no se inicia un servidor anidado." if path == ("web",)
                                               else "El guía requiere entrada interactiva de terminal; usa Revisión y los comandos explícitos." if path == ("constitution", "review", "guide")
                                               else None)})

    visit(get_command(app))
    return tuple(entries)


@lru_cache(maxsize=1)
def all_operations() -> tuple[dict[str, Any], ...]:
    return (*command_catalog(), *repository_catalog(), *service_catalog())


def operation_by_id(identifier: str) -> dict[str, Any]:
    if not isinstance(identifier, str):
        raise ValueError("operation id must be text")
    for operation in all_operations():
        if operation["id"] == identifier:
            return operation
    raise ValueError("operation is not in the local catalog")
