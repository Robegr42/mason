"""Bounded, ephemeral Lingo workers. One process owns each chat history."""
from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from mason.chat_profiles import ChatProfile, select_profile, worker_environment
from .worker import guarded_path


def _instructions(database, project, actor, api_profile=None):
    from mason.constitution.persistence import SQLiteStore
    from mason.constitution.releases.service import active_release
    from mason.constitution.inference.budget import ContextBudget, HeuristicTokenCounter
    from mason.constitution.inference.compiler import compile_release_prompt
    from mason.constitution.inference.models import PromptSelectionPolicy

    if not project and not actor:
        return "Eres un asistente útil.", {"release": None}
    if not project or not actor or not Path(database).is_file():
        raise ValueError("Completa el proyecto, la base y el actor o deja proyecto y actor vacíos.")
    with SQLiteStore(database) as store:
        policy = store.get_governance_policy(project)
        if not policy.roles_for(actor):
            raise ValueError("El actor no pertenece al proyecto.")
        release = active_release(store, project)
        if release is None:
            raise ValueError("El proyecto necesita una versión activa ratificada.")
        if api_profile:
            api_profile.authorize_release(store, release)
        config = store.get_project(project)
        profiles = config.scope.profiles
        profile = profiles[0] if len(profiles) == 1 else config.target_profile.value
        if profiles and profile not in profiles:
            raise ValueError("El proyecto tiene varios perfiles. Define uno para la conversación.")
        compiled = compile_release_prompt(
            store, project, release.release_id, arm="full",
            policy=PromptSelectionPolicy(policy_id="chat", version="1.0", profile=profile),
            counter=HeuristicTokenCounter(),
            budget=ContextBudget(max_total_tokens=131072, reserved_output_tokens=512, strict=False))
        if not compiled.included:
            raise ValueError("La versión activa no contiene reglas aplicables a este perfil.")
        return compiled.messages[0].content, {
            "release": release.release_id, "digest": release.digest_sha256,
            "policy": policy.digest_sha256, "profile": profile,
            "rules": [r.revision_id for r in compiled.included],
            "omitted": [r.reason for r in compiled.omitted],
            "relations": [r.relation_id for r in compiled.relations],
        }


@dataclass
class Session:
    context: dict
    process: subprocess.Popen
    turn: int = 0
    busy: bool = False
    timer: threading.Timer | None = None


class Conversations:
    def __init__(self, root):
        self.root = root
        self.sessions = {}
        self.lock = threading.Lock()

    def close(self, key):
        with self.lock:
            session = self.sessions.pop(key, None)
        if session:
            if session.timer:
                session.timer.cancel()
            process = session.process
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()

    def shutdown(self):
        with self.lock:
            keys = list(self.sessions)
        for key in keys:
            self.close(key)

    def begin(self, body):
        prompt = body.get("content")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 16000:
            raise ValueError("El mensaje debe tener entre 1 y 16000 caracteres.")
        context = {k: body.get(k, "") for k in ("database", "project", "actor", "model")}
        if not all(isinstance(v, str) for v in context.values()):
            raise ValueError("Contexto inválido.")
        model = context["model"]
        profile = select_profile(model, body.get("allow_api"))
        if profile:
            context["api"] = dict(name=profile.name, base_url=profile.base_url, model=profile.model)
        elif model != ":demo":
            path = guarded_path(model, self.root, must_exist=True)
            if not path.is_dir():
                raise ValueError("Selecciona un directorio de modelo.")
            context["model"] = str(path)
        database = guarded_path(context["database"], self.root)
        system, metadata = _instructions(database, context["project"], context["actor"], profile)
        context.update(metadata)
        key = body.get("session_id")
        with self.lock:
            if key is None:
                if len(self.sessions) >= 2:
                    raise ValueError("Cierra una de las dos conversaciones abiertas.")
                if body.get("turn") != 1:
                    raise ValueError("Turno inicial inválido.")
                key = secrets.token_urlsafe(24)
                process = subprocess.Popen(
                    [sys.executable, "-m", "mason.web.conversations"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, encoding="utf-8", bufsize=1, env=worker_environment(profile))
                self.sessions[key] = Session(context, process)
            session = self.sessions.get(key)
            if not session or session.context != context:
                raise ValueError("Cambió el contexto o expiró la sesión. Reinicia el chat.")
            if session.busy or body.get("turn") != session.turn + 1:
                raise ValueError("Turno ocupado o duplicado.")
            if session.timer:
                session.timer.cancel()
            session.busy = True
            session.turn += 1
            session.timer = threading.Timer(900, self.close, (key,))
            session.timer.daemon = True
            session.timer.start()
        return key, session, dict(content=prompt, system=system, model=context["model"],
                                           api=context.get("api")), metadata

    def stream(self, started, send):
        key, session, request, metadata = started
        try:
            send(dict(type="turn_started", session_id=key, turn=session.turn, **metadata))
            session.process.stdin.write(json.dumps(request) + "\n")
            session.process.stdin.flush()
            for line in session.process.stdout:
                event = json.loads(line)
                if event["type"] == "token":
                    send(event)
                elif event["type"] == "turn_completed":
                    with self.lock:
                        session.busy = False
                    send(event)
                    return
                else:
                    break
        except (OSError, ValueError, KeyError):
            pass
        self.close(key)
        with contextlib.suppress(OSError):
            hint = "la API y sus credenciales" if request["api"] else "el modelo, la plantilla y el contexto"
            send(dict(type="error", message=f"Turno interrumpido. Revisa {hint}."))


async def worker():
    output = sys.stdout

    def send(**event):
        print(json.dumps(event), file=output, flush=True)

    async with contextlib.AsyncExitStack() as stack:
        stack.enter_context(contextlib.redirect_stdout(sys.stderr))
        from mason.conversation import open_conversation
        app = None
        for line in sys.stdin:
            request = json.loads(line)
            if app is None:
                model = request["model"]
                api = request["api"]
                profile = ChatProfile(**api, allowed_releases=()) if api else None
                app = await stack.enter_async_context(open_conversation(
                    None if model == ":demo" else model, request["system"], profile=profile,
                    emit=lambda text: send(type="token", text=text)))
            if app.system_prompt != request["system"]:
                raise ValueError("system changed")
            reply = await app.chat(request["content"])
            send(type="turn_completed", message={"role": "assistant", "content": reply.content},
                 usage=reply.usage.model_dump() if reply.usage else None)


if __name__ == "__main__":
    asyncio.run(worker())
