"""Exact identity and partition invariants shared by writer and reader."""
from __future__ import annotations

import unicodedata

from mason.contracts import ContractError, canonical_sha256
from mason.data.exporters import render_document_txt


CONTENT_POLICY = "plain-nfc-1"


def canonical_text(document) -> str:
    """Keep case, internal spaces, punctuation and meaningful line breaks."""
    text = render_document_txt(document).text.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", text.rstrip("\n"))


def content_key(document) -> str:
    return canonical_sha256({"policy": CONTENT_POLICY, "text": canonical_text(document)})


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
              binary: str | None = None, content: str | None = None,
              links: tuple[Identity, ...] = ()) -> None:
        roots = [self._root((kind, value)) for kind, value in
                 (("group", group), ("bytes", binary), ("content", content), *links)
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

    def components(self, keys):
        """Group external IDs independently of the internal union order."""
        groups = {}
        for key in keys:
            root = self._root(key)
            groups.setdefault(root, []).append(key[1])
        for root, members in groups.items():
            yield sorted(members), self._assigned.get(root)
