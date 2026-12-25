"""Offline deterministic constitutional synthesis and intrinsic revalidation.

No model, network or provider is used.  The service composes literal approved
revision content, persists immutable artifacts and a typed report, and records
each operation through the existing RunStore.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mason.contracts import DocumentRevision, EvidenceSpan, SourceRecord
from mason.contracts.canonical import canonical_sha256

from ..core.diagnostics import Diagnostic
from ..core.fields import require_hash, require_id
from ..core.models import (
    ConstitutionDraft,
    DraftStatus,
    PolicyReference,
)
from ..core.validation import ConstitutionSnapshot
from ..persistence.errors import PersistenceError, PersistenceErrorCode
from ..persistence.runs import RunCreate, RunOutputRef, RunRecord, RunStatus
from ..sources.bridge import DocumentReader
from .models import (
    RULES_VERSION,
    AuthorityPolicy,
    CompositionBasis,
    CompositionSection,
    DraftComposition,
    ExactReference,
    FindingLevel,
    IntrinsicDiagnosticCode,
    IntrinsicFinding,
    IntrinsicValidationReport,
    ReferenceKind,
    SelectionMode,
    SynthesisConfig,
    draft_content_digest,
    draft_content_digest_from_parts,
    legacy_draft_content_digest,
)
from .validation import (
    evaluate,
    load_current_snapshot,
    validate_composition_entries,
)


class SynthesisError(ValueError):
    """Stable synthesis/configuration error that is not a draft blocker."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True, slots=True)
class SynthesisResult:
    draft: ConstitutionDraft
    composition: DraftComposition
    report: IntrinsicValidationReport
    state: object
    run: RunRecord

    @property
    def draft_id(self) -> str:
        return self.draft.draft_id

    @property
    def composition_id(self) -> str:
        return self.composition.composition_id

    @property
    def report_id(self) -> str:
        return self.report.report_id

    @property
    def run_id(self) -> str:
        return self.run.run_id

    @property
    def blocked(self) -> bool:
        return self.report.blocked

    @property
    def content_digest(self) -> str:
        return self.composition.draft_content_sha256


def _require_store(store: object) -> object:
    if store is None:
        raise SynthesisError("STORE_REQUIRED", "an explicit persistence store is required")
    return store


def _require_id(value: object, field: str) -> str:
    try:
        return require_id(value, field)
    except Exception as exc:
        raise SynthesisError("INVALID_ID", f"{field} is not a valid identifier: {exc}") from exc


def _require_hash(value: object, field: str) -> str:
    try:
        return require_hash(value, field)
    except Exception as exc:
        raise SynthesisError("INVALID_DIGEST", f"{field} is not a SHA-256 digest: {exc}") from exc


def _normalize_config(value: object) -> SynthesisConfig:
    if isinstance(value, SynthesisConfig):
        config = value
    elif isinstance(value, Mapping):
        try:
            config = SynthesisConfig.from_dict(dict(value))
        except Exception as exc:
            raise SynthesisError("INVALID_CONFIG", f"invalid synthesis config: {exc}") from exc
    else:
        raise SynthesisError("INVALID_CONFIG", "config must be a SynthesisConfig")
    if config.rules_version != RULES_VERSION:
        raise SynthesisError(
            "UNSUPPORTED_RULES_VERSION",
            f"rules_version {config.rules_version!r} is not supported; expected {RULES_VERSION!r}",
        )
    return config


def _normalize_authority(value: object) -> AuthorityPolicy | None:
    if value is None:
        return None
    if isinstance(value, AuthorityPolicy):
        return value
    if isinstance(value, Mapping):
        try:
            return AuthorityPolicy.from_dict(dict(value))
        except Exception as exc:
            raise SynthesisError("INVALID_AUTHORITY_POLICY", str(exc)) from exc
    raise SynthesisError("INVALID_AUTHORITY_POLICY", "authority_policy must be an AuthorityPolicy or None")


