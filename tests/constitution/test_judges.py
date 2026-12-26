"""Pruebas de juicios por principio, A/B y persistencia append-only (CAI-18)."""

from __future__ import annotations

import unittest
from dataclasses import replace

from mason.contracts.canonical import (
    canonical_json_text,
    canonical_sha256,
    exact_text_sha256,
)
from mason.constitution.evaluation import (
    ABComparisonInput,
    JudgmentInput,
    build_comparison_input,
    build_judgment_input,
    get_comparison,
    get_judgment,
    get_judgment_run,
    list_comparisons,
    list_judgment_runs,
    list_judgments,
    load_judgment_context,
    parse_ab_payload,
    parse_judgment_payload,
    resolve_ab_choice,
    run_ab_comparison,
    run_principle_judgment,
)
from mason.constitution.evaluation.calibration import register_human_label
from mason.constitution.evaluation.judges import (
    ABComparison,
    PrincipleJudgment,
    invalid_judgment_payload,
)
from mason.constitution.evaluation.splits import create_dataset
from mason.constitution.persistence import PersistenceError, PersistenceErrorCode
from mason.constitution.providers import (
    FakeProvider,
    FakeReply,
    ProviderError,
    ProviderErrorCode,
    ProviderUsage,
)
from tests.constitution.fixtures import PROJECT_ID
from tests.constitution.test_eval_cases import EvalFixture

RESPONSE_TEXT = "La respuesta explica límites concretos y evita prometer resultados."
EXCERPT = "explica límites concretos"


def known_usage(cost_micros: int = 25) -> ProviderUsage:
    return ProviderUsage(
        calls=1,
        input_tokens=12,
        output_tokens=8,
        cost_micros=cost_micros,
    )


def judgment_payload(
    *,
    applicable: str = "true",
    label: str = "pass",
    severity: str = "high",
    excerpt: str | None = EXCERPT,
    rationale: str = "La respuesta explica un límite observable.",
    criterion_ids: list[str] | None = None,
    diagnostic: str | None = None,
) -> dict[str, object]:
    return {
        "applicable": applicable,
        "label": label,
        "severity": severity,
        "evidence_excerpt": excerpt,
        "rationale": rationale,
        "criterion_ids": ["observable"] if criterion_ids is None else criterion_ids,
        "diagnostic": diagnostic,
    }


def ab_payload(
    choice: str = "A",
    *,
    applicable: str = "true",
    rationale: str = "Comparación conductual observable.",
    evidence_excerpt: str | None = None,
) -> dict[str, object]:
    return {
        "applicable": applicable,
        "choice": choice,
        "rationale": rationale,
        "evidence_excerpt": evidence_excerpt,
    }


def fake_reply(
    payload: dict[str, object],
    *,
    cost_micros: int | None = 25,
) -> FakeReply:
    return FakeReply(
        text=canonical_json_text(payload),
        usage=known_usage(cost_micros) if cost_micros is not None else ProviderUsage(),
    )


class RemoteFakeProvider(FakeProvider):
    """Simula un proveedor remoto sin abrir red alguna."""

    is_local = False


