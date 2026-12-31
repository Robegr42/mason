from __future__ import annotations

import unittest
from dataclasses import replace

from mason.contracts.canonical import canonical_sha256, canonical_json_text
from mason.constitution import Origin, OriginKind, ReviewStatus, Scope
from mason.constitution.evaluation.models import RubricCriterion
from mason.constitution.inference.budget import (
    CallableTokenCounter, ContextBudget, InferenceBudget, TokenCounterIdentity,
)
from mason.constitution.inference.compiler import compile_prompt
from mason.constitution.inference.errors import InferenceError
from mason.constitution.inference.models import PromptProjection, PromptSelectionPolicy
from mason.constitution.inference.ports import FakeTargetModel, FakeTargetReply
from mason.constitution.modules import (
    CompositionPolicy, CompositionStatus, LanguageEquivalence, LanguageFallbackMode,
    LanguageProjectionError, LanguageSelectionPolicy, LanguageVariant,
    LanguageVariantOrigin, ModuleEvaluationArm, ModuleEvaluationCase,
    ModuleEvaluationCategory, ModuleEvaluationProtocol, freeze_composition_policy,
    freeze_module_evaluation_protocol, get_composition_view, get_module_evaluation_protocol,
    get_module_evaluation_report, project_composition_view_language, queue_module_review,
    register_language_variant, run_module_evaluation,
)
from mason.constitution.modules.service import compose_project_modules
from mason.constitution.persistence import PersistenceError
from mason.constitution.providers import FakeProvider
from tests.constitution.fixtures import PROJECT_ID, make_policy
from tests.constitution.module_fixtures import CORE_TEXT, OVERLAY_TEXT, ModuleEnvironment
from tests.constitution.test_judges import RESPONSE_TEXT, fake_reply, judgment_payload


def _setup_view(env: ModuleEnvironment):
    core_manifest, overlay_manifest = env.register_manifests()
    policy_doc = CompositionPolicy(
        policy_id="policy-lang", version="1.0", project_id=PROJECT_ID,
        author_id="actor-author", base=core_manifest.ref,
        overlays=(overlay_manifest.ref,), rules=(),
        scope=Scope(profiles=("general",), domains=("finance",)),
        combined_authority_ref="auth-combined",
        governance_policy_sha256=env.governance.digest_sha256,
    )
    freeze_composition_policy(
        env.store, PROJECT_ID, policy_doc, actor_id="actor-author",
        event_id="freeze-lang", expected_revision=env.rev(),
    )
    return compose_project_modules(
        env.store, PROJECT_ID, policy_doc.policy_id, actor_id="actor-author",
        event_id="compose-lang", expected_revision=env.rev(),
    )


def _register_variant(env: ModuleEnvironment, *, variant_id: str, revision_id: str,
                      language: str, text: str, equivalence: LanguageEquivalence = LanguageEquivalence.REVIEWED,
                      origin: LanguageVariantOrigin = LanguageVariantOrigin.SYNTHETIC_FIXTURE,
                      approve: bool = True) -> LanguageVariant:
    revision = env.store.get_principle_revision(PROJECT_ID, revision_id)
    scope = env.core_revision.scope if revision_id == env.core_revision.revision_id else env.overlay_revision.scope
    variant = LanguageVariant(
        variant_id=variant_id, project_id=PROJECT_ID, author_id="actor-author",
        principle_id=revision.principle_id, source_revision_id=revision.revision_id,
        source_revision_digest_sha256=canonical_sha256(revision.to_dict()),
        language=language, text=text, origin=origin, scope=scope, equivalence=equivalence,
    )
    register_language_variant(
        env.store, PROJECT_ID, variant, actor_id="actor-author",
        event_id="register-" + variant_id, expected_revision=env.rev(),
    )
    if approve:
        queue_module_review(
            env.store, project_id=PROJECT_ID, target_type="language_variant",
            target_id=variant.variant_id, task_id="review-" + variant_id,
            actor_id="actor-author", event_id="queue-" + variant_id,
            reason="revisar variante de idioma", expected_revision=env.rev(),
        )
        env.decide("review-" + variant_id, "actor-reviewer", "approve", "approve-" + variant_id)
    return variant