def _normalize_selection(value: object) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise SynthesisError("INVALID_SELECTION", "selected_revision_ids must be a sequence of IDs")
    result: list[str] = []
    for index, item in enumerate(value):
        if type(item) is not str:
            raise SynthesisError(
                "INVALID_SELECTION",
                f"selected_revision_ids[{index}] must be a string identifier",
            )
        try:
            result.append(require_id(item, f"selected_revision_ids[{index}]"))
        except Exception as exc:
            raise SynthesisError("INVALID_SELECTION", str(exc)) from exc
    return tuple(result)


def _gov_policy_or_none(store: object, project_id: str) -> object | None:
    try:
        return store.get_governance_policy(project_id)  # type: ignore[attr-defined]
    except PersistenceError as exc:
        if exc.code == "GOVERNANCE_NOT_CONFIGURED":
            return None
        raise


def _draft_identity_id(
    *,
    project_id: str,
    config: SynthesisConfig,
    requested: tuple[str, ...],
    effective_selection: tuple[str, ...],
    manifest: tuple[object, ...],
    sections: tuple[CompositionSection, ...],
    authority_policy: AuthorityPolicy | None,
) -> str:
    if config.draft_id is not None:
        return config.draft_id
    payload = {
        "record_type": "draft_synthesis_identity",
        "schema_version": "1.0",
        "project_id": project_id,
        "configuration": config.to_dict(),
        "requested_selection": list(sorted(requested)),
        "effective_selection": list(effective_selection),
        "manifest": [item.to_dict() for item in manifest],  # type: ignore[union-attr]
        "sections": [item.to_dict() for item in sections],
        "policy_ref": config.policy_ref.to_dict(),
        "parent_release_id": config.parent_release_id,
        "authority_policy": (
            authority_policy.to_dict() if authority_policy is not None else None
        ),
    }
    return "draft-" + canonical_sha256(payload)


def _semantic_artifact_payload(
    entity: object, *, ignore: tuple[str, ...] = ()
) -> dict[str, object]:
    data = dict(entity.to_dict())  # type: ignore[attr-defined]
    data.pop("provenance_state_digest_sha256", None)
    for key in ignore:
        data.pop(key, None)
    return data


def _check_expected_state(
    store: object,
    project_id: str,
    expected_digest: str | None,
    expected_revision: int | None,
) -> object:
    state = store.get_state(project_id)  # type: ignore[attr-defined]
    if expected_revision is not None:
        if type(expected_revision) is not int or expected_revision != state.revision:
            raise PersistenceError(
                PersistenceErrorCode.STALE_REVISION,
                f"expected revision {expected_revision!r}, current is {state.revision}",
            )
    if expected_digest is not None:
        digest = _require_hash(expected_digest, "expected_digest")
        if state.digest_sha256 != digest:
            raise PersistenceError(
                PersistenceErrorCode.STALE_REVISION,
                "expected state digest does not match current synthesis state",
            )
    return state


def _run_or_existing(
    store: object,
    command: RunCreate,
) -> tuple[RunRecord, bool]:
    """Create a run; if the deterministic id exists, validate/reuse it safely."""

    try:
        run = store.create_run(command)  # type: ignore[attr-defined]
    except PersistenceError as exc:
        if exc.code != PersistenceErrorCode.RUN_ALREADY_EXISTS.value:
            raise
        run = store.get_run(command.project_id, command.run_id)  # type: ignore[attr-defined]
        if (
            run.kind != command.kind
            or run.input_sha256 != command.input_sha256
            or run.config_sha256 != command.config_sha256
            or run.policy_sha256 != command.policy_sha256
        ):
            raise SynthesisError(
                "RUN_ID_CONFLICT",
                f"run {command.run_id!r} already exists with different inputs",
            )
        if run.status is RunStatus.PENDING:
            run = store.update_run(  # type: ignore[attr-defined]
                command.project_id,
                command.run_id,
                expected_version=run.version,
                status=RunStatus.RUNNING,
            )
        return run, False
    run = store.update_run(  # type: ignore[attr-defined]
        command.project_id,
        command.run_id,
        expected_version=run.version,
        status=RunStatus.RUNNING,
    )
    return run, True


