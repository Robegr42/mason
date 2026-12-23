"""Offline search helpers; scores are retrieval signals, not judgments."""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from mason.contracts.canonical import canonical_sha256
from mason.constitution.core.models import Candidate

ALGORITHM_VERSION = "lexical-1"


def normalize_search(text: str) -> str:
    """Fold case and whitespace only; retain punctuation, operators and Unicode."""
    return " ".join(text.casefold().split())


def exact_fingerprint(candidate: Candidate, *, language: str) -> str:
    """Fingerprint the statement and all available normative qualifiers."""
    if not language or not language.strip():
        raise ValueError("language is required")
    return canonical_sha256({
        "algorithm": ALGORITHM_VERSION,
        "language": language,
        "statement": normalize_search(candidate.suggested_statement),
        "type": candidate.suggested_type.value if candidate.suggested_type else None,
        "modality": candidate.suggested_modality.value if candidate.suggested_modality else None,
        "scope": normalize_search(candidate.suggested_scope) if candidate.suggested_scope else None,
        "conditions": [normalize_search(x) for x in candidate.conditions],
        "exceptions": [normalize_search(x) for x in candidate.exceptions],
    })


def propose_pairs(candidates: tuple[Candidate, ...], *, max_posting: int = 100) -> tuple[tuple[str, str, float], ...]:
    """Retrieve same-project/type pairs sharing tokens; results require review.

    A posting cap bounds common-word expansion. Omitted pairs are not evidence
    of independence. This primitive does not calculate a coverage report.
    """
    if max_posting < 2:
        raise ValueError("max_posting must be at least 2")
    if len({(c.project_id, c.candidate_id) for c in candidates}) != len(candidates):
        raise ValueError("duplicate candidate identity")
    tokens = [set(normalize_search(c.suggested_statement).split()) for c in candidates]
    index: dict[tuple[object, ...], list[int]] = defaultdict(list)
    for i, candidate in enumerate(candidates):
        for token in tokens[i]:
            index[(candidate.project_id, candidate.suggested_type, token)].append(i)
    pairs: set[tuple[int, int]] = set()
    for posting in index.values():
        if len(posting) <= max_posting:
            pairs.update(combinations(posting, 2))
    result = []
    for a, b in sorted(pairs):
        union = tokens[a] | tokens[b]
        score = len(tokens[a] & tokens[b]) / len(union)
        result.append((candidates[a].candidate_id, candidates[b].candidate_id, score))
    return tuple(result)
