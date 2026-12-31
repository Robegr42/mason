"""Exact identity and partition invariants shared by writer and reader."""
from __future__ import annotations

import unicodedata

from mason.contracts import ContractError, canonical_sha256
from mason.data.exporters import render_document_txt


def content_key(document) -> str:
    """Keep case, internal spaces, punctuation and meaningful line breaks."""
    text = render_document_txt(document).text.replace("\r\n", "\n").replace("\r", "\n")
    return canonical_sha256({"policy": "plain-nfc-1",
                             "text": unicodedata.normalize("NFC", text.rstrip("\n"))})


Identity = tuple[str, str]


class Partitions:
    """Connected identities share a constraint, never an inferred permission."""

    def __init__(self):
        self._parent: dict[Identity, Identity] = {}
        self._assigned: dict[Identity, str] = {}

    def _root(self, key: Identity) -> Identity:
        self._parent.setdefault(key, key)
        while self._parent[key] != key:
            self._parent[key] = self._parent[self._parent[key]]
            key = self._parent[key]
        return key

    def check(self, split: str | None, *, group: str | None = None,
              binary: str | None = None, content: str | None = None) -> None:
        roots = [self._root((kind, value)) for kind, value in
                 (("group", group), ("bytes", binary), ("content", content))
                 if value is not None]
        if not roots:
            return
        assignments = {self._assigned.get(root) for root in roots}
        assignments.add(split)
        assignments.discard(None)
        if len(assignments) > 1:
            raise ContractError("SPLIT_CONFLICT",
                                "Linked sources have conflicting partition assignments")
        for root in roots[1:]:
            self._parent[root] = roots[0]
        if assignments:
            self._assigned[roots[0]] = assignments.pop()