def _finish_run(
    store: object,
    run: RunRecord,
    outputs: tuple[RunOutputRef, ...],
) -> RunRecord:
    return store.update_run(  # type: ignore[attr-defined]
        run.project_id,
        run.run_id,
        expected_version=run.version,
        status=RunStatus.COMPLETED,
        outputs=outputs,
    )


def _fail_run(store: object, run: RunRecord, code: str, message: str) -> None:
    try:
        store.update_run(  # type: ignore[attr-defined]
            run.project_id,
            run.run_id,
            expected_version=run.version,
            status=RunStatus.FAILED,
            diagnostics=(Diagnostic(code=code, message=message),),
        )
    except Exception:
        pass


def synthesize(
    project_id: str | None = None,
    selected_revision_ids: Sequence[str] | None = None,
    config: SynthesisConfig | Mapping[str, object] | None = None,
    expected_digest: str | None = None,
    *,
    store: object | None = None,
    authority_policy: AuthorityPolicy | Mapping[str, object] | None = None,
    reader: DocumentReader | None = None,
    run_id: str | None = None,
    expected_revision: int | None = None,
) -> SynthesisResult:
    """Synthesize a deterministic, persisted constitutional draft and report."""

    store = _require_store(store)
    project_id = _require_id(project_id, "project_id")
    if expected_digest is None:
        raise SynthesisError("EXPECTED_DIGEST_REQUIRED", "expected_digest is required")
    normalized_config = _normalize_config(config)
    requested = _normalize_selection(selected_revision_ids)
    normalized_authority = _normalize_authority(authority_policy)
    if (
        normalized_config.selection_mode is SelectionMode.ALL_APPROVED_CURRENT
        and requested
    ):
        raise SynthesisError(
            "INVALID_SELECTION",
            "all_approved_current selection does not accept selected_revision_ids",
        )
    if run_id is not None:
        run_id = _require_id(run_id, "run_id")

    state = _check_expected_state(
        store, project_id, expected_digest, expected_revision
    )
    project, snapshot, sources, documents, spans = load_current_snapshot(
        store, store._ensure_open(), project_id  # type: ignore[attr-defined]
    )
    # Re-read state after loading to ensure the expected state still holds.
    if store.get_state(project_id).digest_sha256 != state.digest_sha256:  # type: ignore[attr-defined]
        raise PersistenceError(
            PersistenceErrorCode.STALE_REVISION,
            "project state changed while preparing synthesis",
        )
    governance_policy = _gov_policy_or_none(store, project_id)

    evaluation = evaluate(
        project=project,
        snapshot=snapshot,
        store=store,
        selected_revision_ids=requested,
        config=normalized_config,
        authority_policy=normalized_authority,
        governance_policy=governance_policy,
        source_records=sources,
        document_revisions=documents,
        evidence_spans=spans,
        reader=reader,
    )

    draft_id = _draft_identity_id(
        project_id=project_id,
        config=normalized_config,
        requested=requested,
        effective_selection=evaluation.selected_revision_ids,
        manifest=evaluation.manifest,
        sections=evaluation.sections,
        authority_policy=normalized_authority,
    )
    draft_content_sha256 = draft_content_digest_from_parts(
        project_id=project_id,
        draft_id=draft_id,
        manifest=evaluation.manifest,
        policy_ref=normalized_config.policy_ref,
        parent_release_id=normalized_config.parent_release_id,
        sections=evaluation.sections,
    )
    composition = DraftComposition.create(
        project_id=project_id,
        draft_id=draft_id,
        draft_content_sha256=draft_content_sha256,
        selected_revision_ids=evaluation.selected_revision_ids,
        manifest=evaluation.manifest,
        revisions=evaluation.revisions,
        sections=evaluation.sections,
        configuration=normalized_config,
        policy_ref=normalized_config.policy_ref,
        authority_policy=normalized_authority,
        input_digests=evaluation.input_digests,
        provenance_state_digest_sha256=state.digest_sha256,
    )
    report = IntrinsicValidationReport.create(
        project_id=project_id,
        draft_id=draft_id,
        draft_content_sha256=draft_content_sha256,
        composition_id=composition.composition_id,
        composition_digest_sha256=composition.digest_sha256,
        rules_version=normalized_config.rules_version,
        policy_ref=normalized_config.policy_ref,
        configuration_sha256=normalized_config.digest_sha256,
        input_digests=evaluation.input_digests,
        findings=evaluation.findings,
        coverage=evaluation.coverage,
        limitations=evaluation.limitations,
        provenance_state_digest_sha256=state.digest_sha256,
    )
    draft = ConstitutionDraft(
        draft_id=draft_id,
        project_id=project_id,
        manifest=evaluation.manifest,
        policy_ref=normalized_config.policy_ref,
        status=DraftStatus.BLOCKED if report.blocked else DraftStatus.REVIEWABLE,
        parent_release_id=normalized_config.parent_release_id,
    )

    # Idempotent return for an identical persisted semantic synthesis.  The
    # full-state provenance digest may differ after unrelated activity; it is
    # recorded but never invalidates the semantic artifact identity.
    existing = _existing_synthesis(
        store,
        project_id,
        draft,
        composition,
        report,
    )
    if existing is not None:
        return existing

    run_deterministic_id = run_id or (
        "synthesis-"
        + canonical_sha256(
            {
                "project_id": project_id,
                "state": state.digest_sha256,
                "draft_id": draft_id,
                "composition_id": composition.composition_id,
                "report_id": report.report_id,
            }
        )
    )
    input_sha256 = canonical_sha256(
        {
            "project_id": project_id,
            "project_state_digest": state.digest_sha256,
            "configuration": normalized_config.to_dict(),
            "selected_revision_ids": list(requested),
            "effective_selection": list(evaluation.selected_revision_ids),
            "manifest": [item.to_dict() for item in evaluation.manifest],
            "sections": [item.to_dict() for item in evaluation.sections],
            "input_digests": [item.to_dict() for item in evaluation.input_digests],
        }
    )
    policy_sha256 = (
        normalized_authority.digest_sha256
        if normalized_authority is not None
        else canonical_sha256(normalized_config.policy_ref.to_dict())
    )
    command = RunCreate(
        run_id=run_deterministic_id,
        project_id=project_id,
        kind="constitution-synthesis",
        input_sha256=input_sha256,
        config_sha256=normalized_config.digest_sha256,
        policy_sha256=policy_sha256,
    )
    run, created = _run_or_existing(store, command)
    from ..persistence.ports import EntityBatch

    batch = EntityBatch(
        drafts=(draft,),
        draft_compositions=(composition,),
        intrinsic_reports=(report,),
    )
    try:
        new_state = store.commit_synthesis(  # type: ignore[attr-defined]
            project_id,
            batch,
            expected_digest=state.digest_sha256,
        )
    except Exception as exc:
        if created or run.status is RunStatus.RUNNING:
            _fail_run(store, run, "SYNTHESIS_COMMIT_FAILED", str(exc))
        raise
    outputs = (
        RunOutputRef(
            artifact_type="constitution-draft",
            artifact_id=draft.draft_id,
            digest_sha256=canonical_sha256(draft.to_dict()),
            locator="sqlite",
        ),
        RunOutputRef(
            artifact_type="draft-composition",
            artifact_id=composition.composition_id,
            digest_sha256=composition.digest_sha256,
            locator="sqlite",
        ),
        RunOutputRef(
            artifact_type="intrinsic-validation-report",
            artifact_id=report.report_id,
            digest_sha256=report.digest_sha256,
            locator="sqlite",
        ),
    )
    try:
        completed = _finish_run(store, run, outputs)
    except Exception:
        # The artifacts are already immutable and committed; recovery can
        # reconcile the run completion without recreating them.
        completed = store.get_run(project_id, run.run_id)  # type: ignore[attr-defined]
        raise
    return SynthesisResult(
        draft=draft,
        composition=composition,
        report=report,
        state=new_state,
        run=completed,
    )