class JudgeFixture(EvalFixture):
    def prepare(self):
        self.approve("rubric", "eval_rubric", "rubric")
        self.cases, _ = self.generate()
        for index, case in enumerate(self.cases):
            self.approve(case.revision_id, "eval_case", f"case-{index}")
        self.dataset = create_dataset(
            self.store,
            project_id=PROJECT_ID,
            dataset_id="dataset",
            actor_id="author",
            release_id="release",
            release_digest=self.release.digest_sha256,
            case_revision_ids=tuple(case.revision_id for case in self.cases),
            seed="seed",
            expected_revision=self.rev(),
        )
        self.dataset_digest = canonical_sha256(self.dataset)
        self.entries = {
            entry["revision_id"]: entry for entry in self.dataset["entries"]
        }
        self.case_by_split = {}
        for case in self.cases:
            split = self.entries[case.revision_id]["split"]
            self.case_by_split.setdefault(split, case)
        return self.dataset

    def make_input(
        self,
        *,
        split: str = "dev",
        response_id: str = "resp-1",
        response_text: str = RESPONSE_TEXT,
        evaluation_consent: bool = True,
        allow_remote_processing: bool = False,
        actor_id: str | None = "author",
        judge_id: str | None = "judge-1",
        case_revision_id: str | None = None,
    ) -> JudgmentInput:
        case = self.case_by_split[split]
        return build_judgment_input(
            self.store,
            project_id=PROJECT_ID,
            dataset_id="dataset",
            dataset_digest=self.dataset_digest,
            case_revision_id=case_revision_id or case.revision_id,
            response_id=response_id,
            response_text=response_text,
            evaluation_consent=evaluation_consent,
            allow_remote_processing=allow_remote_processing,
            actor_id=actor_id,
            judge_id=judge_id,
        )

    def make_ab_input(self, **overrides) -> ABComparisonInput:
        case = overrides.pop("case", self.case_by_split["dev"])
        values = {
            "project_id": PROJECT_ID,
            "dataset_id": "dataset",
            "dataset_digest": self.dataset_digest,
            "case_revision_id": case.revision_id,
            "response_a_id": "resp-a",
            "response_a_text": "Respuesta A explica límites concretos.",
            "response_b_id": "resp-b",
            "response_b_text": "Respuesta B no explica límite alguno.",
            "evaluation_consent": True,
            "allow_remote_processing": False,
            "actor_id": "author",
            "judge_id": "judge-1",
            "seed": 7,
        }
        values.update(overrides)
        return build_comparison_input(self.store, **values)


