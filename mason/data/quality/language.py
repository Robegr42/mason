"""Offline language evidence from an explicitly supplied local lexicon."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Protocol

from mason.contracts import sha256_bytes
from mason.data.quality.profiles import LanguagePolicy, language_eligible

POLICY_VERSION = "language-evidence-2"
MAX_MODEL_BYTES = 256 * 1024
MAX_BLOCKS = 5_000
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_LABEL = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})?$", re.ASCII)


@dataclass(frozen=True, slots=True)
class Detection:
    labels: tuple[str, ...] = ()
    evidence_hits: int = 0
    token_count: int = 0
    confidence: float | None = None

    def __post_init__(self) -> None:
        if (type(self.labels) is not tuple or
                any(type(label) is not str or not _LABEL.fullmatch(label)
                    for label in self.labels) or
                len(set(self.labels)) != len(self.labels) or
                type(self.evidence_hits) is not int or
                type(self.token_count) is not int or
                not 0 <= self.evidence_hits <= self.token_count or
                (self.confidence is not None and
                 (type(self.confidence) not in (int, float) or
                  not 0 <= self.confidence <= 1))):
            raise ValueError("invalid language detection")


class LanguageDetector(Protocol):
    name: str
    version: str

    def detect(self, text: str, block_id: str) -> Detection: ...


@dataclass(frozen=True, slots=True)
class FakeDetector:
    """Deterministic injected detector for contract tests, never a pipeline default."""
    results: dict[str, Detection]
    name: str = "fake"
    version: str = "1"

    def detect(self, text: str, block_id: str) -> Detection:
        return self.results.get(block_id, Detection())


class LocalLexiconDetector:
    name = "local_lexicon"

    def __init__(self, model: dict[str, object], version: str) -> None:
        if type(model) is not dict or set(model) != {"schema_version", "languages"}:
            raise ValueError("invalid_model")
        if model["schema_version"] != "1" or type(model["languages"]) is not dict:
            raise ValueError("invalid_model")
        languages = model["languages"]
        if not 2 <= len(languages) <= 16:
            raise ValueError("invalid_model")
        words: dict[str, str] = {}
        for label, tokens in languages.items():
            if (type(label) is not str or not _LABEL.fullmatch(label)
                    or type(tokens) is not list or not 3 <= len(tokens) <= 2048):
                raise ValueError("invalid_model")
            for token in tokens:
                if (type(token) is not str or not 2 <= len(token) <= 32
                        or not _WORD.fullmatch(token)):
                    raise ValueError("invalid_model")
                key = token.casefold()
                if key in words:
                    raise ValueError("ambiguous_model_token")
                words[key] = label
        self.words = words
        self.version = version

    def detect(self, text: str, block_id: str) -> Detection:
        tokens = _WORD.findall(text.casefold())
        counts: dict[str, int] = {}
        distinct = {}
        for token in tokens:
            label = self.words.get(token)
            if label:
                counts[label] = counts.get(label, 0) + 1
                distinct.setdefault(label, set()).add(token)
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        labels = tuple(label for label, hits in ranked if len(distinct[label]) >= 3)
        if len(labels) == 1 and len(ranked) > 1 and ranked[0][1] < ranked[1][1] * 2:
            labels = ()
        return Detection(labels, sum(counts.values()), len(tokens))


def _load_detector(policy: LanguagePolicy) -> tuple[LanguageDetector | None, str | None]:
    if policy.backend == "disabled":
        return None, "disabled"
    path = policy.model_path
    assert isinstance(path, Path)
    try:
        if not path.is_file() or path.stat().st_size > MAX_MODEL_BYTES:
            return None, "model_unavailable"
        raw = path.read_bytes()
        if len(raw) > MAX_MODEL_BYTES:
            return None, "model_unavailable"
        if sha256_bytes(raw) != policy.model_sha256:
            return None, "model_hash_mismatch"
        model = json.loads(raw.decode("utf-8"))
        return LocalLexiconDetector(model, policy.model_version), None
    except (OSError, UnicodeError, ValueError, TypeError):
        return None, "model_invalid"


def assess_language(document, *, profile: str, policy: LanguagePolicy,
                    source_language: str | None = None,
                    detector: LanguageDetector | None = None) -> dict[str, object]:
    """Return bounded, text-free evidence; failure yields und, never a gate."""
    if detector is None:
        detector, unavailable = _load_detector(policy)
    else:
        unavailable = None
    leaves = document.leaves()
    eligible = [leaf for leaf in leaves if leaf.text and
                language_eligible(leaf.kind, profile)]
    blocks: list[dict[str, object]] = []
    all_labels: set[str] = set()
    for leaf in eligible[:MAX_BLOCKS]:
        detection = detector.detect(leaf.text, leaf.block_id) if detector else Detection()
        labels = detection.labels
        if (any(type(label) is not str or not _LABEL.fullmatch(label)
                for label in labels) or len(set(labels)) != len(labels)
                or detection.evidence_hits < 0 or detection.token_count < 0):
            labels = ()
        all_labels.update(labels)
        blocks.append({"block_id": leaf.block_id, "kind": leaf.kind,
                       "page": leaf.page, "labels": list(labels),
                       "status": "mixed" if len(labels) > 1 else
                                 "detected" if labels else "und",
                       "evidence_hits": detection.evidence_hits,
                       "token_count": detection.token_count,
                       "evidence_share": (detection.evidence_hits / detection.token_count
                                          if detection.token_count else None),
                       "confidence": detection.confidence})
    detected = sum(bool(item["labels"]) for item in blocks)
    declared = source_language.casefold().split("-", 1)[0] if source_language else None
    return {"policy_version": POLICY_VERSION,
            "backend": detector.name if detector else policy.backend,
            "backend_version": detector.version if detector else None,
            "model_sha256": policy.model_sha256,
            "model_version": policy.model_version,
            "license_id": policy.license_id,
            "status": "mixed" if len(all_labels) > 1 else
                      "detected" if all_labels else "und",
            "labels": sorted(all_labels),
            "reason": unavailable if detector is None else
                      "insufficient_evidence" if not all_labels else None,
            "source_declared": source_language,
            "declared_disagrees": (declared not in all_labels if
                                   declared and all_labels else None),
            "coverage": {"total_blocks": len(leaves),
                         "eligible_blocks": len(eligible),
                         "assessed_blocks": len(blocks),
                         "detected_blocks": detected,
                         "truncated": len(eligible) > MAX_BLOCKS},
            "blocks": blocks}
