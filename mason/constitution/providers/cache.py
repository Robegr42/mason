"""Caché de resultados validados con identidad canónica completa (CAI-04)."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from mason.contracts import (
    EvidenceSpan,
    SCHEMA_VERSION,
    SourceRecord,
    canonical_sha256,
    sha256_bytes,
)

from .ports import ProviderDescriptor, ProviderMessage


def build_cache_key(
    *,
    project_id: str,
    policy_sha256: str,
    role: str,
    template_id: str,
    template_version: str,
    template_sha256: str,
    response_schema: dict[str, object],
    messages: Sequence[ProviderMessage],
    provider: ProviderDescriptor,
    settings: dict[str, object],
    spans: Sequence[EvidenceSpan],
    sources: Sequence[SourceRecord],
) -> str:
    """Construye una clave SHA-256 a partir de toda la identidad relevante."""

    return canonical_sha256(
        {
            "cache_version": 1,
            "schema_version": SCHEMA_VERSION,
            "project_id": project_id,
            "policy_sha256": policy_sha256,
            "role": role,
            "template": {
                "template_id": template_id,
                "version": template_version,
                "sha256": template_sha256,
            },
            "response_schema_sha256": canonical_sha256(response_schema),
            "messages": [
                {"role": message.role.value, "content": message.content}
                for message in messages
            ],
            "provider": provider.to_dict(),
            "settings_sha256": canonical_sha256(settings),
            "spans": [
                span.to_dict()
                for span in sorted(spans, key=lambda item: item.span_id)
            ],
            "sources": [
                source.to_dict()
                for source in sorted(
                    sources,
                    key=lambda item: (
                        item.project_id,
                        item.source_id,
                        item.source_revision,
                    ),
                )
            ],
        }
    )


class ResultCache(Protocol):
    def get(self, key: str) -> bytes | None: ...

    def put(self, key: str, canonical_json: bytes) -> None: ...


def _require_key(key: object) -> str:
    if type(key) is not str or len(key) != 64:
        raise TypeError("cache key must be a 64-character SHA-256 hex string")
    if any(character not in "0123456789abcdef" for character in key):
        raise TypeError("cache key must be a lowercase SHA-256 hex string")
    return key


def _require_payload(payload: object) -> bytes:
    if not isinstance(payload, bytes):
        raise TypeError("cache payload must be bytes")
    if len(payload) > 2_000_000:
        raise ValueError("cache payload exceeds maximum size")
    return payload


class MemoryResultCache:
    """Caché efímera en memoria, segura para pruebas y ejecuciones cortas."""

    def __init__(self) -> None:
        self._entries: dict[str, bytes] = {}

    def get(self, key: str) -> bytes | None:
        value = self._entries.get(_require_key(key))
        return None if value is None else bytes(value)

    def put(self, key: str, canonical_json: bytes) -> None:
        checked_key = _require_key(key)
        checked_payload = _require_payload(canonical_json)
        self._entries[checked_key] = bytes(checked_payload)

    def __len__(self) -> int:
        return len(self._entries)

    def clear(self) -> None:
        self._entries.clear()


class SQLiteResultCache:
    """Caché local opcional con verificación de hash al leer.

    El archivo guarda solo el JSON validado, nunca la respuesta cruda ni
    mensajes/prompts. El llamador decide ubicación, permisos y retención.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._connection = sqlite3.connect(str(path))
        self._closed = False
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS provider_cache (
                cache_key TEXT PRIMARY KEY,
                payload BLOB NOT NULL,
                payload_sha256 TEXT NOT NULL
            )
            """
        )
        self._connection.commit()

    def _require_open(self) -> sqlite3.Connection:
        if self._closed:
            raise RuntimeError("SQLiteResultCache is closed")
        return self._connection

    def get(self, key: str) -> bytes | None:
        checked_key = _require_key(key)
        connection = self._require_open()
        row = connection.execute(
            "SELECT payload, payload_sha256 FROM provider_cache WHERE cache_key = ?",
            (checked_key,),
        ).fetchone()
        if row is None:
            return None
        payload = bytes(row[0])
        if sha256_bytes(payload) != row[1]:
            return None
        return payload

    def put(self, key: str, canonical_json: bytes) -> None:
        checked_key = _require_key(key)
        checked_payload = _require_payload(canonical_json)
        connection = self._require_open()
        connection.execute(
            """
            INSERT OR REPLACE INTO provider_cache(
                cache_key, payload, payload_sha256
            ) VALUES (?, ?, ?)
            """,
            (
                checked_key,
                sqlite3.Binary(checked_payload),
                sha256_bytes(checked_payload),
            ),
        )
        connection.commit()

    def __len__(self) -> int:
        connection = self._require_open()
        row = connection.execute("SELECT COUNT(*) FROM provider_cache").fetchone()
        return int(row[0])

    def clear(self) -> None:
        connection = self._require_open()
        connection.execute("DELETE FROM provider_cache")
        connection.commit()

    def close(self) -> None:
        if not self._closed:
            self._connection.close()
            self._closed = True

    def __enter__(self) -> SQLiteResultCache:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
