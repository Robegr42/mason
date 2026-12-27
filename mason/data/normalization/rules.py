"""Reglas conservadoras y versionadas de normalización por tipo de bloque."""
from __future__ import annotations

import re
import unicodedata

from mason.contracts import canonical_sha256
from mason.data.normalization.report import NormalizationChange

NORMALIZATION_VERSION = "1.0"
CONSERVATIVE_PROFILE = "general_conservative"
SUPPORTED_PROFILES = (CONSERVATIVE_PROFILE,)

# El extractor TXT conserva todo el contenido en un único bloque ``text`` sin
# clasificarlo como prosa, código o verso; sin evidencia de tipo se protege sin
# aplicar reglas de prosa. Solo los tipos explícitos de prosa se normalizan.
_PROSE_KINDS = frozenset({
    "paragraph", "heading", "title", "prose", "list_item",
    "quote", "caption", "footnote",
})

NORMALIZATION_RULES = (
    {"name": "control-cleanup", "version": "1.0",
     "reason": "unnecessary-controls"},
    {"name": "unicode-nfc", "version": "1.0",
     "reason": "canonical-composition"},
    {"name": "collapse-space-runs", "version": "1.0",
     "reason": "ascii-space-runs"},
    {"name": "trim-trailing-whitespace", "version": "1.0",
     "reason": "trailing-whitespace"},
)

_SPACE_RUN = re.compile(r"(?<=\S) {2,}(?=\S)")
_TRAILING_WHITESPACE = re.compile(r"[ \t]+(?=\n|\Z)")


def validate_profile(profile: str) -> str:
    if profile not in SUPPORTED_PROFILES:
        from mason.contracts import ContractError
        raise ContractError("CONFIG_INVALID", "unsupported normalization profile")
    return profile


def rules_metadata() -> tuple[dict[str, str], ...]:
    return tuple(dict(rule) for rule in NORMALIZATION_RULES)


def rules_digest(profile: str = CONSERVATIVE_PROFILE) -> str:
    validate_profile(profile)
    return canonical_sha256({
        "schema_version": NORMALIZATION_VERSION,
        "profile": profile,
        "rules": [dict(rule) for rule in NORMALIZATION_RULES],
    })


def profile_for_kind(kind: str) -> tuple[str, str]:
    if kind in _PROSE_KINDS:
        return "prose", "prose-rules"
    return "protected", "protected-block-kind"


def _is_unnecessary_control(char: str) -> bool:
    code = ord(char)
    if code < 32:
        return char not in "\t\n\f\r"
    return 0x7F <= code <= 0x9F


def apply_prose_rules(text: str, *, block_id: str, block_kind: str
                      ) -> tuple[str, tuple[NormalizationChange, ...]]:
    """Aplica reglas de prosa en orden fijo y registra solo metadatos."""
    changes: list[NormalizationChange] = []

    def record(name: str, version: str, reason: str, count: int,
               before: str, after: str) -> None:
        changes.append(NormalizationChange(
            block_id=block_id,
            block_kind=block_kind,
            rule=name,
            rule_version=version,
            count=count,
            reason=reason,
            before_length=len(before),
            after_length=len(after),
        ))

    current = text
    cleaned = "".join(ch for ch in current if not _is_unnecessary_control(ch))
    removed = len(current) - len(cleaned)
    if removed:
        record("control-cleanup", "1.0", "unnecessary-controls", removed,
               current, cleaned)
        current = cleaned

    composed = unicodedata.normalize("NFC", current)
    if composed != current:
        common = min(len(current), len(composed))
        differing = sum(1 for index in range(common)
                        if current[index] != composed[index])
        count = max(1, differing + abs(len(current) - len(composed)))
        record("unicode-nfc", "1.0", "canonical-composition", count,
               current, composed)
        current = composed

    space_matches = list(_SPACE_RUN.finditer(current))
    if space_matches:
        removed_spaces = sum(match.end() - match.start() - 1
                             for match in space_matches)
        collapsed = _SPACE_RUN.sub(" ", current)
        record("collapse-space-runs", "1.0", "ascii-space-runs",
               removed_spaces, current, collapsed)
        current = collapsed

    trailing_matches = list(_TRAILING_WHITESPACE.finditer(current))
    if trailing_matches:
        removed_trailing = sum(match.end() - match.start()
                               for match in trailing_matches)
        trimmed = _TRAILING_WHITESPACE.sub("", current)
        record("trim-trailing-whitespace", "1.0", "trailing-whitespace",
               removed_trailing, current, trimmed)
        current = trimmed

    return current, tuple(changes)