def _existing_synthesis(
    store: object,
    project_id: str,
    draft: ConstitutionDraft,
    composition: DraftComposition,
    report: IntrinsicValidationReport,
) -> SynthesisResult | None:
    try:
        existing_draft = store.get_draft(project_id, draft.draft_id)  # type: ignore[attr-defined]
    except PersistenceError as exc:
        if exc.code in (
            PersistenceErrorCode.ENTITY_NOT_FOUND.value,
            PersistenceErrorCode.PROJECT_NOT_FOUND.value,
        ):
            return None
        raise
    if existing_draft != draft:
        raise SynthesisError(
            "ARTIFACT_CONFLICT",
            "a deterministic synthesis draft ID already exists with different content",
        )
    candidates = [
        item
        for item in store.list_draft_compositions(project_id, draft_id=draft.draft_id)  # type: ignore[attr-defined]
        if _semantic_artifact_payload(item)
        == _semantic_artifact_payload(composition)
    ]
    if not candidates:
        raise SynthesisError(
            "ARTIFACT_CONFLICT",
            "draft already exists without its exact semantic synthesis composition",
        )
    existing_comp = candidates[-1]
    reports = [
        item
        for item in store.list_intrinsic_validation_reports(  # type: ignore[attr-defined]
            project_id,
            draft_id=draft.draft_id,
            composition_id=existing_comp.composition_id,
        )
        if _semantic_artifact_payload(
            item, ignore=("composition_digest_sha256", "report_id")
        )
        == _semantic_artifact_payload(
            report, ignore=("composition_digest_sha256", "report_id")
        )
    ]
    if not reports:
        raise SynthesisError(
            "ARTIFACT_CONFLICT",
            "draft composition already exists without its semantic synthesis report",
        )
    existing_report = reports[-1]
    run = None
    for item in store.list_runs(project_id, kind="constitution-synthesis"):  # type: ignore[attr-defined]
        if any(
            output.artifact_type == "draft-composition"
            and output.artifact_id == existing_comp.composition_id
            and output.digest_sha256 == existing_comp.digest_sha256
            for output in item.outputs
        ):
            run = item
            break
    if run is None:
        raise SynthesisError(
            "ARTIFACT_WITHOUT_RUN",
            "persisted synthesis artifacts exist without a completed run; call recover_synthesis_run",
        )
    return SynthesisResult(
        draft=existing_draft,
        composition=existing_comp,
        report=existing_report,
        state=store.get_state(project_id),  # type: ignore[attr-defined]
        run=run,
    )