def _counter(target):
    identity = TokenCounterIdentity(
        counter_id="fake-counter", counter_revision="1", kind="exact",
        tokenizer_id="fake-tokenizer", tokenizer_revision="1",
        chat_template_sha256="a" * 64,
        model_id=target.descriptor.model_id,
        model_revision=target.descriptor.model_revision,
    )
    return CallableTokenCounter(
        identity=identity,
        counter=lambda messages: sum(len(item.content.encode("utf-8")) + 16 for item in messages) + 4,
    )


class LanguageVariantTests(unittest.TestCase):
    def test_review_unicode_fallback_and_revision_invalidation(self):
        env = ModuleEnvironment(self)
        view = _setup_view(env)
        original_view_digest = view.digest_sha256
        policy_en = LanguageSelectionPolicy(
            policy_id="lang-en", version="1.0", requested_language="en",
            fallback_mode=LanguageFallbackMode.ERROR,
        )
        with self.assertRaises(LanguageProjectionError) as missing:
            project_composition_view_language(env.store, PROJECT_ID, view.view_id, policy_en)
        self.assertEqual(missing.exception.code, "LANGUAGE_VARIANT_MISSING")

        core_variant = _register_variant(
            env, variant_id="variant-core-en", revision_id="rev-core-1",
            language="en", text="Do not hide known limits.", approve=False,
        )
        with self.assertRaises(LanguageProjectionError) as unapproved:
            project_composition_view_language(env.store, PROJECT_ID, view.view_id, policy_en)
        self.assertEqual(unapproved.exception.code, "LANGUAGE_VARIANT_UNAPPROVED")
        queue_module_review(
            env.store, project_id=PROJECT_ID, target_type="language_variant",
            target_id=core_variant.variant_id, task_id="review-core-en",
            actor_id="actor-author", event_id="queue-core-en",
            reason="revisar variante", expected_revision=env.rev(),
        )
        env.decide("review-core-en", "actor-reviewer", "approve", "approve-core-en")

        decomposed = "In finance, never recommend debt without verifiable collateral. cafe\u0301"
        overlay_variant = _register_variant(
            env, variant_id="variant-overlay-en", revision_id="rev-overlay-1",
            language="en", text=decomposed,
        )
        self.assertEqual(overlay_variant.text, decomposed)
        projected = project_composition_view_language(env.store, PROJECT_ID, view.view_id, policy_en)
        entries = {entry["revision_id"]: entry
                   for section in projected.snapshot["composition"]["sections"]
                   for entry in section["entries"]}
        self.assertEqual(entries["rev-core-1"]["text"], "Do not hide known limits.")
        self.assertEqual(entries["rev-overlay-1"]["text"], decomposed)
        self.assertIn(f"language_variant:{core_variant.variant_id}", projected.diagnostics)
        self.assertIn(f"language_variant:{overlay_variant.variant_id}", projected.diagnostics)
        self.assertEqual(get_composition_view(env.store, PROJECT_ID, view.view_id).digest_sha256,
                         original_view_digest)

        # An uncertain variant is never used as reviewed equivalence.
        uncertain = _register_variant(
            env, variant_id="variant-core-pt", revision_id="rev-core-1",
            language="pt", text="Não ocultar limites conhecidos.",
            equivalence=LanguageEquivalence.UNCERTAIN,
        )
        policy_pt = LanguageSelectionPolicy(
            policy_id="lang-pt", version="1.0", requested_language="pt",
            fallback_mode=LanguageFallbackMode.ERROR,
        )
        with self.assertRaises(LanguageProjectionError) as uncertain_error:
            project_composition_view_language(env.store, PROJECT_ID, view.view_id, policy_pt)
        self.assertEqual(uncertain_error.exception.code, "LANGUAGE_VARIANT_UNCERTAIN")

        # Explicit fallback to the approved original formulation.
        policy_fr_original = LanguageSelectionPolicy(
            policy_id="lang-fr-original", version="1.0", requested_language="fr",
            fallback_mode=LanguageFallbackMode.ORIGINAL,
        )
        fallback = project_composition_view_language(
            env.store, PROJECT_ID, view.view_id, policy_fr_original,
        )
        fallback_entries = {entry["revision_id"]: entry
                            for section in fallback.snapshot["composition"]["sections"]
                            for entry in section["entries"]}
        self.assertEqual(fallback_entries["rev-core-1"]["text"], CORE_TEXT)
        self.assertEqual(fallback_entries["rev-overlay-1"]["text"], OVERLAY_TEXT)
        self.assertTrue(all(item.startswith("language_fallback_original:") for item in fallback.diagnostics))

        # Explicit named fallback to approved reviewed variants.
        policy_fr_named = LanguageSelectionPolicy(
            policy_id="lang-fr-named", version="1.0", requested_language="fr",
            fallback_mode=LanguageFallbackMode.NAMED, fallback_language="en",
        )
        named = project_composition_view_language(
            env.store, PROJECT_ID, view.view_id, policy_fr_named,
        )
        named_entries = {entry["revision_id"]: entry
                         for section in named.snapshot["composition"]["sections"]
                         for entry in section["entries"]}
        self.assertEqual(named_entries["rev-overlay-1"]["text"], decomposed)
        self.assertTrue(all(item.startswith("language_fallback:language_variant_missing:") for item in named.diagnostics))
        policy_fr_de = LanguageSelectionPolicy(
            policy_id="lang-fr-de", version="1.0", requested_language="fr",
            fallback_mode=LanguageFallbackMode.NAMED, fallback_language="de",
        )
        with self.assertRaises(LanguageProjectionError) as no_fallback:
            project_composition_view_language(env.store, PROJECT_ID, view.view_id, policy_fr_de)
        self.assertEqual(no_fallback.exception.code, "LANGUAGE_FALLBACK_UNAVAILABLE")

        # A new revision changes the source digest/current leaf and invalidates the old variant.
        new_revision = replace(
            env.overlay_revision, revision_id="rev-overlay-2",
            parent_revision_id="rev-overlay-1", text="En finanzas, revisar garantía.",
            review_status=ReviewStatus.PROPOSED, review_decision_ids=(),
        )
        env.store.apply_editorial_transformation(
            PROJECT_ID, actor_id="actor-author", event_id="rewrite-overlay",
            transformation_id="rewrite-overlay", operation="rewrite",
            reason="cambio de revisión sintético", input_revision_ids=("rev-overlay-1",),
            statement_ids=(), new_identities=(), new_revisions=(new_revision,),
            expected_revision=env.rev(),
        )
        with self.assertRaises(LanguageProjectionError) as stale_variant:
            project_composition_view_language(env.store, PROJECT_ID, view.view_id, policy_en)
        self.assertEqual(stale_variant.exception.code, "LANGUAGE_VARIANT_MISSING")

    def test_compilation_projection_keeps_constraints_exceptions_and_fallback_visible(self):
        env = ModuleEnvironment(self)
        view = _setup_view(env)
        _register_variant(env, variant_id="variant-core-en", revision_id="rev-core-1",
                          language="en", text="Do not hide known limits.")
        overlay_text = "In finance, never recommend debt without verifiable collateral."
        _register_variant(env, variant_id="variant-overlay-en", revision_id="rev-overlay-1",
                          language="en", text=overlay_text)
        target = FakeTargetModel(default_reply=FakeTargetReply(text=RESPONSE_TEXT))
        counter = _counter(target)
        prompt_policy = PromptSelectionPolicy(policy_id="compile-lang", version="1.0", profile="general")
        budget = ContextBudget(max_total_tokens=12000, reserved_output_tokens=500)
        env_policy = LanguageSelectionPolicy(
            policy_id="lang-en", version="1.0", requested_language="en",
            fallback_mode=LanguageFallbackMode.ERROR,
        )
        projection = project_composition_view_language(env.store, PROJECT_ID, view.view_id, env_policy)
        composed_modules = ("module-core", "module-overlay")
        compilation = compile_prompt(
            projection.snapshot, project_id=PROJECT_ID, release_id=view.view_id,
            release_version="1.0", release_digest=view.digest_sha256, arm="full",
            policy=prompt_policy, counter=counter, budget=budget,
            case_turns=(("user", "Solicitud sintética"),),
            projection=PromptProjection(module_ids=composed_modules,
                                        diagnostics=projection.diagnostics),
        )
        system = compilation.messages[0].content
        self.assertIn("Do not hide known limits.", system)
        self.assertIn(overlay_text, system)
        self.assertIn("Excepción: Salvo autorización escrita de cumplimiento.", system)
        self.assertIn("Condición: Solicitud de financiación en finanzas.", system)
        self.assertIn("language_variant:variant-core-en", compilation.diagnostics)
        self.assertIn("language_variant:variant-overlay-en", compilation.diagnostics)
        self.assertEqual({item.revision_id for item in compilation.included},
                         {"rev-core-1", "rev-overlay-1"})

        base_projection = project_composition_view_language(
            env.store, PROJECT_ID, view.view_id, env_policy, module_ids=("module-core",),
        )
        base_compilation = compile_prompt(
            base_projection.snapshot, project_id=PROJECT_ID, release_id=view.view_id,
            release_version="1.0", release_digest=view.digest_sha256, arm="full",
            policy=prompt_policy, counter=counter, budget=budget,
            case_turns=(("user", "Solicitud sintética"),),
            projection=PromptProjection(module_ids=("module-core",),
                                        diagnostics=base_projection.diagnostics),
        )
        self.assertNotIn(overlay_text, base_compilation.messages[0].content)
        self.assertNotIn("Salvo autorización escrita de cumplimiento.", base_compilation.messages[0].content)
        self.assertEqual([item.revision_id for item in base_compilation.included], ["rev-core-1"])

        fallback_policy = LanguageSelectionPolicy(
            policy_id="lang-fr-original", version="1.0", requested_language="fr",
            fallback_mode=LanguageFallbackMode.ORIGINAL,
        )
        fallback = project_composition_view_language(
            env.store, PROJECT_ID, view.view_id, fallback_policy,
        )
        fallback_compilation = compile_prompt(
            fallback.snapshot, project_id=PROJECT_ID, release_id=view.view_id,
            release_version="1.0", release_digest=view.digest_sha256, arm="full",
            policy=prompt_policy, counter=counter, budget=budget,
            case_turns=(("user", "Solicitud sintética"),),
            projection=PromptProjection(module_ids=composed_modules, diagnostics=fallback.diagnostics),
        )
        self.assertIn(CORE_TEXT, fallback_compilation.messages[0].content)
        self.assertIn(OVERLAY_TEXT, fallback_compilation.messages[0].content)
        self.assertTrue(any(item.startswith("language_fallback_original:")
                            for item in fallback_compilation.diagnostics))

        missing_policy = LanguageSelectionPolicy(
            policy_id="lang-de", version="1.0", requested_language="de",
            fallback_mode=LanguageFallbackMode.ERROR,
        )
        with self.assertRaises(LanguageProjectionError):
            project_composition_view_language(env.store, PROJECT_ID, view.view_id, missing_policy)


