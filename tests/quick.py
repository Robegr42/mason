"""Run with python -m unittest tests.quick. Keep outside test_*.py discovery."""

# Prefer complete, cheap modules and just the critical paths of slower fixtures.
CASES = (
    "tests.contracts.test_contracts",
    "tests.constitution.test_core",
    "tests.constitution.test_training_format",
    "tests.constitution.test_persistence.IsolationTests",
    "tests.constitution.test_persistence.EntityWriteRulesTests.test_immutable_entities_reject_replacement_and_duplicates",
    "tests.constitution.test_providers.AuthorizationAndCacheTests",
    "tests.constitution.test_governance",
    "tests.constitution.test_releases.ReleaseTests.test_preparation_requires_authorization_and_validated_report",
    "tests.constitution.test_releases.ReleaseTests.test_ratification_is_atomic_and_requires_explicit_activation",
    "tests.constitution.test_releases.ReleaseTests.test_withdrawal_preserves_release_and_cannot_be_reactivated",
    "tests.constitution.test_active_learning_queue.ActivePreferenceTests.test_test_excluded_and_response_records_new_evidence",
    "tests.constitution.test_gcai_consent.GCAIConsentTests.test_permission_required_and_revocation_invalidates_manifest",
    "tests.constitution.test_icai.ICAIGenerationTests.test_only_train_sent_to_provider",
    "tests.constitution.test_preference_splits.PreferenceSplitTests.test_training_reader_requires_current_training_consent",
    "tests.constitution.test_eval_splits.EvalSplitTests.test_training_input_requires_authorized_source_and_never_opens_protected_cases",
    "tests.constitution.test_eval_protocol.EvalProtocolTests.test_test_requires_protocol_and_cannot_be_reused",
    "tests.constitution.test_judge_calibration.JudgeCalibrationTests.test_self_judging_downgraded_and_inter_judge_disagreement",
    "tests.constitution.test_inference_runs.RelationPromptTests",
    "tests.constitution.test_language_variants.ModuleEvaluationTests",
    "tests.test_conversation",
    "tests.test_web.CatalogTests",
    "tests.test_web.TransportTests.test_host_origin_csrf_and_confirmation",
)


def load_tests(loader, standard_tests, pattern):
    return loader.loadTestsFromNames(CASES)