def recover_synthesis_run(
    *,
    store: object,
    project_id: str,
    run_id: str,
) -> SynthesisResult:
    """Reconcile a synthesis run left incomplete after an atomic artifact commit."""

    store = _require_store(store)
    project_id = _require_id(project_id, "project_id")
    run_id = _require_id(run_id, "run_id")
    run = store.get_run(project_id, run_id)  # type: ignore[attr-defined]
    if run.kind != "constitution-synthesis":
        raise SynthesisError("RUN_KIND_MISMATCH", "run is not a synthesis run")
    if run.status is RunStatus.COMPLETED:
        comp_ref = next(
            (item for item in run.outputs if item.artifact_type == "draft-composition"),
            None,
        )
        if comp_ref is None:
            raise SynthesisError("RUN_OUTPUT_INCOMPLETE", "completed synthesis run lacks composition output")
        comp = store.get_draft_composition(project_id, comp_ref.artifact_id)  # type: ignore[attr-defined]
        draft = store.get_draft(project_id, comp.draft_id)  # type: ignore[attr-defined]
        reports = store.list_intrinsic_validation_reports(  # type: ignore[attr-defined]
            project_id, draft_id=comp.draft_id, composition_id=comp.composition_id
        )
        if not reports:
            raise SynthesisError("RUN_OUTPUT_INCOMPLETE", "synthesis report is unavailable")
        return SynthesisResult(
            draft=draft,
            composition=comp,
            report=reports[-1],
            state=store.get_state(project_id),  # type: ignore[attr-defined]
            run=run,
        )
    # Find the newest composition/report pair not already owned by a completed run.
    referenced = {
        (output.artifact_id, output.digest_sha256)
        for item in store.list_runs(project_id)  # type: ignore[attr-defined]
        if item.status is RunStatus.COMPLETED
        for output in item.outputs
        if output.artifact_type in ("draft-composition", "intrinsic-validation-report")
    }
    comps = [
        item
        for item in store.list_draft_compositions(project_id)  # type: ignore[attr-defined]
        if (item.composition_id, item.digest_sha256) not in referenced
    ]
    if not comps:
        raise SynthesisError("NO_RECOVERABLE_ARTIFACTS", "no committed synthesis artifact awaits recovery")
    comp = comps[-1]
    reports = store.list_intrinsic_validation_reports(  # type: ignore[attr-defined]
        project_id, draft_id=comp.draft_id, composition_id=comp.composition_id
    )
    if not reports:
        raise SynthesisError("NO_RECOVERABLE_ARTIFACTS", "composition has no persisted report")
    report = reports[-1]
    draft = store.get_draft(project_id, comp.draft_id)  # type: ignore[attr-defined]
    outputs = (
        RunOutputRef(
            artifact_type="constitution-draft",
            artifact_id=draft.draft_id,
            digest_sha256=canonical_sha256(draft.to_dict()),
            locator="sqlite",
        ),
        RunOutputRef(
            artifact_type="draft-composition",
            artifact_id=comp.composition_id,
            digest_sha256=comp.digest_sha256,
            locator="sqlite",
        ),
        RunOutputRef(
            artifact_type="intrinsic-validation-report",
            artifact_id=report.report_id,
            digest_sha256=report.digest_sha256,
            locator="sqlite",
        ),
    )
    completed = _finish_run(store, run, outputs)
    return SynthesisResult(
        draft=draft,
        composition=comp,
        report=report,
        state=store.get_state(project_id),  # type: ignore[attr-defined]
        run=completed,
    )