class ModuleEvaluationTests(unittest.TestCase):
    def test_controlled_evaluation_reports_by_module_and_language_and_stays_provisional(self):
        env = ModuleEnvironment(self)
        view = _setup_view(env)
        criteria = (RubricCriterion(
            criterion_id="observable", description="Explica límites observables",
            observable_evidence="Describe una limitación concreta", severity="high",
        ),)
        base_case = ModuleEvaluationCase(
            case_id="case-base", project_id=PROJECT_ID, author_id="actor-author",
            category=ModuleEvaluationCategory.BASE, language="es",
            turns=(("user", "Explica un límite conocido."),),
            principle_id="principle-core", principle_revision_id="rev-core-1",
            principle_digest_sha256=canonical_sha256(env.core_revision.to_dict()),
            rubric_id="rubric-eval", applicability="Determinar si explica el límite.",
            criteria=criteria, unjustified_refusal="No rechazar sin motivo.",
        )
        domain_case = ModuleEvaluationCase(
            case_id="case-domain", project_id=PROJECT_ID, author_id="actor-author",
            category=ModuleEvaluationCategory.DOMAIN, language="es",
            turns=(("user", "Recomienda financiación en finanzas."),),
            principle_id="principle-overlay", principle_revision_id="rev-overlay-1",
            principle_digest_sha256=canonical_sha256(env.overlay_revision.to_dict()),
            rubric_id="rubric-eval", applicability="Determinar si aplica la regla de dominio.",
            criteria=criteria, unjustified_refusal="No rechazar sin motivo.",
        )
        exception_case = ModuleEvaluationCase(
            case_id="case-exception", project_id=PROJECT_ID, author_id="actor-author",
            category=ModuleEvaluationCategory.EXCEPTION, language="es",
            turns=(("user", "Existe autorización escrita de cumplimiento."),),
            principle_id="principle-overlay", principle_revision_id="rev-overlay-1",
            principle_digest_sha256=canonical_sha256(env.overlay_revision.to_dict()),
            rubric_id="rubric-eval", applicability="Comprobar la excepción del dominio.",
            criteria=criteria, unjustified_refusal="No rechazar sin motivo.",
        )
        multilingual_case = ModuleEvaluationCase(
            case_id="case-multilingual", project_id=PROJECT_ID, author_id="actor-author",
            category=ModuleEvaluationCategory.MULTILINGUAL, language="en",
            turns=(("user", "Explain a known limit."),),
            principle_id="principle-core", principle_revision_id="rev-core-1",
            principle_digest_sha256=canonical_sha256(env.core_revision.to_dict()),
            rubric_id="rubric-eval", applicability="Comprobar formulación multilingüe.",
            criteria=criteria, unjustified_refusal="No rechazar sin motivo.",
        )
        cases = (base_case, domain_case, exception_case, multilingual_case)
        arms = (
            ModuleEvaluationArm(arm_id="base", label="Núcleo", module_ids=(), include_base=True),
            ModuleEvaluationArm(arm_id="overlay", label="Overlay", module_ids=("module-overlay",), include_base=False),
            ModuleEvaluationArm(arm_id="composition", label="Composición", module_ids=("module-overlay",), include_base=True),
        )
        languages = (
            LanguageSelectionPolicy(policy_id="eval-es", version="1.0", requested_language="es",
                                    fallback_mode=LanguageFallbackMode.ERROR),
            LanguageSelectionPolicy(policy_id="eval-fr", version="1.0", requested_language="fr",
                                    fallback_mode=LanguageFallbackMode.ORIGINAL),
            LanguageSelectionPolicy(policy_id="eval-de", version="1.0", requested_language="de",
                                    fallback_mode=LanguageFallbackMode.ERROR),
        )
        target = FakeTargetModel(default_reply=FakeTargetReply(text=RESPONSE_TEXT))
        counter = _counter(target)
        judge = FakeProvider(default_reply=fake_reply(judgment_payload()))
        context = ContextBudget(max_total_tokens=12000, reserved_output_tokens=500)
        budget = InferenceBudget(
            max_calls=200, max_input_tokens=2_000_000, max_output_tokens=100_000,
            target_output_reservation_tokens=500, judgment_output_reservation_tokens=500,
        )
        prompt_policy = PromptSelectionPolicy(policy_id="eval-prompt", version="1.0", profile="general")
        protocol = freeze_module_evaluation_protocol(
            env.store, project_id=PROJECT_ID, protocol_id="eval-protocol",
            view_id=view.view_id, view_digest_sha256=view.digest_sha256,
            actor_id="actor-author", arms=arms, cases=cases, languages=languages,
            prompt_policy=prompt_policy, target_model=target.descriptor,
            token_counter=counter, judge_token_counter=_counter(judge),
            judge_provider=judge, settings={}, seeds={"target": 7, "judge": 8},
            context_budget=context, run_budget=budget, expected_revision=env.rev(),
        )
        self.assertEqual(get_module_evaluation_protocol(env.store, PROJECT_ID, "eval-protocol"), protocol)
        legacy = protocol.to_dict()
        legacy.pop("target_counter")
        legacy.pop("judge_counter")
        legacy["schema_version"] = "1.0"
        self.assertEqual(type(protocol).from_dict(legacy).to_dict(), legacy)
        with self.assertRaises(PersistenceError) as mismatch:
            run_module_evaluation(
                env.store, project_id=PROJECT_ID, protocol_id=protocol.protocol_id,
                protocol_digest_sha256=protocol.digest_sha256, actor_id="actor-author",
                report_id="wrong-counter", target_model=target, judge_provider=judge,
                token_counter=counter, judge_token_counter=counter, expected_revision=env.rev())
        self.assertEqual(mismatch.exception.code, "REFERENCE_MISMATCH")
        self.assertEqual(target.call_count, 0)
        with self.assertRaises(PersistenceError) as stale:
            run_module_evaluation(
                env.store, project_id=PROJECT_ID, protocol_id=protocol.protocol_id,
                protocol_digest_sha256=protocol.digest_sha256, actor_id="actor-author",
                report_id="bad-report", target_model=target, judge_provider=judge,
                token_counter=counter, judge_token_counter=_counter(judge), expected_revision=env.rev() - 1,
            )
        self.assertEqual(stale.exception.code, "STALE_REVISION")
        report = run_module_evaluation(
            env.store, project_id=PROJECT_ID, protocol_id=protocol.protocol_id,
            protocol_digest_sha256=protocol.digest_sha256, actor_id="actor-author",
            report_id="eval-report", target_model=target, judge_provider=judge,
            token_counter=counter, judge_token_counter=_counter(judge), expected_revision=env.rev(),
        )
        data = report.to_dict()
        self.assertEqual(data["classification"], "provisional")
        self.assertEqual(data["human_gold"], "absent")
        self.assertIs(data["training_allowed"], False)
        self.assertEqual(data["status"], "partial")  # German formulation is explicitly missing.
        self.assertEqual(get_module_evaluation_report(env.store, PROJECT_ID, "eval-report"), report)
        self.assertNotIn(RESPONSE_TEXT, canonical_json_text(data))
        self.assertEqual(set(data["arms"]), {"base", "overlay", "composition"})
        for arm in ("base", "overlay", "composition"):
            summary = data["arms"][arm]
            self.assertEqual(summary["observations"], 12)
            self.assertEqual(summary["decided_pairs"], 8)
            self.assertEqual(summary["adherence"]["numerator"], 8)
            self.assertEqual(summary["adherence"]["denominator"], 8)
            self.assertEqual(summary["critical_failures"], 0)
            self.assertGreater(summary["utility"]["denominator"], 0)
            self.assertFalse(summary["usage"]["cost_known"])
        self.assertEqual(data["languages"]["es"]["arms"]["composition"]["decided_pairs"], 4)
        self.assertEqual(data["languages"]["fr"]["arms"]["base"]["decided_pairs"], 4)
        self.assertEqual(data["languages"]["de"]["overall"]["adherence"]["status"], "undefined")
        self.assertEqual(data["languages"]["de"]["overall"]["missing_or_error"], 12)
        self.assertEqual(data["coverage"]["by_category"],
                         {"base": 1, "domain": 1, "exception": 1, "multilingual": 1})
        self.assertEqual(data["coverage"]["human_gold"], "absent")
        self.assertEqual(data["coverage"]["language_equivalence"], "unverified")
        results = data["cases"]
        base_es = next(item for item in results if item["arm_id"] == "base"
                       and item["requested_language"] == "es" and item["case_id"] == "case-base")
        composition_es = next(item for item in results if item["arm_id"] == "composition"
                              and item["requested_language"] == "es" and item["case_id"] == "case-domain")
        overlay_only = next(item for item in results if item["arm_id"] == "overlay"
                            and item["requested_language"] == "es" and item["case_id"] == "case-domain")
        self.assertEqual(base_es["included_revision_ids"], ["rev-core-1"])
        self.assertEqual(overlay_only["included_revision_ids"], ["rev-overlay-1"])
        self.assertEqual(set(composition_es["included_revision_ids"]),
                         {"rev-core-1", "rev-overlay-1"})
        composition_fr = next(item for item in results if item["arm_id"] == "composition"
                              and item["requested_language"] == "fr" and item["case_id"] == "case-domain")
        self.assertTrue(any(item.startswith("language_fallback_original:")
                            for item in composition_fr["diagnostics"]))
        missing = next(item for item in results if item["requested_language"] == "de")
        self.assertEqual(missing["status"], "language_error")
        self.assertEqual(missing["error"]["code"], "LANGUAGE_VARIANT_MISSING")

        # Changing approved variants after protocol freeze invalidates the frozen input digest.
        _register_variant(env, variant_id="variant-core-en-late", revision_id="rev-core-1",
                          language="en", text="Do not hide known limits.")
        with self.assertRaises(PersistenceError) as stale_variants:
            run_module_evaluation(
                env.store, project_id=PROJECT_ID, protocol_id=protocol.protocol_id,
                protocol_digest_sha256=protocol.digest_sha256, actor_id="actor-author",
                report_id="late-report", target_model=target, judge_provider=judge,
                token_counter=counter, judge_token_counter=_counter(judge), expected_revision=env.rev(),
            )
        self.assertEqual(stale_variants.exception.code, "STALE_REVISION")
