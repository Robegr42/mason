"""Conservative page-level selection of existing PDF text layers."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .pdf_backends import PageAttempt

_CID = re.compile(r"\(cid:\d+\)", re.IGNORECASE)


def signals(text: str) -> dict[str, int]:
    return {
        "replacement": text.count("\ufffd"),
        "pua": sum(unicodedata.category(char) == "Co" for char in text),
        "controls": sum(unicodedata.category(char) == "Cc"
                        and char not in "\n\r\t" for char in text),
        "cid": len(_CID.findall(text)),
    }


def suspicious(text: str) -> bool:
    return any(signals(text).values())


def _normalized(text: str) -> str:
    return " ".join(text.split())


@dataclass(frozen=True, slots=True)
class Choice:
    selected: PageAttempt | None
    reason: str


def choose(primary: PageAttempt, alternatives: tuple[PageAttempt, ...]) -> Choice:
    usable = [item for item in (primary, *alternatives)
              if item.status == "text" and item.text.strip()
              and not suspicious(item.text)]
    if not usable:
        return Choice(None, "no_clean_candidate")
    normalized = {_normalized(item.text) for item in usable}
    if len(normalized) > 1:
        return Choice(None, "divergent_candidates")
    return Choice(usable[0], "unique_clean_text")