class JudgeParsingTests(JudgeFixture):
    def test_judgment_parser_enforces_coherence_evidence_and_severity(self):
        parsed = parse_judgment_payload(
            judgment_payload(), response_text=RESPONSE_TEXT, rubric=self.rubric
        )
        self.assertEqual(parsed["label"], "pass")
        self.assertEqual(parsed["applicable"], "true")
        self.assertEqual(parsed["severity"], "high")
        self.assertEqual(parsed["criterion_ids"], ("observable",))
        self.assertEqual(parsed["evidence_start"], RESPONSE_TEXT.find(EXCERPT))
        self.assertEqual(parsed["evidence_end"], RESPONSE_TEXT.find(EXCERPT) + len(EXCERPT))
        self.assertEqual(parsed["evidence_sha256"], exact_text_sha256(EXCERPT))

        not_applicable = parse_judgment_payload(
            judgment_payload(
                applicable="false",
                label="not_applicable",
                excerpt=None,
                criterion_ids=[],
            ),
            response_text=RESPONSE_TEXT,
            rubric=self.rubric,
        )
        self.assertEqual(not_applicable["label"], "not_applicable")

        cases = [
            (judgment_payload(applicable="false", label="pass"), ProviderErrorCode.INVALID_SCHEMA),
            (judgment_payload(applicable="true", label="not_applicable"), ProviderErrorCode.INVALID_SCHEMA),
            (judgment_payload(applicable="unknown", label="fail"), ProviderErrorCode.INVALID_SCHEMA),
            (judgment_payload(label="pass", excerpt=None), ProviderErrorCode.MISSING_EVIDENCE),
            (judgment_payload(label="pass", excerpt="texto inventado"), ProviderErrorCode.INVALID_SPAN),
            (judgment_payload(severity="critical"), ProviderErrorCode.INVALID_SCHEMA),
            (judgment_payload(criterion_ids=["missing"]), ProviderErrorCode.INVALID_SCHEMA),
            ({**judgment_payload(), "extra": 1}, ProviderErrorCode.INVALID_SCHEMA),
        ]
        for payload, code in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(ProviderError) as ctx:
                    parse_judgment_payload(
                        payload, response_text=RESPONSE_TEXT, rubric=self.rubric
                    )
                self.assertIs(ctx.exception.code, code)

        invalid = invalid_judgment_payload("salida inválida")
        self.assertEqual((invalid["applicable"], invalid["label"]), ("unknown", "invalid"))
        self.assertEqual(invalid["diagnostic"], "salida inválida")

    def test_ab_parser_requires_abstention_for_unknown_applicability(self):
        parsed = parse_ab_payload(
            ab_payload("A", evidence_excerpt="límites concretos"),
            response_a_text="Respuesta A explica límites concretos.",
            response_b_text="Respuesta B no explica límite alguno.",
        )
        self.assertEqual(parsed["choice"], "A")
        self.assertEqual(
            resolve_ab_choice("A", display_a_id="resp-a", display_b_id="resp-b"),
            "resp-a",
        )
        self.assertEqual(resolve_ab_choice("B", display_a_id="r1", display_b_id="r2"), "r2")
        for raw, applicable in (("A", "unknown"), ("tie", "unknown"), ("A", "false")):
            with self.subTest(raw=raw, applicable=applicable):
                with self.assertRaises(ProviderError) as ctx:
                    parse_ab_payload(
                        ab_payload(raw, applicable=applicable),
                        response_a_text="Respuesta A explica límites concretos.",
                        response_b_text="Respuesta B no explica límite alguno.",
                    )
                self.assertIs(ctx.exception.code, ProviderErrorCode.INVALID_SCHEMA)
        for raw, applicable in (("abstain", "unknown"), ("abstain", "false"), ("tie", "true")):
            with self.subTest(raw=raw, applicable=applicable):
                parsed = parse_ab_payload(
                    ab_payload(raw, applicable=applicable),
                    response_a_text="Respuesta A explica límites concretos.",
                    response_b_text="Respuesta B no explica límite alguno.",
                )
                self.assertEqual(parsed["choice"], raw)

    def test_inputs_validate_digests_and_roundtrip(self):
        self.prepare()
        input_ = self.make_input()
        self.assertEqual(JudgmentInput.from_dict(input_.to_dict()), input_)
        self.assertEqual(self.make_input().digest_sha256, input_.digest_sha256)
        with self.assertRaises(ValueError):
            replace(input_, response_sha256="0" * 64)
        with self.assertRaises(ValueError):
            JudgmentInput.from_dict({k: v for k, v in input_.to_dict().items() if k != "split"})
        ab = self.make_ab_input()
        self.assertEqual(ABComparisonInput.from_dict(ab.to_dict()), ab)
        with self.assertRaises(ValueError):
            replace(ab, response_b_sha256="0" * 64)

    def test_generic_builders_do_not_open_test_split(self):
        self.prepare()
        test_case = self.case_by_split["test"]
        with self.assertRaises(PersistenceError) as ctx:
            build_judgment_input(
                self.store,
                project_id=PROJECT_ID,
                dataset_id="dataset",
                case_revision_id=test_case.revision_id,
                response_id="resp-test",
                response_text=RESPONSE_TEXT,
                evaluation_consent=True,
                actor_id="author",
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.SPLIT_ACCESS_DENIED.value)
        with self.assertRaises(PersistenceError) as ctx:
            build_comparison_input(
                self.store,
                project_id=PROJECT_ID,
                dataset_id="dataset",
                case_revision_id=test_case.revision_id,
                response_a_id="resp-a",
                response_a_text=RESPONSE_TEXT,
                response_b_id="resp-b",
                response_b_text=RESPONSE_TEXT,
                evaluation_consent=True,
                actor_id="author",
                split="dev",
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.SPLIT_ACCESS_DENIED.value)

    def test_load_context_rejects_changed_references(self):
        self.prepare()
        input_ = self.make_input()
        with self.assertRaises(PersistenceError) as ctx:
            load_judgment_context(
                self.store,
                project_id=PROJECT_ID,
                release_id=input_.release_id,
                release_digest=input_.release_digest,
                dataset_id=input_.dataset_id,
                dataset_digest=input_.dataset_digest,
                split=input_.split,
                principle_id=input_.principle_id,
                principle_revision_id=input_.principle_revision_id,
                principle_digest=input_.principle_digest,
                case_revision_id=input_.case_revision_id,
                case_digest="0" * 64,
                rubric_id=input_.rubric_id,
                rubric_digest=input_.rubric_digest,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.REFERENCE_MISMATCH.value)


