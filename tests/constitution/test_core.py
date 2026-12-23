from __future__ import annotations

import os
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path

from mason.constitution import (
    Candidate,
    CandidateStatus,
    ConflictKind,
    ConflictRecord,
    ConflictStatus,
    ConstitutionDraft,
    ConstitutionProject,
    ConstitutionSnapshot,
    ContentType,
    DecisionAction,
    DecisionTargetType,
    DeliberationStatus,
    Diagnostic,
    DiagnosticCode,
    DiagnosticSeverity,
    DraftRevisionRef,
    DraftStatus,
    Modality,
    Origin,
    OriginKind,
    PolicyReference,
    PrincipleIdentity,
    PrincipleRevision,
    Relation,
    RelationKind,
    ReviewDecision,
    ReviewStatus,
    Scope,
    Severity,
    TargetProfile,
    ValidationError,
    assert_valid_snapshot,
    content_digest,
    load_from_dict,
    load_from_json,
    to_canonical_bytes,
    to_canonical_json,
    validate_candidate_transition,
    validate_conflict_transition,
    validate_draft_transition,
    validate_revision_lineage,
    validate_snapshot,
)
from mason.contracts import canonical_sha256
from tests.constitution.fixtures import (
    PROJECT_ID,
    make_candidate,
    make_conflict,
    make_decisions,
    make_draft,
    make_identities,
    make_policy,
    make_project,
    make_relation,
    make_revisions,
    make_snapshot,
)


def _codes(exc: ValidationError) -> set[str]:
    return {diagnostic.code for diagnostic in exc.diagnostics}


class CoreRoundTripTests(unittest.TestCase):
    def _round_trip(self, entity: object) -> None:
        raw = to_canonical_json(entity)
        restored = load_from_json(type(entity), raw)
        self.assertEqual(restored, entity)
        self.assertEqual(to_canonical_json(restored), raw)
        self.assertEqual(to_canonical_bytes(restored), raw.encode("utf-8"))
        self.assertEqual(content_digest(restored), content_digest(entity))
        from_dict = load_from_dict(type(entity), entity.to_dict())  # type: ignore[attr-defined]
        self.assertEqual(from_dict, entity)

    def test_round_trip_all_core_types(self) -> None:
        project = make_project()
        revisions = make_revisions()
        decisions = make_decisions()
        draft = make_draft()
        candidate = make_candidate()
        relation = make_relation()
        conflict = make_conflict()
        identity = make_identities()[0]
        policy = make_policy()
        scope = Scope(profiles=("general",), domains=("demo",))
        origin = Origin(
            kind=OriginKind.DOCUMENT_EXPLICIT,
            evidence_span_ids=("span-honesty-1",),
            feedback_ids=("feedback-1",),
            generator_run_id="run-001",
        )
        draft_ref = DraftRevisionRef(
            principle_id="principle-honesty",
            revision_id="rev-honesty-1",
        )
        diagnostic = Diagnostic(
            code=DiagnosticCode.INVALID_ID.value,
            message="identificador inválido",
            severity=DiagnosticSeverity.WARNING,
            target_type="candidate",
            target_id="candidate-1",
            field="candidate_id",
        )
        for entity in (
            policy,
            scope,
            origin,
            project,
            identity,
            candidate,
            revisions[0],
            revisions[1],
            relation,
            conflict,
            decisions[0],
            draft_ref,
            draft,
            diagnostic,
        ):
            with self.subTest(entity=type(entity).__name__):
                self._round_trip(entity)

    def test_round_trip_preserves_schema_version_and_record_type(self) -> None:
        project = make_project()
        raw = to_canonical_json(project)
        self.assertIn('"schema_version":"1.0"', raw)
        self.assertIn('"record_type":"constitution_project"', raw)
        mapping = project.to_dict()
        reordered = dict(reversed(list(mapping.items())))
        self.assertEqual(load_from_dict(ConstitutionProject, reordered), project)
        self.assertEqual(to_canonical_bytes(project), to_canonical_bytes(load_from_dict(ConstitutionProject, reordered)))
        self.assertEqual(content_digest(project), content_digest(load_from_dict(ConstitutionProject, reordered)))


