"""Explicit language variants and compilation projection without normalisation.

Text is preserved byte-for-byte as a Python string: no NFC/NFD/NFKC/NFKD
normalisation, no automatic translation and no inferred equivalence.  A missing
approved variant either fails closed or produces an explicit, policy-approved
fallback diagnostic.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping, Set
from dataclasses import dataclass

from ..core.models import Scope
from .models import (
    LanguageEquivalence,
    LanguageFallbackMode,
    LanguageResolution,
    LanguageSelectionPolicy,
    LanguageVariant,
)


class LanguageProjectionError(ValueError):
    """Stable fail-closed language projection error."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True, slots=True)
class LanguageProjectionResult:
    snapshot: dict[str, object]
    resolutions: tuple[LanguageResolution, ...]
    diagnostics: tuple[str, ...]


def _entry_language_matches(value: str, requested: str) -> bool:
    return value.casefold() == requested.casefold()


def _variant_scope(variant: LanguageVariant) -> Scope:
    return variant.scope


def _eligible_variants(
    variants: tuple[LanguageVariant, ...],
    *,
    revision_id: str,
    revision_digest: str,
    language: str,
    approved_variant_ids: Set[str],
) -> tuple[list[LanguageVariant], list[LanguageVariant], list[LanguageVariant]]:
    eligible: list[LanguageVariant] = []
    uncertain: list[LanguageVariant] = []
    unapproved: list[LanguageVariant] = []
    for variant in variants:
        if (variant.source_revision_id != revision_id
                or variant.source_revision_digest_sha256 != revision_digest
                or not _entry_language_matches(variant.language, language)):
            continue
        if variant.equivalence is LanguageEquivalence.UNCERTAIN:
            uncertain.append(variant)
        elif variant.variant_id not in approved_variant_ids:
            unapproved.append(variant)
        else:
            eligible.append(variant)
    return eligible, uncertain, unapproved


def _select_variant(
    variants: tuple[LanguageVariant, ...],
    *,
    revision_id: str,
    revision_digest: str,
    language: str,
    approved_variant_ids: Set[str],
) -> tuple[LanguageVariant | None, str | None]:
    eligible, uncertain, unapproved = _eligible_variants(
        variants, revision_id=revision_id, revision_digest=revision_digest,
        language=language, approved_variant_ids=approved_variant_ids,
    )
    if len(eligible) > 1:
        raise LanguageProjectionError(
            "LANGUAGE_VARIANT_AMBIGUOUS",
            f"revision {revision_id!r} has multiple reviewed variants for language {language!r}",
        )
    if eligible:
        return eligible[0], None
    if uncertain:
        return None, "uncertain"
    if unapproved:
        return None, "unapproved"
    return None, "missing"