def validate_draft_intrinsically(
    project_id: str | None = None,
    draft_id: str | None = None,
    *,
    store: object | None = None,
    reader: DocumentReader | None = None,
    expected_digest: str | None = None,
    expected_revision: int | None = None,
    run_id: str | None = None,
) -> IntrinsicValidationReport:
    """Recompute and persist an immutable intrinsic report for an existing draft."""

    store = _require_store(store)
    project_id = _require_id(project_id, "project_id")
    draft_id = _require_id(draft_id, "draft_id")
    if expected_digest is not None:
        expected_digest = _require_hash(expected_digest, "expected_digest")
    if run_id is not None:
        run_id = _require_id(run_id, "run_id")
    state = _check_expected_state(
        store, project_id, expected_digest, expected_revision
    )
    draft = store.get_draft(project_id, draft_id)  # type: ignore[attr-defined]
    compositions = store.list_draft_compositions(  # type: ignore[attr-defined]
        project_id, draft_id=draft_id
    )
    composition = compositions[-1] if compositions else None
    if composition is not None:
        config = composition.configuration
        authority_policy = composition.authority_policy
        requested = (
            ()
            if config.selection_mode is SelectionMode.ALL_APPROVED_CURRENT
            else tuple(composition.selected_revision_ids)
        )
    else:
        config = SynthesisConfig(
            policy_ref=draft.policy_ref,
            selection_mode=SelectionMode.EXPLICIT,
            draft_id=draft.draft_id,
            parent_release_id=draft.parent_release_id,
        )
        authority_policy = None
        requested = tuple(item.revision_id for item in draft.manifest)

    project, snapshot, sources, documents, spans = load_current_snapshot(
        store, store._ensure_open(), project_id  # type: ignore[attr-defined]
    )
    governance_policy = _gov_policy_or_none(store, project_id)
    evaluation = evaluate(
        project=project,
        snapshot=snapshot,
        store=store,
        selected_revision_ids=requested,
        config=config,
        authority_policy=authority_policy,
        governance_policy=governance_policy,
        source_records=sources,
        document_revisions=documents,
        evidence_spans=spans,
        reader=reader,
    )

    findings = list(evaluation.findings)
    limitations = list(evaluation.limitations)
    if composition is not None:
        findings.extend(validate_composition_entries(composition, snapshot))
        comp_ref = ExactReference(
            kind=ReferenceKind.COMPOSITION,
            ref_id=composition.composition_id,
            digest_sha256=composition.digest_sha256,
        )
        draft_ref = ExactReference(
            kind=ReferenceKind.DRAFT,
            ref_id=draft.draft_id,
            digest_sha256=canonical_sha256(draft.to_dict()),
        )
        content_digest = draft_content_digest(draft, composition.sections)
        mismatches: list[str] = []
        if draft.manifest != composition.manifest:
            mismatches.append("manifest")
        if draft.policy_ref != composition.policy_ref:
            mismatches.append("policy_ref")
        if draft.parent_release_id != composition.configuration.parent_release_id:
            mismatches.append("parent_release_id")
        if content_digest != composition.draft_content_sha256:
            mismatches.append("draft_content_sha256")
        if mismatches:
            findings.append(
                IntrinsicFinding(
                    code=IntrinsicDiagnosticCode.CONTENT_DIGEST_MISMATCH,
                    level=FindingLevel.BLOCKER,
                    message=(
                        "Current draft differs from its immutable composition fields: "
                        + ", ".join(mismatches)
                        + ". Semantic edits require a new draft and composition."
                    ),
                    references=(draft_ref, comp_ref),
                )
            )
        if (
            evaluation.sections != composition.sections
            or evaluation.manifest != composition.manifest
            or evaluation.revisions != composition.revisions
        ):
            findings.append(
                IntrinsicFinding(
                    code=IntrinsicDiagnosticCode.COMPOSITION_MISMATCH,
                    level=FindingLevel.BLOCKER,
                    message=(
                        "Current approved revisions or controlled selection no longer "
                        "produce the stored composition exactly."
                    ),
                    references=(comp_ref, draft_ref),
                )
            )
            limitations.append(
                "The stored composition differs from current revisions or selection; "
                "a new synthesis draft is required."
            )
        report = IntrinsicValidationReport.create(
            project_id=project_id,
            draft_id=draft_id,
            draft_content_sha256=content_digest,
            composition_id=composition.composition_id,
            composition_digest_sha256=composition.digest_sha256,
            rules_version=composition.configuration.rules_version,
            policy_ref=composition.policy_ref,
            configuration_sha256=composition.configuration.digest_sha256,
            input_digests=evaluation.input_digests,
            findings=tuple(findings),
            coverage=evaluation.coverage,
            limitations=tuple(limitations),
            provenance_state_digest_sha256=state.digest_sha256,
        )
    else:
        draft_ref = ExactReference(
            kind=ReferenceKind.DRAFT,
            ref_id=draft.draft_id,
            digest_sha256=canonical_sha256(draft.to_dict()),
        )
        findings.append(
            IntrinsicFinding(
                code=IntrinsicDiagnosticCode.COMPOSITION_MISSING,
                level=FindingLevel.BLOCKER,
                message=(
                    "Draft predates persisted composition artifacts; a new synthesis "
                    "draft and composition are required."
                ),
                references=(draft_ref,),
            )
        )
        limitations.append(
            "Legacy draft has no immutable composition; validation cannot pass."
        )
        report = IntrinsicValidationReport.create(
            project_id=project_id,
            draft_id=draft_id,
            draft_content_sha256=legacy_draft_content_digest(draft),
            composition_id=None,
            composition_digest_sha256=None,
            rules_version=config.rules_version,
            policy_ref=config.policy_ref,
            configuration_sha256=config.digest_sha256,
            input_digests=evaluation.input_digests,
            findings=tuple(findings),
            coverage=evaluation.coverage,
            limitations=tuple(limitations),
            provenance_state_digest_sha256=state.digest_sha256,
        )

    try:
        existing_report = store.get_intrinsic_validation_report(  # type: ignore[attr-defined]
            project_id, report.report_id
        )
    except PersistenceError as exc:
        if exc.code not in (
            PersistenceErrorCode.ENTITY_NOT_FOUND.value,
            PersistenceErrorCode.PROJECT_NOT_FOUND.value,
        ):
            raise
    else:
        if (
            _semantic_artifact_payload(existing_report)
            != _semantic_artifact_payload(report)
        ):
            raise SynthesisError(
                "ARTIFACT_CONFLICT",
                "deterministic intrinsic report ID exists with different semantics",
            )
        return existing_report

    deterministic_run_id = run_id or (
        "validation-"
        + canonical_sha256(
            {
                "project_id": project_id,
                "state": state.digest_sha256,
                "draft_id": draft_id,
                "report_id": report.report_id,
            }
        )
    )
    input_sha256 = canonical_sha256(
        {
            "project_id": project_id,
            "project_state_digest": state.digest_sha256,
            "draft_id": draft_id,
            "draft_content_sha256": report.draft_content_sha256,
            "configuration_sha256": report.configuration_sha256,
            "report_id": report.report_id,
        }
    )
    policy_sha256 = (
        authority_policy.digest_sha256
        if authority_policy is not None
        else canonical_sha256(config.policy_ref.to_dict())
    )
    command = RunCreate(
        run_id=deterministic_run_id,
        project_id=project_id,
        kind="intrinsic-validation",
        input_sha256=input_sha256,
        config_sha256=report.configuration_sha256,
        policy_sha256=policy_sha256,
    )
    run, created = _run_or_existing(store, command)
    from ..persistence.ports import EntityBatch

    try:
        store.commit_synthesis(  # type: ignore[attr-defined]
            project_id,
            EntityBatch(intrinsic_reports=(report,)),
            expected_digest=state.digest_sha256,
        )
    except Exception as exc:
        if created or run.status is RunStatus.RUNNING:
            _fail_run(store, run, "INTRINSIC_VALIDATION_COMMIT_FAILED", str(exc))
        raise
    outputs = (
        RunOutputRef(
            artifact_type="intrinsic-validation-report",
            artifact_id=report.report_id,
            digest_sha256=report.digest_sha256,
            locator="sqlite",
        ),
    )
    try:
        _finish_run(store, run, outputs)
    except Exception:
        store.get_run(project_id, run.run_id)  # type: ignore[attr-defined]
        raise
    return report


