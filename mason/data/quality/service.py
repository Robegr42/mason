"""Evaluación de calidad técnica separada de la aptitud de contenido."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from mason.contracts import ContractError, canonical_json_bytes
from mason.contracts.validation import require_diagnostic_code
from mason.data.document import (Diagnostic, Document, Severity,
                                 freeze_mapping, thaw_json)
from mason.data.normalization.report import NormalizationReport
from mason.data.normalization.rules import CONSERVATIVE_PROFILE, validate_profile
from mason.data.quality.metrics import (measure_document, measure_units,
                                        technical_ratio)
from mason.data.quality.profiles import POLICY_VERSION, QualityPolicy
from mason.data.quality.language import LanguageDetector, assess_language

QUALITY_REPORT_SCHEMA_VERSION = "1.0"
QUALITY_DECISIONS = ("accept", "review", "reject", "abstain")
QUALITY_DECISION_CODES = {
    "accept": "QUALITY_ACCEPTED",
    "review": "QUALITY_REVIEW_REQUIRED",
    "reject": "QUALITY_REJECTED",
    "abstain": "QUALITY_ABSTAINED",
}
_DECISION_SEVERITIES = {
    "accept": Severity.INFO,
    "review": Severity.WARNING,
    "reject": Severity.ERROR,
    "abstain": Severity.WARNING,
}
_DECISION_MESSAGES = {
    "accept": "Quality assessment allows automatic acceptance",
    "review": "Quality assessment requires review before acceptance",
    "reject": "Quality assessment blocks acceptance",
    "abstain": "Quality assessment abstains from automatic acceptance",
}


def _fail(code: str, message: str) -> None:
    raise ContractError(code, message)


def _add_unique(target: list[str], code: str) -> None:
    if code not in target:
        target.append(code)


@dataclass(frozen=True, slots=True)
class QualityReport:
    schema_version: str
    profile: str
    extraction_quality: object
    content_quality: object
    decision: str
    reason_codes: tuple[str, ...]
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]
    abstentions: tuple[str, ...]
    content_required: bool

    def __post_init__(self) -> None:
        if self.schema_version != QUALITY_REPORT_SCHEMA_VERSION:
            _fail("UNSUPPORTED_SCHEMA_VERSION", "unsupported quality report schema")
        if type(self.profile) is not str or not self.profile.strip():
            _fail("INVALID_QUALITY_REPORT", "profile must be a nonempty string")
        canonical_json_bytes(self.profile)
        object.__setattr__(self, "extraction_quality",
                           freeze_mapping(self.extraction_quality,
                                          "extraction_quality"))
        object.__setattr__(self, "content_quality",
                           freeze_mapping(self.content_quality,
                                          "content_quality"))
        if self.decision not in QUALITY_DECISIONS:
            _fail("INVALID_QUALITY_REPORT", "unknown quality decision")
        if type(self.content_required) is not bool:
            _fail("INVALID_QUALITY_REPORT", "content_required must be bool")
        for name in ("reason_codes", "blockers", "warnings", "abstentions"):
            value = getattr(self, name)
            if type(value) is not tuple:
                _fail("INVALID_QUALITY_REPORT", f"{name} must be a tuple")
            for code in value:
                require_diagnostic_code(code, name)
        if self.decision in {"review", "reject", "abstain"} and not self.reason_codes:
            _fail("INVALID_QUALITY_REPORT",
                  "non-accept decision requires reason codes")

    @property
    def diagnostic_code(self) -> str:
        return QUALITY_DECISION_CODES[self.decision]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "profile": self.profile,
            "decision": self.decision,
            "reason_codes": list(self.reason_codes),
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
            "abstentions": list(self.abstentions),
            "calibrated": False,
            "content_required": self.content_required,
            "extraction_quality": thaw_json(self.extraction_quality),
            "content_quality": thaw_json(self.content_quality),
        }

    @classmethod
    def from_dict(cls, value: object) -> "QualityReport":
        keys = {
            "schema_version", "profile", "decision", "reason_codes",
            "blockers", "warnings", "abstentions", "calibrated",
            "content_required", "extraction_quality", "content_quality",
        }
        if type(value) is not dict or set(value) != keys:
            _fail("INVALID_QUALITY_REPORT",
                  "quality report has missing or unknown fields")
        if value["calibrated"] is not False:
            _fail("INVALID_QUALITY_REPORT", "uncalibrated reports require calibrated=false")
        for name in ("reason_codes", "blockers", "warnings", "abstentions"):
            if type(value[name]) is not list:
                _fail("INVALID_QUALITY_REPORT", f"{name} must be an array")
        return cls(
            schema_version=value["schema_version"],
            profile=value["profile"],
            extraction_quality=value["extraction_quality"],
            content_quality=value["content_quality"],
            decision=value["decision"],
            reason_codes=tuple(value["reason_codes"]),
            blockers=tuple(value["blockers"]),
            warnings=tuple(value["warnings"]),
            abstentions=tuple(value["abstentions"]),
            content_required=value["content_required"],
        )

    def diagnostic(self) -> Diagnostic:
        return Diagnostic(
            self.diagnostic_code,
            _DECISION_MESSAGES[self.decision],
            _DECISION_SEVERITIES[self.decision],
            "quality",
            details={"quality": self.to_dict()},
        )


def _normalization_removed_controls(
    report: NormalizationReport | None,
    diagnostics: tuple[Diagnostic, ...],
) -> bool:
    if report is not None and any(
            change.rule == "control-cleanup" and change.count > 0
            for change in report.changes):
        return True
    for item in diagnostics:
        if item.code != "NORMALIZATION_APPLIED":
            continue
        changes = item.details.get("changes", ())
        if not isinstance(changes, (list, tuple)):
            continue
        for change in changes:
            if (isinstance(change, Mapping)
                    and change.get("rule") == "control-cleanup"
                    and type(change.get("count")) is int
                    and change["count"] > 0):
                return True
    return False


def _normalization_summary(report: NormalizationReport | None) -> dict[str, object]:
    if report is None:
        return {
            "report_available": False,
            "profile": None,
            "changed": None,
            "changes": None,
            "changed_blocks": None,
            "abstained_blocks": None,
            "rules_sha256": None,
        }
    changed_blocks = len({change.block_id for change in report.changes})
    abstained_blocks = sum(
        1 for item in report.block_profiles if item.profile != "prose")
    return {
        "report_available": True,
        "profile": report.profile,
        "changed": report.changed,
        "changes": len(report.changes),
        "changed_blocks": changed_blocks,
        "abstained_blocks": abstained_blocks,
        "rules_sha256": report.rules_sha256,
    }


def _recovered_page_signals(document: Document) -> dict[int, Mapping[str, object]]:
    """Return post-recovery signal metadata for recovered PDF pages only."""
    recovered: dict[int, Mapping[str, object]] = {}
    for item in document.diagnostics:
        if item.code != "PDF_CHARACTER_RECOVERY":
            continue
        recovery = item.details.get("recovery")
        if not isinstance(recovery, Mapping):
            continue
        if recovery.get("policy_version") != "pdf-recovery-1":
            continue
        pages = recovery.get("pages")
        if not isinstance(pages, (list, tuple)):
            continue
        for page in pages:
            if not isinstance(page, Mapping):
                continue
            if page.get("status") != "recovered":
                continue
            page_number = page.get("page")
            signals = page.get("signals")
            if (type(page_number) is int and page_number > 0
                    and isinstance(signals, Mapping)):
                recovered[page_number] = signals
    return recovered


def _confirmed_literal_cid_markers(document: Document) -> int:
    """Count CID patterns backed by the optional CORPUS-14 PDF diagnostic.

    Without an explicit character-diagnostics report the historical lexical
    blocker remains unchanged.  A report can only waive markers it correlates
    as literal source text (never extractor artifacts).  For pages recovered by
    CORPUS-15, the post-recovery signal summary replaces the pre-recovery
    candidate comparison after the recovery diagnostic was validated.
    """
    recovered_signals = _recovered_page_signals(document)
    confirmed = 0
    for item in document.diagnostics:
        if item.code != "PDF_CHARACTER_DIAGNOSTICS":
            continue
        characters = item.details.get("characters")
        if not isinstance(characters, Mapping):
            continue
        pages = characters.get("pages")
        if not isinstance(pages, (list, tuple)):
            continue
        for page in pages:
            if not isinstance(page, Mapping):
                return 0
            page_number = page.get("page")
            signals = (recovered_signals.get(page_number)
                       if type(page_number) is int
                       else page.get("signals"))
            if not isinstance(signals, Mapping):
                signals = page.get("signals")
            if not isinstance(signals, Mapping):
                continue
            correlations = signals.get("correlations")
            if not isinstance(correlations, (list, tuple)):
                continue
            for correlation in correlations:
                if not isinstance(correlation, Mapping):
                    continue
                if correlation.get("signal") != "cid":
                    continue
                if (correlation.get("origin") != "literal_source"
                        or correlation.get("unexplained_count", 0) != 0):
                    return 0
                count = correlation.get("extracted_count", 0)
                if type(count) is int and count > 0:
                    confirmed += count
    return confirmed


def evaluate_quality(
    document: Document,
    *,
    normalization_report: NormalizationReport | None = None,
    profile: str = CONSERVATIVE_PROFILE,
    require_content_quality: bool = False,
    policy: QualityPolicy | None = None,
    source_language: str | None = None,
    detector: LanguageDetector | None = None,
) -> QualityReport:
    """Evalúa calidad técnica y declara la abstención de contenido."""
    if not isinstance(document, Document):
        _fail("INVALID_DOCUMENT", "expected Document")
    if policy is None:
        validate_profile(profile)
        if detector is not None or source_language is not None:
            _fail("INVALID_QUALITY_INPUT", "language evidence requires a quality policy")
    elif not isinstance(policy, QualityPolicy) or profile != CONSERVATIVE_PROFILE:
        _fail("INVALID_QUALITY_INPUT", "quality policy conflicts with legacy profile")
    active_profile = policy.profile if policy is not None else profile
    if type(require_content_quality) is not bool:
        _fail("INVALID_QUALITY_REPORT", "require_content_quality must be bool")
    if normalization_report is not None:
        if not isinstance(normalization_report, NormalizationReport):
            _fail("INVALID_QUALITY_REPORT", "expected NormalizationReport")
        if normalization_report.output_revision_id != document.revision.revision_id:
            _fail("INVALID_QUALITY_INPUT",
                  "normalization report belongs to another revision")

    metrics = measure_document(document)
    unicode_metrics = metrics["unicode"]
    coverage = metrics["coverage"]
    categories = metrics["categories"]
    diagnostics = document.diagnostics
    diagnostic_codes = [item.code for item in diagnostics]
    removed_controls = _normalization_removed_controls(
        normalization_report, diagnostics)
    blockers: list[str] = []
    warnings: list[str] = []
    abstentions: list[str] = []

    if not coverage["complete"]:
        _add_unique(blockers, "INCOMPLETE_COVERAGE")
    if categories["surrogate"] > 0:
        _add_unique(blockers, "INVALID_UNICODE")

    if unicode_metrics["replacement_chars"] > 0:
        if "REPLACEMENT_CHARACTER" in diagnostic_codes:
            _add_unique(blockers, "REPLACEMENT_CHARACTER")
        else:
            _add_unique(abstentions,
                        "REPLACEMENT_CHARACTER_ORIGIN_UNDETERMINED")

    if unicode_metrics["nul_chars"] > 0:
        _add_unique(blockers, "NUL_CHARACTER")
    if unicode_metrics["disallowed_control_chars"] > 0 or removed_controls:
        _add_unique(blockers, "CONTROL_CHARACTER")
    confirmed_literal_cid = _confirmed_literal_cid_markers(document)
    if (unicode_metrics["cid_markers"] > confirmed_literal_cid
            or "PDF_UNRESOLVED_CID" in diagnostic_codes):
        _add_unique(blockers, "UNRESOLVED_CID")
    if "PARTIAL_DOCUMENT" in diagnostic_codes:
        _add_unique(blockers, "INCOMPLETE_COVERAGE")
    for item in diagnostics:
        if item.severity in (Severity.ERROR, Severity.FATAL):
            _add_unique(blockers, "EXTRACTION_DIAGNOSTIC_ERROR")
    if metrics["text_blank"]:
        _add_unique(blockers, "TEXT_UNREADABLE")

    if unicode_metrics["private_use_chars"] > 0:
        _add_unique(warnings, "PUA_CHARACTERS_PRESENT")
    for item in diagnostics:
        if (item.severity is Severity.WARNING
                and item.code not in {"REPLACEMENT_CHARACTER",
                                      "PARTIAL_DOCUMENT"}):
            _add_unique(warnings, item.code)

    granular = None
    language = None
    threshold_results: list[dict[str, object]] = []
    if policy is not None:
        granular = measure_units(document)
        language = assess_language(
            document, profile=policy.profile, policy=policy.language,
            source_language=source_language, detector=detector)
        if language["reason"] in {"model_unavailable", "model_hash_mismatch",
                                  "model_invalid"}:
            _add_unique(warnings, "LANGUAGE_MODEL_UNAVAILABLE")
        if language["declared_disagrees"] is True:
            _add_unique(warnings, "LANGUAGE_DECLARATION_MISMATCH")
        for threshold in policy.thresholds:
            evidence = technical_ratio(metrics, granular, threshold.metric)
            triggered = (evidence["value"] is not None and
                         evidence["value"] >= threshold.at_least)
            threshold_results.append({"metric": threshold.metric,
                                      "action": threshold.action,
                                      "at_least": float(threshold.at_least),
                                      "triggered": triggered, **evidence})
            if triggered:
                if threshold.action == "reject":
                    _add_unique(blockers, "TECHNICAL_THRESHOLD_REJECT")
                else:
                    _add_unique(warnings, "TECHNICAL_THRESHOLD_REVIEW")

    normalization = _normalization_summary(normalization_report)
    extraction_status = ("blocked" if blockers else
                         "review" if (warnings or abstentions) else "ok")
    extraction_quality = {
        "status": extraction_status,
        "characters": metrics["characters"],
        "blocks": metrics["blocks"],
        "unicode": metrics["unicode"],
        "categories": metrics["categories"],
        "scripts": metrics["scripts"],
        "coverage": metrics["coverage"],
        "normalization": normalization,
        "extraction_diagnostics": metrics["extraction_diagnostics"],
    }
    if policy is not None:
        extraction_quality["policy"] = {"version": POLICY_VERSION,
                                         "profile": policy.profile,
                                         "thresholds": threshold_results}
        extraction_quality["units"] = granular
        extraction_quality["language"] = language
    content_quality = {
        "evaluated": False,
        "decision": "abstain",
        "reason_codes": ["CONTENT_QUALITY_NOT_CALIBRATED"],
        "profile": active_profile,
        "metrics": {
            "profile_fit": None,
            "linguistic_quality": None,
            "relevance": None,
            "overall_quality": None,
            "text_characters": metrics["characters"],
            "scripts_observed": sorted(metrics["scripts"]),
        },
        "not_applicable": [
            "profile_fit", "linguistic_quality", "relevance",
            "overall_quality",
        ],
        "orientative_score": None,
        "score_calibrated": False,
    }

    if blockers:
        decision = "reject"
        reason_codes = tuple(blockers)
    elif abstentions:
        decision = "abstain"
        reason_codes = tuple(abstentions)
    elif warnings:
        decision = "review"
        reason_codes = tuple(warnings)
    elif require_content_quality:
        decision = "abstain"
        reason_codes = ("CONTENT_QUALITY_ABSTAINED",)
    else:
        decision = "accept"
        reason_codes = ()

    return QualityReport(
        schema_version=QUALITY_REPORT_SCHEMA_VERSION,
        profile=active_profile,
        extraction_quality=extraction_quality,
        content_quality=content_quality,
        decision=decision,
        reason_codes=reason_codes,
        blockers=tuple(blockers),
        warnings=tuple(warnings),
        abstentions=tuple(abstentions),
        content_required=require_content_quality,
    )
