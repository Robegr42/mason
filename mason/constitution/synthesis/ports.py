"""Contracts for offline synthesis storage and explicitly supplied authority.

No implementation loads language models or network resources.  Authority is
never inferred from text; callers must supply an AuthorityPolicy explicitly or
the affected normative revisions remain blocked/unknown.
"""

from __future__ import annotations

from typing import Protocol

from .models import AuthorityPolicy, DraftComposition, IntrinsicValidationReport


class AuthorityPolicyProvider(Protocol):
    def get_authority_policy(self, project_id: str) -> AuthorityPolicy | None: ...


class SynthesisRepository(Protocol):
    def get_draft_composition(self, project_id: str, composition_id: str) -> DraftComposition: ...

    def list_draft_compositions(
        self, project_id: str, *, draft_id: str | None = None
    ) -> tuple[DraftComposition, ...]: ...

    def get_intrinsic_validation_report(
        self, project_id: str, report_id: str
    ) -> IntrinsicValidationReport: ...

    def list_intrinsic_validation_reports(
        self,
        project_id: str,
        *,
        draft_id: str | None = None,
        composition_id: str | None = None,
        draft_content_sha256: str | None = None,
    ) -> tuple[IntrinsicValidationReport, ...]: ...


__all__ = ["AuthorityPolicyProvider", "SynthesisRepository"]