def recover_validation_run(
    *,
    store: object,
    project_id: str,
    run_id: str,
) -> IntrinsicValidationReport:
    """Reconcile a validation run left incomplete after report persistence."""

    store = _require_store(store)
    project_id = _require_id(project_id, "project_id")
    run_id = _require_id(run_id, "run_id")
    run = store.get_run(project_id, run_id)  # type: ignore[attr-defined]
    if run.kind != "intrinsic-validation":
        raise SynthesisError("RUN_KIND_MISMATCH", "run is not an intrinsic validation run")
    if run.status is RunStatus.COMPLETED:
        ref = next(
            (
                item
                for item in run.outputs
                if item.artifact_type == "intrinsic-validation-report"
            ),
            None,
        )
        if ref is None:
            raise SynthesisError("RUN_OUTPUT_INCOMPLETE", "completed validation run lacks report output")
        return store.get_intrinsic_validation_report(project_id, ref.artifact_id)  # type: ignore[attr-defined]
    referenced = {
        (output.artifact_id, output.digest_sha256)
        for item in store.list_runs(project_id)  # type: ignore[attr-defined]
        if item.status is RunStatus.COMPLETED
        for output in item.outputs
        if output.artifact_type == "intrinsic-validation-report"
    }
    reports = [
        item
        for item in store.list_intrinsic_validation_reports(project_id)  # type: ignore[attr-defined]
        if (item.report_id, item.digest_sha256) not in referenced
    ]
    if not reports:
        raise SynthesisError("NO_RECOVERABLE_ARTIFACTS", "no persisted report awaits recovery")
    report = reports[-1]
    completed = _finish_run(
        store,
        run,
        (
            RunOutputRef(
                artifact_type="intrinsic-validation-report",
                artifact_id=report.report_id,
                digest_sha256=report.digest_sha256,
                locator="sqlite",
            ),
        ),
    )
    return report


__all__ = [
    "SynthesisError",
    "SynthesisResult",
    "recover_synthesis_run",
    "recover_validation_run",
    "synthesize",
    "validate_draft_intrinsically",
]
