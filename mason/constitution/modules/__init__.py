"""Constitutional core/overlay modules, composition and language variants (CAI-24)."""
from .models import (
    ComposedModule, ComposedRelation, CompositionDraftLink, CompositionFinding,
    CompositionFindingCode, CompositionPolicy, CompositionRevisionMapping,
    CompositionRule, CompositionRuleRef, CompositionStatus, CompositionView,
    LanguageEquivalence, LanguageFallbackMode, LanguageResolution,
    LanguageSelectionPolicy, LanguageVariant, LanguageVariantOrigin,
    ModuleDependency, ModuleEvaluationArm, ModuleEvaluationCase,
    ModuleEvaluationCategory, ModuleEvaluationProtocol, ModuleEvaluationReport,
    ModuleKind, ModuleManifest, ModuleRef, ModuleRevisionRef,
    ModuleSourcePermission, RuleKind,
)
from .composition import ConflictSignal, build_view_snapshot, compose_view
from .language import LanguageProjectionError, LanguageProjectionResult, project_language_snapshot
from .service import (
    CompositionDraftResult, approved_language_variant_ids, compose_project_modules,
    create_authorized_composition_draft, freeze_composition_policy,
    get_composition_draft_link, get_composition_policy, get_composition_rule,
    get_composition_view, get_language_variant, get_module_manifest,
    list_composition_views, list_language_variants, list_module_manifests,
    project_composition_view_language, queue_module_review,
    register_composition_rule, register_language_variant, register_module_manifest,
    require_current_composition_view,
)
from .evaluation import (
    freeze_module_evaluation_protocol, get_module_evaluation_protocol,
    get_module_evaluation_report, run_module_evaluation,
)

__all__ = [
    "ComposedModule", "ComposedRelation", "CompositionDraftLink", "CompositionDraftResult",
    "CompositionFinding", "CompositionFindingCode", "CompositionPolicy",
    "CompositionRevisionMapping", "CompositionRule", "CompositionRuleRef",
    "CompositionStatus", "CompositionView", "ConflictSignal", "LanguageEquivalence",
    "LanguageFallbackMode", "LanguageProjectionError", "LanguageProjectionResult",
    "LanguageResolution", "LanguageSelectionPolicy", "LanguageVariant",
    "LanguageVariantOrigin", "ModuleDependency", "ModuleEvaluationArm",
    "ModuleEvaluationCase", "ModuleEvaluationCategory", "ModuleEvaluationProtocol",
    "ModuleEvaluationReport", "ModuleKind", "ModuleManifest", "ModuleRef",
    "ModuleRevisionRef", "ModuleSourcePermission", "RuleKind",
    "approved_language_variant_ids", "build_view_snapshot", "compose_project_modules",
    "compose_view", "create_authorized_composition_draft", "freeze_composition_policy",
    "freeze_module_evaluation_protocol", "get_composition_draft_link",
    "get_composition_policy", "get_composition_rule", "get_composition_view",
    "get_language_variant", "get_module_evaluation_protocol",
    "get_module_evaluation_report", "get_module_manifest", "list_composition_views",
    "list_language_variants", "list_module_manifests",
    "project_composition_view_language", "project_language_snapshot",
    "queue_module_review", "register_composition_rule", "register_language_variant",
    "register_module_manifest", "require_current_composition_view",
    "run_module_evaluation",
]
