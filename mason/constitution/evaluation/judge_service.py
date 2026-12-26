"""Fachada pública de jueces, comparación A/B, calibración y reportes (CAI-18)."""

from __future__ import annotations

from .calibration import (
    HumanCalibrationLabel,
    add_human_label,
    compute_calibration,
    create_calibration_label,
    get_human_label,
    list_human_labels,
    record_human_label,
    register_calibration_label,
    register_human_label,
)
from .judges import (
    AB_CHOICES,
    AB_TEMPLATE_ID,
    AB_TEMPLATE_VERSION,
    AB_STATUSES,
    APPLICABLE_VALUES,
    JUDGMENT_LABELS,
    JUDGMENT_TEMPLATE_ID,
    JUDGMENT_TEMPLATE_VERSION,
    ABComparison,
    ABComparisonInput,
    JudgmentInput,
    PrincipleJudgment,
    invalid_judgment_payload,
    parse_ab_payload,
    parse_judgment_payload,
    resolve_ab_choice,
)
from .judgments import (
    JudgmentContext,
    JudgmentRun,
    build_comparison_input,
    build_judgment_input,
    compare_responses,
    get_comparison,
    get_judgment,
    get_judgment_run,
    judge_principle,
    list_comparisons,
    list_judgment_runs,
    list_judgments,
    load_judgment_context,
    run_ab_comparison,
    run_principle_judgment,
)
from .metrics import (
    JudgmentReport,
    build_report,
    calibration_summary,
    compute_comparison_metrics,
    compute_judgment_metrics,
    compute_report,
    compute_report_data,
    create_report,
    generate_report,
    get_report,
    list_reports,
)

# Alias intuitivos para consumidores y pruebas.
run_judge = run_principle_judgment
judge_response = run_principle_judgment
compare_ab = run_ab_comparison
register_label = register_human_label
create_judgment_report = create_report
compute_metrics = compute_judgment_metrics
load_judgment = get_judgment
load_comparison = get_comparison
load_report = get_report
load_human_label = get_human_label

__all__ = [
    "AB_CHOICES",
    "AB_STATUSES",
    "AB_TEMPLATE_ID",
    "AB_TEMPLATE_VERSION",
    "ABComparison",
    "ABComparisonInput",
    "APPLICABLE_VALUES",
    "HumanCalibrationLabel",
    "JUDGMENT_LABELS",
    "JUDGMENT_TEMPLATE_ID",
    "JUDGMENT_TEMPLATE_VERSION",
    "JudgmentContext",
    "JudgmentInput",
    "JudgmentReport",
    "JudgmentRun",
    "PrincipleJudgment",
    "add_human_label",
    "build_comparison_input",
    "build_judgment_input",
    "build_report",
    "calibration_summary",
    "compare_ab",
    "compare_responses",
    "compute_calibration",
    "compute_comparison_metrics",
    "compute_judgment_metrics",
    "compute_metrics",
    "compute_report",
    "compute_report_data",
    "create_calibration_label",
    "create_judgment_report",
    "create_report",
    "generate_report",
    "get_comparison",
    "get_human_label",
    "get_judgment",
    "get_judgment_run",
    "get_report",
    "invalid_judgment_payload",
    "judge_principle",
    "judge_response",
    "list_comparisons",
    "list_human_labels",
    "list_judgment_runs",
    "list_judgments",
    "list_reports",
    "load_comparison",
    "load_human_label",
    "load_judgment",
    "load_judgment_context",
    "load_report",
    "parse_ab_payload",
    "parse_judgment_payload",
    "record_human_label",
    "register_calibration_label",
    "register_human_label",
    "register_label",
    "resolve_ab_choice",
    "run_ab_comparison",
    "run_judge",
    "run_principle_judgment",
]