class CoreValidationTests(unittest.TestCase):
    def test_reject_invalid_enums_ids_timestamps_and_texts(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            Scope()
        self.assertIn(DiagnosticCode.INVALID_VALUE.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            Scope(profiles=("general", "general"))
        self.assertIn(DiagnosticCode.DUPLICATE_ITEM.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            PrincipleRevision(
                principle_id="principle-honesty",
                revision_id="rev-bad",
                project_id=PROJECT_ID,
                text="Texto",
                rationale="Razón",
                type="obligation",  # type: ignore[arg-type]
                modality=Modality.OBLIGATION,
                language="es",
                scope=Scope(profiles=("general",)),
                origin=Origin(kind=OriginKind.DOCUMENT_EXPLICIT),
            )
        self.assertIn(DiagnosticCode.INVALID_ENUM.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            ConstitutionProject(
                project_id="bad id",
                name="Proyecto",
                purpose="Propósito",
                target_profile=TargetProfile.GENERAL,
                scope=Scope(profiles=("general",)),
                languages=("es",),
                authority_policy=make_policy(),
                ratification_policy=make_policy(),
                config_ref=make_policy(),
            )
        self.assertIn(DiagnosticCode.INVALID_ID.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            ReviewDecision(
                event_id="decision-1",
                project_id=PROJECT_ID,
                actor_id="actor-reviewer",
                actor_role="reviewer",
                timestamp_utc="2026-12-22 11:00:00",
                target_type=DecisionTargetType.PROJECT,
                target_id=PROJECT_ID,
                action=DecisionAction.APPROVE,
                justification="Sin formato UTC.",
            )
        self.assertIn(DiagnosticCode.INVALID_TIMESTAMP.value, _codes(ctx.exception))

    def test_reject_invalid_language_and_conflict_and_draft_states(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            ConstitutionProject(
                project_id=PROJECT_ID,
                name="Proyecto",
                purpose="Propósito",
                target_profile=TargetProfile.GENERAL,
                scope=Scope(profiles=("general",)),
                languages=(),
                authority_policy=make_policy(),
                ratification_policy=make_policy(),
                config_ref=make_policy(),
            )
        self.assertIn(DiagnosticCode.INVALID_VALUE.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            ConstitutionProject(
                project_id=PROJECT_ID,
                name="Proyecto",
                purpose="Propósito",
                target_profile=TargetProfile.GENERAL,
                scope=Scope(profiles=("general",)),
                languages=("es_ES",),
                authority_policy=make_policy(),
                ratification_policy=make_policy(),
                config_ref=make_policy(),
            )
        self.assertIn(DiagnosticCode.INVALID_LANGUAGE.value, _codes(ctx.exception))

        revision_ids = ("rev-honesty-1",)
        with self.assertRaises(ValidationError) as ctx:
            ConflictRecord(
                conflict_id="conflict-bad",
                project_id=PROJECT_ID,
                revision_ids=revision_ids,
                kind=ConflictKind.AMBIGUITY,
                severity=Severity.LOW,
            )
        self.assertIn(DiagnosticCode.INVALID_VALUE.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            ConflictRecord(
                conflict_id="conflict-bad",
                project_id=PROJECT_ID,
                revision_ids=("rev-honesty-1", "rev-privacy-1"),
                kind=ConflictKind.AMBIGUITY,
                severity=Severity.LOW,
                status=ConflictStatus.RESOLVED,
            )
        self.assertIn(DiagnosticCode.INVALID_STATE.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            replace(make_conflict(), status=ConflictStatus.OPEN)
        self.assertIn(DiagnosticCode.INVALID_STATE.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            ConstitutionDraft(
                draft_id="draft-bad",
                project_id=PROJECT_ID,
                manifest=(
                    DraftRevisionRef(
                        principle_id="principle-honesty",
                        revision_id="rev-honesty-1",
                    ),
                    DraftRevisionRef(
                        principle_id="principle-honesty",
                        revision_id="rev-honesty-2",
                    ),
                ),
                policy_ref=make_policy(),
                status=DraftStatus.WORKING,
            )
        self.assertIn(DiagnosticCode.DUPLICATE_ITEM.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            ConstitutionDraft(
                draft_id="draft-bad",
                project_id=PROJECT_ID,
                manifest=(),
                policy_ref=make_policy(),
                status=DraftStatus.VALIDATED,
            )
        self.assertIn(DiagnosticCode.INVALID_STATE.value, _codes(ctx.exception))

        revision = make_revisions()[0]
        with self.assertRaises(ValidationError) as ctx:
            replace(revision, parent_revision_id=revision.revision_id)
        self.assertIn(DiagnosticCode.INVALID_STATE.value, _codes(ctx.exception))

        relation = make_relation()
        with self.assertRaises(ValidationError) as ctx:
            replace(relation, to_revision_id=relation.from_revision_id)
        self.assertIn(DiagnosticCode.INVALID_STATE.value, _codes(ctx.exception))

    def test_reject_invalid_transitions(self) -> None:
        self.assertEqual(
            validate_candidate_transition(
                CandidateStatus.PROPOSED,
                CandidateStatus.UNDER_REVIEW,
            ),
            (),
        )
        diagnostics = validate_candidate_transition(
            CandidateStatus.APPROVED,
            CandidateStatus.PROPOSED,
        )
        self.assertEqual(
            [item.code for item in diagnostics],
            [DiagnosticCode.INVALID_TRANSITION.value],
        )
        self.assertEqual(
            validate_conflict_transition(
                ConflictStatus.SUSPECTED,
                ConflictStatus.CONFIRMED,
            ),
            (),
        )
        self.assertEqual(
            [item.code for item in validate_conflict_transition(
                ConflictStatus.RESOLVED,
                ConflictStatus.OPEN,
            )],
            [DiagnosticCode.INVALID_TRANSITION.value],
        )
        self.assertEqual(
            validate_draft_transition(
                DraftStatus.WORKING,
                DraftStatus.REVIEWABLE,
            ),
            (),
        )
        self.assertEqual(
            [item.code for item in validate_draft_transition(
                DraftStatus.BLOCKED,
                DraftStatus.READY_FOR_RATIFICATION,
            )],
            [DiagnosticCode.INVALID_TRANSITION.value],
        )

    def test_reject_unknown_schema_version_unknown_fields_and_malformed_json(self) -> None:
        project = make_project()
        mapping = project.to_dict()
        with self.assertRaises(ValidationError) as ctx:
            ConstitutionProject.from_dict({**mapping, "schema_version": "2.0"})
        self.assertIn(DiagnosticCode.UNSUPPORTED_SCHEMA_VERSION.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            ConstitutionProject.from_dict({**mapping, "unknown_field": 1})
        self.assertIn(DiagnosticCode.UNKNOWN_FIELD.value, _codes(ctx.exception))

        partial = dict(mapping)
        partial.pop("purpose")
        with self.assertRaises(ValidationError) as ctx:
            ConstitutionProject.from_dict(partial)
        self.assertIn(DiagnosticCode.MISSING_FIELD.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            ConstitutionProject.from_dict({**mapping, "record_type": "candidate"})
        self.assertIn(DiagnosticCode.RECORD_TYPE_MISMATCH.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            load_from_json(ConstitutionProject, "{not json}")
        self.assertIn(DiagnosticCode.INVALID_JSON.value, _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            load_from_json(ConstitutionProject, '{"a": 1, "a": 2}')
        self.assertIn("DUPLICATE_JSON_KEY", _codes(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            load_from_json(ConstitutionProject, '{"a": NaN}')
        self.assertIn("INVALID_JSON_CONSTANT", _codes(ctx.exception))

        revision = make_revisions()[0]
        with self.assertRaises(ValidationError) as ctx:
            type(revision).from_dict({**revision.to_dict(), "modality": "mandatory"})
        self.assertIn(DiagnosticCode.INVALID_ENUM.value, _codes(ctx.exception))


class SnapshotValidationTests(unittest.TestCase):
    def test_valid_fixture_snapshot_passes(self) -> None:
        snapshot = make_snapshot()
        self.assertEqual(validate_snapshot(snapshot), ())
        assert_valid_snapshot(snapshot)

    def test_assert_valid_snapshot_raises_with_diagnostics(self) -> None:
        snapshot = replace(make_snapshot(), project=make_project_with_id("other-project"))
        with self.assertRaises(ValidationError) as ctx:
            assert_valid_snapshot(snapshot)
        self.assertIn(DiagnosticCode.PROJECT_MISMATCH.value, _codes(ctx.exception))

    def test_duplicate_identity_and_missing_identity(self) -> None:
        identity = make_identities()[0]
        snapshot = replace(make_snapshot(), principles=(identity, identity))
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.DUPLICATE_ITEM.value, codes)

        snapshot = replace(make_snapshot(), principles=(identity,))
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.MISSING_REFERENCE.value, codes)

    def test_revision_parent_missing_wrong_principle_and_cycle(self) -> None:
        project = make_project()
        identities = make_identities()
        revision1, revision2 = make_revisions()

        missing_parent = replace(
            revision1,
            parent_revision_id="rev-missing",
            review_decision_ids=(),
        )
        snapshot = ConstitutionSnapshot(
            project=project,
            principles=identities,
            revisions=(missing_parent,),
        )
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.MISSING_REFERENCE.value, codes)

        wrong_principle = replace(
            revision2,
            parent_revision_id=revision1.revision_id,
            review_decision_ids=(),
        )
        snapshot = ConstitutionSnapshot(
            project=project,
            principles=identities,
            revisions=(replace(revision1, review_decision_ids=()), wrong_principle),
        )
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.REVISION_MISMATCH.value, codes)

        cycle_a = replace(
            revision1,
            revision_id="rev-cycle-a",
            parent_revision_id="rev-cycle-b",
            review_decision_ids=(),
        )
        cycle_b = replace(
            revision1,
            revision_id="rev-cycle-b",
            parent_revision_id="rev-cycle-a",
            review_decision_ids=(),
        )
        snapshot = ConstitutionSnapshot(
            project=project,
            principles=identities,
            revisions=(cycle_a, cycle_b),
        )
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.INVALID_STATE.value, codes)

    def test_relation_and_conflict_references(self) -> None:
        base = make_snapshot()
        relation = make_relation()
        missing_endpoint = replace(
            relation,
            kind=RelationKind.SUPPORTS,
            to_revision_id="rev-missing",
            conflict_record_id=None,
        )
        snapshot = replace(base, relations=(missing_endpoint,))
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.MISSING_REFERENCE.value, codes)

        no_conflict_ref = replace(relation, conflict_record_id=None)
        snapshot = replace(base, relations=(no_conflict_ref,))
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.INVALID_STATE.value, codes)

        conflict = make_conflict()
        wrong_conflict = replace(
            conflict,
            revision_ids=(conflict.revision_ids[0], "rev-missing"),
        )
        snapshot = replace(base, conflicts=(wrong_conflict,))
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.MISSING_REFERENCE.value, codes)

        wrong_resolution_target = replace(
            conflict,
            resolution_decision_ids=("decision-approve-honesty-1",),
        )
        snapshot = replace(base, conflicts=(wrong_resolution_target,))
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.REVISION_MISMATCH.value, codes)

    def test_decision_targets_expected_revision_and_parent_event(self) -> None:
        base = make_snapshot()
        decision = make_decisions()[1]
        missing_target = replace(
            decision,
            target_id="rev-missing",
            expected_revision_id=None,
        )
        snapshot = replace(
            base,
            decisions=tuple(
                missing_target if item.event_id == decision.event_id else item
                for item in base.decisions
            ),
        )
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.MISSING_REFERENCE.value, codes)

        wrong_expected = replace(
            decision,
            expected_revision_id="rev-other",
        )
        snapshot = replace(
            base,
            decisions=tuple(
                wrong_expected if item.event_id == decision.event_id else item
                for item in base.decisions
            ),
        )
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.REVISION_MISMATCH.value, codes)

        missing_parent = replace(decision, parent_event_id="decision-missing")
        snapshot = replace(
            base,
            decisions=tuple(
                missing_parent if item.event_id == decision.event_id else item
                for item in base.decisions
            ),
        )
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.MISSING_REFERENCE.value, codes)

    def test_draft_manifest_and_decisions(self) -> None:
        base = make_snapshot()
        draft = make_draft()
        wrong_principle = replace(
            draft,
            manifest=(
                DraftRevisionRef(
                    principle_id="principle-privacy",
                    revision_id="rev-honesty-1",
                ),
            ),
        )
        snapshot = replace(base, drafts=(wrong_principle,))
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.REVISION_MISMATCH.value, codes)

        missing_decision = replace(draft, decision_ids=("decision-missing",))
        snapshot = replace(base, drafts=(missing_decision,))
        codes = {item.code for item in validate_snapshot(snapshot)}
        self.assertIn(DiagnosticCode.MISSING_REFERENCE.value, codes)

    def test_evidence_reference_is_structural_only(self) -> None:
        base = make_snapshot()
        revision = replace(
            base.revisions[0],
            origin=Origin(
                kind=OriginKind.DOCUMENT_EXPLICIT,
                evidence_span_ids=("span-not-resolved-in-cai01",),
            ),
            review_decision_ids=(),
        )
        snapshot = replace(
            base,
            revisions=(revision, base.revisions[1]),
        )
        self.assertEqual(validate_snapshot(snapshot), ())
        # No document store or span text was checked; the reference is only
        # structurally well formed and CAI-03 remains responsible for validation.
        self.assertNotIn("span-not-resolved-in-cai01", snapshot.project.project_id)


class IdentityAndSemanticsTests(unittest.TestCase):
    def test_identity_is_stable_across_revisions_and_edits_do_not_mutate_previous(self) -> None:
        project = make_project()
        identities = make_identities()
        revision1 = replace(make_revisions()[0], review_decision_ids=())
        revision2 = replace(
            revision1,
            revision_id="rev-honesty-2",
            parent_revision_id=revision1.revision_id,
            text="Texto corregido que aclara la incertidumbre.",
            label="P-999",
            title="Etiqueta legible distinta",
        )
        self.assertEqual(revision1.revision_id, "rev-honesty-1")
        self.assertEqual(revision1.text, make_revisions()[0].text)
        self.assertEqual(revision2.principle_id, revision1.principle_id)
        self.assertEqual(revision2.parent_revision_id, revision1.revision_id)
        self.assertNotEqual(content_digest(revision1), content_digest(revision2))
        self.assertEqual(validate_revision_lineage(revision1, revision2), ())

        renamed_identity = PrincipleIdentity(
            principle_id=identities[0].principle_id,
            project_id=PROJECT_ID,
            display_label="P-999",
            display_title="Otro título visible",
        )
        snapshot = ConstitutionSnapshot(
            project=project,
            principles=(renamed_identity, identities[1]),
            revisions=(revision1, revision2),
        )
        self.assertEqual(validate_snapshot(snapshot), ())

    def test_candidate_and_draft_are_not_serialized_as_releases(self) -> None:
        candidate = make_candidate()
        self.assertEqual(candidate.status, CandidateStatus.PROPOSED)
        candidate_json = to_canonical_json(candidate)
        candidate_mapping = candidate.to_dict()
        self.assertEqual(candidate_mapping["record_type"], "candidate")
        self.assertNotIn("release_id", candidate_mapping)
        self.assertNotIn("ratified", candidate_mapping)
        self.assertNotIn("constitution_release", candidate_json)

        approved_candidate = replace(candidate, status=CandidateStatus.APPROVED)
        self.assertEqual(approved_candidate.to_dict()["record_type"], "candidate")
        self.assertNotIn("release_id", approved_candidate.to_dict())

        draft = make_draft()
        draft_mapping = draft.to_dict()
        self.assertEqual(draft_mapping["record_type"], "constitution_draft")
        self.assertNotIn("release_id", draft_mapping)
        self.assertNotIn("ratified", draft_mapping)
        self.assertNotIn(
            "ratified",
            {status.value for status in DraftStatus},
        )
        ready_draft = replace(draft, status=DraftStatus.READY_FOR_RATIFICATION)
        self.assertEqual(ready_draft.to_dict()["record_type"], "constitution_draft")
        self.assertNotIn("release_id", ready_draft.to_dict())


class DigestAndSerializationTests(unittest.TestCase):
    def test_digest_changes_for_semantic_change_and_list_order(self) -> None:
        revision = make_revisions()[0]
        base_digest = content_digest(revision)
        changed_text = replace(revision, text="Otro texto normativo.")
        self.assertNotEqual(base_digest, content_digest(changed_text))
        changed_order = replace(
            revision,
            conditions=("Segunda condición.", "Primera condición."),
        )
        self.assertNotEqual(base_digest, content_digest(changed_order))

        draft = make_draft()
        reversed_manifest = tuple(reversed(draft.manifest))
        self.assertNotEqual(
            content_digest(draft),
            content_digest(replace(draft, manifest=reversed_manifest)),
        )

    def test_unicode_text_not_normalized_during_hash_or_round_trip(self) -> None:
        revision = make_revisions()[0]
        composed = replace(revision, text="caf\u00e9")
        decomposed = replace(revision, text="cafe\u0301")
        self.assertNotEqual(composed.text, decomposed.text)
        self.assertNotEqual(content_digest(composed), content_digest(decomposed))
        raw = to_canonical_json(composed)
        self.assertIn("caf\u00e9", raw)
        restored = load_from_json(PrincipleRevision, raw)
        self.assertEqual(restored.text, composed.text)
        self.assertEqual(content_digest(restored), content_digest(composed))

    def test_schema_version_is_part_of_canonical_content(self) -> None:
        origin = Origin(kind=OriginKind.DOCUMENT_EXPLICIT)
        mapping = origin.to_dict()
        self.assertEqual(mapping["schema_version"], "1.0")
        raw = to_canonical_json(origin)
        self.assertIn('"schema_version":"1.0"', raw)
        self.assertEqual(content_digest(origin), canonical_sha256(mapping))
        without_schema = {key: value for key, value in mapping.items() if key != "schema_version"}
        self.assertNotEqual(
            content_digest(origin),
            canonical_sha256(without_schema),
        )


class ImportLightnessTests(unittest.TestCase):
    def test_import_is_lightweight_and_isolated(self) -> None:
        root = Path(__file__).resolve().parents[2]
        script = """
import socket
import sys

class BlockedSocket(socket.socket):
    def __init__(self, *args, **kwargs):
        raise RuntimeError("network access blocked during import test")

socket.socket = BlockedSocket
import mason.contracts
assert "mason.constitution" not in sys.modules
assert "mason.data" not in sys.modules
import mason.constitution
forbidden = {
    "mason.cli", "mason.chat", "mason.merge", "mason.convert",
    "torch", "transformers", "peft", "llama_cpp", "unsloth",
}
loaded = sorted(name for name in forbidden if name in sys.modules)
assert not loaded, loaded
print("ok")
"""
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(root)
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout.strip(), "ok")


def make_project_with_id(project_id: str) -> ConstitutionProject:
    project = make_project()
    return replace(project, project_id=project_id)


if __name__ == "__main__":
    unittest.main()