def project_language_snapshot(
    snapshot: Mapping[str, object],
    *,
    policy: LanguageSelectionPolicy,
    variants: tuple[LanguageVariant, ...],
    approved_variant_ids: Set[str],
) -> LanguageProjectionResult:
    """Return a projected copy of ``snapshot`` for one language policy.

    The original snapshot is never modified.  Only approved ``reviewed``
    variants replace text.  Uncertain or unapproved variants are never used.
    """
    if not isinstance(policy, LanguageSelectionPolicy):
        raise TypeError("policy must be LanguageSelectionPolicy")
    if not isinstance(variants, tuple) or any(not isinstance(item, LanguageVariant) for item in variants):
        raise TypeError("variants must be a tuple of LanguageVariant")
    result = copy.deepcopy(dict(snapshot))
    composition = result.get("composition")
    if type(composition) is not dict or type(composition.get("sections")) is not list:
        raise LanguageProjectionError("INVALID_SNAPSHOT", "snapshot lacks composition sections")
    resolutions: list[LanguageResolution] = []
    diagnostics: list[str] = []
    for section in composition["sections"]:
        if type(section) is not dict or type(section.get("entries")) is not list:
            raise LanguageProjectionError("INVALID_SNAPSHOT", "invalid composition section")
        for entry in section["entries"]:
            if type(entry) is not dict or entry.get("basis") != "approved_revision":
                continue
            revision_id = entry.get("revision_id")
            digest = entry.get("revision_digest_sha256")
            language = entry.get("language")
            if not all(type(value) is str for value in (revision_id, digest, language)):
                raise LanguageProjectionError("INVALID_SNAPSHOT", "approved entry lacks exact language metadata")
            assert isinstance(revision_id, str) and isinstance(digest, str) and isinstance(language, str)
            requested = policy.requested_language
            if _entry_language_matches(language, requested):
                resolutions.append(LanguageResolution(
                    revision_id=revision_id, requested_language=requested,
                    used_language=language, variant_id=None, mode="original", diagnostic=None,
                ))
                continue
            variant, failure = _select_variant(
                variants, revision_id=revision_id, revision_digest=digest,
                language=requested, approved_variant_ids=approved_variant_ids,
            )
            if variant is not None:
                entry["text"] = variant.text
                entry["language"] = variant.language
                entry["language_variant_id"] = variant.variant_id
                entry["language_variant_equivalence"] = variant.equivalence.value
                diagnostic = f"language_variant:{variant.variant_id}"
                diagnostics.append(diagnostic)
                resolutions.append(LanguageResolution(
                    revision_id=revision_id, requested_language=requested,
                    used_language=variant.language, variant_id=variant.variant_id,
                    mode="variant", diagnostic=diagnostic,
                ))
                continue
            # Missing usable variant.  Explain why before applying policy.
            reason = {
                "uncertain": "language_variant_uncertain",
                "unapproved": "language_variant_unapproved",
                "missing": "language_variant_missing",
            }.get(failure or "missing", "language_variant_missing")
            if policy.fallback_mode is LanguageFallbackMode.ERROR:
                if failure == "uncertain":
                    raise LanguageProjectionError(
                        "LANGUAGE_VARIANT_UNCERTAIN",
                        f"revision {revision_id!r} only has an uncertain variant for {requested!r}",
                    )
                if failure == "unapproved":
                    raise LanguageProjectionError(
                        "LANGUAGE_VARIANT_UNAPPROVED",
                        f"revision {revision_id!r} variant for {requested!r} lacks human review",
                    )
                raise LanguageProjectionError(
                    "LANGUAGE_VARIANT_MISSING",
                    f"revision {revision_id!r} has no reviewed variant for {requested!r} and policy forbids fallback",
                )
            if policy.fallback_mode is LanguageFallbackMode.ORIGINAL:
                diagnostic = f"language_fallback_original:{revision_id}:{reason}:{requested}->{language}"
                diagnostics.append(diagnostic)
                resolutions.append(LanguageResolution(
                    revision_id=revision_id, requested_language=requested,
                    used_language=language, variant_id=None,
                    mode="fallback_original", diagnostic=diagnostic,
                ))
                continue
            # NAMED fallback must resolve to another reviewed approved variant.
            fallback_language = policy.fallback_language
            assert fallback_language is not None
            fallback_variant, _fallback_failure = _select_variant(
                variants, revision_id=revision_id, revision_digest=digest,
                language=fallback_language, approved_variant_ids=approved_variant_ids,
            )
            if fallback_variant is None or fallback_variant.variant_id == (variant.variant_id if variant else None):
                raise LanguageProjectionError(
                    "LANGUAGE_FALLBACK_UNAVAILABLE",
                    f"revision {revision_id!r} has no approved {fallback_language!r} fallback variant",
                )
            entry["text"] = fallback_variant.text
            entry["language"] = fallback_variant.language
            entry["language_variant_id"] = fallback_variant.variant_id
            entry["language_variant_equivalence"] = fallback_variant.equivalence.value
            diagnostic = f"language_fallback:{reason}:{fallback_variant.variant_id}:{requested}->{fallback_language}"
            diagnostics.append(diagnostic)
            resolutions.append(LanguageResolution(
                revision_id=revision_id, requested_language=requested,
                used_language=fallback_variant.language, variant_id=fallback_variant.variant_id,
                mode="fallback_variant", diagnostic=diagnostic,
            ))
    return LanguageProjectionResult(
        snapshot=result,
        resolutions=tuple(sorted(resolutions, key=lambda item: item.revision_id)),
        diagnostics=tuple(diagnostics),
    )


__all__ = [
    "LanguageProjectionError", "LanguageProjectionResult", "project_language_snapshot",
]
