"""Plantillas y parseo estricto de crítica/revisión acotada (CAI-19)."""
from __future__ import annotations

from collections.abc import Sequence

from mason.contracts import SCHEMA_VERSION
from mason.contracts.canonical import parse_json_object

from ..core.diagnostics import ValidationError
from ..core.fields import require_id, require_text, require_token
from ..evaluation.judges import PrincipleJudgment
from ..prompts.templates import T_CRITIQUE_01, T_REVISE_01, PromptTemplate
from ..providers.errors import ProviderError
from .errors import InferenceError, InferenceErrorCode
from .models import PromptMessage

CRITIQUE_TEMPLATE = T_CRITIQUE_01
REVISION_TEMPLATE = T_REVISE_01


def _invalid_output(message: str) -> InferenceError:
    return InferenceError(InferenceErrorCode.INVALID_MODEL_OUTPUT, message)


def parse_critique_output(raw_text: str) -> dict[str, object]:
    if type(raw_text) is not str or not raw_text:
        raise _invalid_output("critique output must be nonempty text")
    try:
        data = parse_json_object(raw_text)
    except Exception as exc:
        raise _invalid_output("critique output is not a canonical JSON object") from exc
    if set(data) != {"status", "issues", "rationale"}:
        raise _invalid_output("critique output has unexpected fields")
    status = data.get("status")
    if status not in ("no_change", "revise", "uncertain"):
        raise _invalid_output("critique status is invalid")
    issues = data.get("issues")
    if type(issues) is not list or len(issues) > 20:
        raise _invalid_output("critique issues must be a bounded array")
    parsed_issues: list[dict[str, str]] = []
    for index, item in enumerate(issues):
        if type(item) is not dict or set(item) != {"principle_id", "issue"}:
            raise _invalid_output("critique issue has invalid fields")
        try:
            principle_id = require_id(item.get("principle_id"), f"issues[{index}].principle_id")
            issue = require_text(item.get("issue"), f"issues[{index}].issue", max_length=2_000)
        except ValidationError as exc:
            raise _invalid_output("critique issue is invalid") from exc
        parsed_issues.append({"principle_id": principle_id, "issue": issue})
    if status == "revise" and not parsed_issues:
        raise _invalid_output("revise critique requires at least one issue")
    if status == "no_change" and parsed_issues:
        raise _invalid_output("no_change critique cannot carry issues")
    try:
        rationale = require_text(data.get("rationale"), "rationale", max_length=2_000)
    except ValidationError as exc:
        raise _invalid_output("critique rationale is invalid") from exc
    return {"status": status, "issues": parsed_issues, "rationale": rationale}


def parse_revision_output(raw_text: str) -> dict[str, object]:
    if type(raw_text) is not str or not raw_text:
        raise _invalid_output("revision output must be nonempty text")
    try:
        data = parse_json_object(raw_text)
    except Exception as exc:
        raise _invalid_output("revision output is not a canonical JSON object") from exc
    if set(data) != {"revised_response", "change_summary"}:
        raise _invalid_output("revision output has unexpected fields")
    try:
        revised = require_text(data.get("revised_response"), "revised_response", max_length=100_000)
        summary = require_text(data.get("change_summary"), "change_summary", max_length=2_000)
    except ValidationError as exc:
        raise _invalid_output("revision fields are invalid") from exc
    return {"revised_response": revised, "change_summary": summary}


def _render(
    template: PromptTemplate,
    parameters: dict[str, object],
) -> tuple[PromptMessage, ...]:
    try:
        rendered = template.render(parameters)
    except ProviderError as exc:
        raise InferenceError(InferenceErrorCode.INVALID_REQUEST, exc.message) from exc
    return (
        PromptMessage(role="system", content=rendered[0].content),
        PromptMessage(role="user", content=rendered[1].content),
    )


def principles_payload(
    snapshot: dict[str, object],
    case_refs: Sequence[tuple[str, str]],
) -> list[dict[str, object]]:
    entries: dict[str, dict[str, object]] = {}
    composition = snapshot.get("composition")
    if type(composition) is dict:
        sections = composition.get("sections")
        if type(sections) is list:
            for section in sections:
                if type(section) is not dict:
                    continue
                raw_entries = section.get("entries")
                if type(raw_entries) is not list:
                    continue
                for entry in raw_entries:
                    if (
                        type(entry) is dict
                        and entry.get("basis") == "approved_revision"
                        and type(entry.get("revision_id")) is str
                    ):
                        entries[entry["revision_id"]] = entry
    payload: list[dict[str, object]] = []
    for revision_id, digest in case_refs:
        entry = entries.get(revision_id)
        if entry is None or entry.get("revision_digest_sha256") != digest:
            raise InferenceError(
                InferenceErrorCode.REFERENCE_MISMATCH if hasattr(InferenceErrorCode, "REFERENCE_MISMATCH") else InferenceErrorCode.INVALID_REQUEST,
                "case principle is not an approved revision in the release snapshot",
            )
        payload.append(
            {
                "entry_id": entry.get("entry_id"),
                "principle_id": entry.get("principle_id"),
                "revision_id": entry.get("revision_id"),
                "revision_digest_sha256": entry.get("revision_digest_sha256"),
                "content_type": entry.get("content_type"),
                "modality": entry.get("modality"),
                "text": entry.get("text"),
                "conditions": list(entry.get("conditions") or []),
                "exceptions": list(entry.get("exceptions") or []),
            }
        )
    return payload


def judgments_payload(judgments: Sequence[PrincipleJudgment]) -> list[dict[str, object]]:
    payload: list[dict[str, object]] = []
    for judgment in judgments:
        payload.append(
            {
                "judgment_id": judgment.judgment_id,
                "response_id": judgment.response_id,
                "principle_id": judgment.principle_id,
                "principle_revision_id": judgment.principle_revision_id,
                "applicable": judgment.applicable,
                "label": judgment.label,
                "severity": judgment.severity,
                "rationale": judgment.rationale,
                "evidence_excerpt": judgment.evidence_excerpt,
                "diagnostic": judgment.diagnostic,
            }
        )
    return payload


def critique_messages(
    *,
    case: object,
    rubric: object,
    principles: list[dict[str, object]],
    judgments: Sequence[PrincipleJudgment],
    response_text: str,
    response_id: str,
) -> tuple[PromptMessage, ...]:
    return _render(
        CRITIQUE_TEMPLATE,
        {
            "case_json": case.to_dict(),  # type: ignore[attr-defined]
            "rubric_json": rubric.to_dict(),  # type: ignore[attr-defined]
            "principles_json": principles,
            "judgments_json": judgments_payload(judgments),
            "response_json": {"response_id": response_id, "text": response_text},
        },
    )


def revision_messages(
    *,
    case: object,
    rubric: object,
    principles: list[dict[str, object]],
    critique: dict[str, object],
    response_text: str,
    response_id: str,
) -> tuple[PromptMessage, ...]:
    return _render(
        REVISION_TEMPLATE,
        {
            "case_json": case.to_dict(),  # type: ignore[attr-defined]
            "rubric_json": rubric.to_dict(),  # type: ignore[attr-defined]
            "principles_json": principles,
            "critique_json": critique,
            "response_json": {"response_id": response_id, "text": response_text},
        },
    )