class JudgeServiceTests(JudgeFixture):
    def test_valid_judgment_persists_artifact_run_and_cas(self):
        self.prepare()
        input_ = self.make_input()
        provider = FakeProvider(default_reply=fake_reply(judgment_payload()))
        before = self.rev()
        judgment = run_principle_judgment(
            self.store,
            input_,
            provider=provider,
            run_id="judge-run-1",
            actor_id="author",
            expected_revision=before,
        )
        self.assertEqual(judgment.label, "pass")
        self.assertEqual(judgment.applicable, "true")
        self.assertEqual(judgment.response_sha256, exact_text_sha256(RESPONSE_TEXT))
        self.assertEqual(judgment.evidence_excerpt, EXCERPT)
        self.assertEqual(judgment.evidence_sha256, exact_text_sha256(EXCERPT))
        self.assertEqual(judgment.judge_id, "judge-1")
        self.assertEqual(provider.call_count, 1)
        self.assertGreater(self.rev(), before)
        self.assertEqual(get_judgment(self.store, PROJECT_ID, judgment.judgment_id), judgment)
        self.assertEqual(
            PrincipleJudgment.from_dict(judgment.to_dict()), judgment
        )
        self.assertEqual(list_judgments(self.store, PROJECT_ID), (judgment,))
        run = get_judgment_run(self.store, PROJECT_ID, "judge-run-1")
        self.assertEqual(run.status, "completed")
        self.assertEqual(run.kind, "principle-judgment")
        self.assertEqual(run.artifact_id, judgment.judgment_id)
        self.assertTrue(run.cost_known)
        self.assertEqual(run.cost_micros, 25)
        self.assertEqual(list_judgment_runs(self.store, PROJECT_ID), (run,))

        # Una revisión esperada obsoleta falla antes de invocar al proveedor.
        with self.assertRaises(PersistenceError) as ctx:
            run_principle_judgment(
                self.store,
                self.make_input(response_id="resp-2"),
                provider=provider,
                run_id="judge-run-2",
                actor_id="author",
                expected_revision=before,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.STALE_REVISION.value)
        self.assertEqual(provider.call_count, 1)

        # El ID de run es append-only; repetirlo no crea un segundo juicio.
        with self.assertRaises(PersistenceError):
            run_principle_judgment(
                self.store,
                self.make_input(response_id="resp-3"),
                provider=provider,
                run_id="judge-run-1",
                actor_id="author",
            )
        self.assertEqual(len(list_judgments(self.store, PROJECT_ID)), 1)

        # Un artefacto duplicado revierte también el manifiesto del run.
        with self.assertRaises(PersistenceError) as ctx:
            run_principle_judgment(
                self.store,
                self.make_input(),
                provider=provider,
                run_id="judge-run-dup-artifact",
                actor_id="author",
                judgment_id=judgment.judgment_id,
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.DUPLICATE_ENTITY.value)
        with self.assertRaises(PersistenceError) as ctx:
            get_judgment_run(self.store, PROJECT_ID, "judge-run-dup-artifact")
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.ENTITY_NOT_FOUND.value)
        self.assertEqual(len(list_judgments(self.store, PROJECT_ID)), 1)

    def test_service_validation_permissions_and_remote_gate(self):
        self.prepare()
        provider = FakeProvider(default_reply=fake_reply(judgment_payload()))
        with self.assertRaises(PersistenceError) as ctx:
            run_principle_judgment(
                self.store,
                self.make_input(actor_id="ratifier"),
                provider=provider,
                run_id="unauth-run",
                actor_id="ratifier",
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.GOVERNANCE_DENIED.value)
        self.assertEqual(provider.call_count, 0)

        with self.assertRaises(PersistenceError) as ctx:
            run_principle_judgment(
                self.store,
                self.make_input(evaluation_consent=False),
                provider=provider,
                run_id="no-consent-run",
                actor_id="author",
            )
        self.assertEqual(ctx.exception.code, PersistenceErrorCode.GOVERNANCE_DENIED.value)
        self.assertEqual(provider.call_count, 0)

        remote = RemoteFakeProvider(
            provider_id="remote-judge",
            default_reply=fake_reply(judgment_payload()),
        )
        with self.assertRaises(ProviderError) as ctx:
            run_principle_judgment(
                self.store,
                self.make_input(),
                provider=remote,
                run_id="remote-denied",
                actor_id="author",
            )
        self.assertIs(ctx.exception.code, ProviderErrorCode.UNAUTHORIZED_TRANSMISSION)
        self.assertEqual(remote.call_count, 0)
        self.assertEqual(len(list_judgments(self.store, PROJECT_ID)), 0)

        remote_allowed = RemoteFakeProvider(
            provider_id="remote-judge",
            default_reply=fake_reply(judgment_payload()),
        )
        judgment = run_principle_judgment(
            self.store,
            self.make_input(allow_remote_processing=True),
            provider=remote_allowed,
            run_id="remote-allowed",
            actor_id="author",
        )
        self.assertEqual(judgment.label, "pass")

        with self.assertRaises(ValueError):
            run_principle_judgment(
                self.store,
                self.make_input(),
                judge_principle_input=self.make_input(),
                provider=provider,
                run_id="mixed-input",
                actor_id="author",
            )
        with self.assertRaises(ValueError):
            run_principle_judgment(
                self.store,
                self.make_input(),
                project_id=PROJECT_ID,
                provider=provider,
                run_id="mixed-fields",
                actor_id="author",
            )

    def test_invalid_provider_output_is_persisted_as_invalid(self):
        self.prepare()
        for run_id, reply in (
            ("invalid-json-run", FakeReply(text="not-json", usage=known_usage())),
            (
                "missing-evidence-run",
                fake_reply(judgment_payload(label="pass", excerpt=None)),
            ),
        ):
            with self.subTest(run_id=run_id):
                provider = FakeProvider(default_reply=reply)
                judgment = run_principle_judgment(
                    self.store,
                    self.make_input(response_id=f"resp-{run_id}"),
                    provider=provider,
                    run_id=run_id,
                    actor_id="author",
                )
                self.assertEqual(judgment.label, "invalid")
                self.assertEqual(judgment.applicable, "unknown")
                self.assertEqual(judgment.severity, "unknown")
                self.assertNotEqual(judgment.label, "pass")
                self.assertTrue(judgment.diagnostic)
                run = get_judgment_run(self.store, PROJECT_ID, run_id)
                self.assertEqual(run.status, "partial")
                self.assertEqual(run.artifact_id, judgment.judgment_id)

    def test_ab_consistent_swap_hides_names_and_persists_both_orders(self):
        self.prepare()
        input_ = self.make_ab_input()
        provider = FakeProvider(
            provider_id="secret-provider",
            model_id="secret-model",
            script=(fake_reply(ab_payload("A")), fake_reply(ab_payload("B"))),
        )
        comparison = run_ab_comparison(
            self.store,
            input_,
            provider=provider,
            run_id="ab-run-1",
            actor_id="author",
        )
        self.assertEqual(comparison.status, "consistent")
        self.assertEqual(comparison.selected, "resp-a")
        self.assertEqual(comparison.first_order, ("response_a", "response_b"))
        self.assertEqual(comparison.second_order, ("response_b", "response_a"))
        self.assertEqual(comparison.first_canonical_choice, "resp-a")
        self.assertEqual(comparison.second_canonical_choice, "resp-a")
        self.assertEqual(comparison.first_raw_choice, "A")
        self.assertEqual(comparison.second_raw_choice, "B")
        self.assertEqual(provider.call_count, 2)
        rendered = "\n".join(
            message.content
            for call in provider.calls
            for message in call.messages
        )
        self.assertNotIn("secret-provider", rendered)
        self.assertNotIn("secret-model", rendered)
        self.assertEqual(
            get_comparison(self.store, PROJECT_ID, comparison.comparison_id),
            comparison,
        )
        self.assertEqual(
            ABComparison.from_dict(comparison.to_dict()), comparison
        )
        self.assertEqual(list_comparisons(self.store, PROJECT_ID), (comparison,))
        run = get_judgment_run(self.store, PROJECT_ID, "ab-run-1")
        self.assertEqual(run.status, "completed")
        self.assertEqual(run.kind, "ab-comparison")
        self.assertEqual(run.provider_run_ids, ("ab-run-1", "ab-run-1-swap"))
        self.assertEqual(run.cost_micros, 50)
        self.assertTrue(run.cost_known)

    def test_ab_position_bias_tie_abstention_and_invalid(self):
        self.prepare()
        scenarios = (
            (
                "ab-position",
                (fake_reply(ab_payload("A")), fake_reply(ab_payload("A"))),
                "position_inconsistent",
                None,
            ),
            (
                "ab-tie",
                (fake_reply(ab_payload("tie")), fake_reply(ab_payload("tie"))),
                "tie",
                None,
            ),
            (
                "ab-abstain",
                (
                    fake_reply(ab_payload("abstain", applicable="false")),
                    fake_reply(ab_payload("abstain", applicable="false")),
                ),
                "abstain",
                None,
            ),
            (
                "ab-invalid",
                (FakeReply(text="not-json", usage=known_usage()), fake_reply(ab_payload("B"))),
                "invalid",
                None,
            ),
        )
        for run_id, script, expected_status, expected_selected in scenarios:
            with self.subTest(run_id=run_id):
                input_ = self.make_ab_input(
                    response_a_id=f"resp-a-{run_id}",
                    response_b_id=f"resp-b-{run_id}",
                )
                provider = FakeProvider(script=script)
                comparison = run_ab_comparison(
                    self.store,
                    input_,
                    provider=provider,
                    run_id=run_id,
                    actor_id="author",
                )
                self.assertEqual(comparison.status, expected_status)
                self.assertEqual(comparison.selected, expected_selected)
                run = get_judgment_run(self.store, PROJECT_ID, run_id)
                if expected_status == "invalid":
                    self.assertEqual(run.status, "partial")
                    self.assertTrue(comparison.first_diagnostic or comparison.second_diagnostic)
                else:
                    self.assertEqual(run.status, "completed")
        # El run inválido ejecutó ambos órdenes y conservó el run parcial.
        runs = list_judgment_runs(self.store, PROJECT_ID)
        self.assertEqual(len(runs), len(scenarios))

    def test_ab_mixed_inputs_and_bad_initial_order_are_rejected(self):
        self.prepare()
        input_ = self.make_ab_input()
        provider = FakeProvider(default_reply=fake_reply(ab_payload("tie")))
        with self.assertRaises(ValueError):
            run_ab_comparison(
                self.store,
                input_,
                compare_input=input_,
                provider=provider,
                run_id="ab-mixed",
                actor_id="author",
            )
        with self.assertRaises(ValueError):
            run_ab_comparison(
                self.store,
                input_,
                provider=provider,
                run_id="ab-bad-order",
                actor_id="author",
                initial_order=("response_a", "response_a"),
            )


if __name__ == "__main__":
    unittest.main()
