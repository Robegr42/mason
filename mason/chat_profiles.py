"""Server-side Lingo destinations. Never accept connection settings from the UI."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class ChatProfile:
    name: str
    base_url: str
    model: str
    allowed_releases: tuple[str, ...]

    @property
    def key_variable(self):
        return f"MASON_CHAT_{self.name.upper()}_API_KEY"

    def credential(self):
        key = os.environ.get(self.key_variable)
        if key:
            return key
        if httpx.URL(self.base_url).host in ("127.0.0.1", "::1"):
            return "local"  # Lingo requires a nonempty value even for keyless servers.
        raise ValueError(f"Falta configurar {self.key_variable} en el servidor.")

    def authorize_release(self, store, release):
        from mason.contracts import PermissionPurpose, PermissionStatus, SourceStatus

        if release.digest_sha256 not in self.allowed_releases:
            raise ValueError("El perfil de API no tiene autorización para esta versión.")
        for ref in release.snapshot["sources"]:
            revisions = store.list_sources(release.project_id, source_id=ref["source_id"])
            exact = next((r for r in revisions if r.source_revision == ref["source_revision"]), None)
            # Check the frozen revision and the last recorded decision for this source.
            if exact is None or any(
                source.status not in (SourceStatus.ACCEPTED, SourceStatus.REGISTERED)
                or not any(p.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES
                           and p.status is PermissionStatus.ALLOWED and p.allow_remote_processing
                           for p in source.permissions)
                for source in (exact, revisions[-1])
            ):
                raise ValueError("Una fuente de la versión no permite procesamiento remoto.")


def chat_profiles() -> dict[str, ChatProfile]:
    try:
        config = json.loads(os.environ.get("MASON_CHAT_PROFILES", "{}"))
        if not isinstance(config, dict):
            raise ValueError
        profiles = {}
        for name, item in config.items():
            if (not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", name)
                    or not isinstance(item, dict)
                    or set(item) - {"base_url", "model", "allowed_releases"}):
                raise ValueError
            url = httpx.URL(item["base_url"])
            model = item["model"]
            allowed = item.get("allowed_releases", [])
            local_http = url.scheme == "http" and url.host in ("127.0.0.1", "::1")
            if (not url.host or url.userinfo or url.query or url.fragment or not (local_http or url.scheme == "https")
                    or not isinstance(model, str) or not model.strip()
                    or not isinstance(allowed, list)
                    or not all(re.fullmatch("[0-9a-f]{64}", digest) for digest in allowed)):
                raise ValueError
            profiles[name] = ChatProfile(name, str(url), model, tuple(allowed))
        return profiles
    except (ValueError, KeyError, TypeError, httpx.InvalidURL):
        raise ValueError("Configuración inválida en MASON_CHAT_PROFILES.") from None


def select_profile(model: str, allow_api: bool) -> ChatProfile | None:
    if not model.startswith("api:"):
        return None
    if allow_api is not True:
        raise ValueError("Autoriza el envío de la conversación a la API.")
    profile = chat_profiles().get(model[4:])
    if not profile:
        raise ValueError("Perfil de API desconocido.")
    profile.credential()
    return profile


def worker_environment(profile: ChatProfile | None = None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("MASON_CHAT_")}
    if profile:
        env[profile.key_variable] = profile.credential()
    return env
