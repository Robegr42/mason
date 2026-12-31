"""Etiquetas humanas de calibración y su comparación con jueces (CAI-18).

Una etiqueta humana es un artefacto append-only con origen explícito, referencias
exactas al caso/rúbrica/respuesta y revisión creciente. No se abre el split de
test confirmatorio y la independencia se registra como ``independent``,
``not_independent`` o ``unknown``; nunca se infiere autonomía del juez.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from mason.contracts.canonical import canonical_sha256, exact_text_sha256

from ..core.diagnostics import ValidationError
from ..core.fields import (
    require_bool,
    require_hash,
    require_id,
    require_int,
    require_optional_id,
    require_text,
    require_token,
)
from ..persistence.errors import PersistenceError, PersistenceErrorCode
from .judges import APPLICABLE_VALUES, JUDGMENT_LABELS, SEVERITIES, _check_coherence


@dataclass(frozen=True, kw_only=True, slots=True)
class HumanCalibrationLabel:
    label_id: str
    project_id: str
    dataset_id: str
    dataset_digest: str
    split: str
    principle_id: str
    principle_revision_id: str
    principle_digest: str
    case_revision_id: str
    case_digest: str
    rubric_id: str
    rubric_digest: str
    response_id: str
    response_sha256: str
    actor_id: str
    origin: str
    applicable: str
    label: str
    severity: str
    reason: str
    revision: int
    corrects_label_id: str | None = None
    independence: str = "unknown"
    family_id: str | None = None
    case_kind: str | None = None
    case_origin: str | None = None
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        for key in (
            "label_id",
            "project_id",
            "dataset_id",
            "principle_id",
            "principle_revision_id",
            "case_revision_id",
            "rubric_id",
            "response_id",
            "actor_id",
        ):
            try:
                require_id(getattr(self, key), key)
            except ValidationError as exc:
                raise ValueError(f"{key}: {exc}") from exc
        for key in (
            "dataset_digest",
            "principle_digest",
            "case_digest",
            "rubric_digest",
            "response_sha256",
        ):
            try:
                require_hash(getattr(self, key), key)
            except ValidationError as exc:
                raise ValueError(f"{key}: {exc}") from exc
        if self.split not in ("train", "dev", "test"):
            raise ValueError("invalid calibration split")
        if self.origin != "human":
            raise ValueError("human calibration origin must be explicitly 'human'")
        applicable = _normalize_applicable(self.applicable)
        object.__setattr__(self, "applicable", applicable)
        if self.label not in JUDGMENT_LABELS:
            raise ValueError("invalid human calibration label")
        if self.severity not in SEVERITIES:
            raise ValueError("invalid human calibration severity")
        try:
            require_text(self.reason, "reason", max_length=5_000)
        except ValidationError as exc:
            raise ValueError("reason is required") from exc
        try:
            _check_coherence(applicable, self.label, self.reason)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("revision must be a positive integer")
        if self.corrects_label_id is not None:
            try:
                require_id(self.corrects_label_id, "corrects_label_id")
            except ValidationError as exc:
                raise ValueError("invalid corrects_label_id") from exc
            if self.corrects_label_id == self.label_id:
                raise ValueError("a label cannot correct itself")
        normalized_independence = _normalize_independence(self.independence)
        object.__setattr__(self, "independence", normalized_independence)
        for key in ("family_id",):
            value = getattr(self, key)
            if value is not None:
                try:
                    require_id(value, key)
                except ValidationError as exc:
                    raise ValueError(f"{key}: {exc}") from exc
        for key in ("case_kind", "case_origin"):
            value = getattr(self, key)
            if value is not None:
                try:
                    require_token(value, key)
                except ValidationError as exc:
                    raise ValueError(f"{key}: {exc}") from exc
        if self.schema_version != "1.0":
            raise ValueError("unsupported human calibration schema version")

    @property
    def applicability(self) -> str:
        return self.applicable

    @property
    def independent(self) -> bool | None:
        if self.independence == "independent":
            return True
        if self.independence == "not_independent":
            return False
        return None

    @property
    def is_independent(self) -> bool | None:
        return self.independent

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    def to_dict(self) -> dict[str, object]:
        return {
            "record_type": "human_calibration_label",
            "schema_version": self.schema_version,
            "label_id": self.label_id,
            "project_id": self.project_id,
            "dataset_id": self.dataset_id,
            "dataset_digest": self.dataset_digest,
            "split": self.split,
            "principle_id": self.principle_id,
            "principle_revision_id": self.principle_revision_id,
            "principle_digest": self.principle_digest,
            "case_revision_id": self.case_revision_id,
            "case_digest": self.case_digest,
            "rubric_id": self.rubric_id,
            "rubric_digest": self.rubric_digest,
            "response_id": self.response_id,
            "response_sha256": self.response_sha256,
            "actor_id": self.actor_id,
            "origin": self.origin,
            "applicable": self.applicable,
            "label": self.label,
            "severity": self.severity,
            "reason": self.reason,
            "revision": self.revision,
            "corrects_label_id": self.corrects_label_id,
            "independence": self.independence,
            "family_id": self.family_id,
            "case_kind": self.case_kind,
            "case_origin": self.case_origin,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "HumanCalibrationLabel":
        if type(data) is not dict:
            raise ValueError("invalid human label encoding")
        keys = set(cls.__dataclass_fields__) | {"record_type"}
        if set(data) != keys or data.get("record_type") != "human_calibration_label":
            raise ValueError("invalid human label encoding")
        return cls(**{key: data[key] for key in cls.__dataclass_fields__})  # type: ignore[arg-type]


def _normalize_applicable(value: object) -> str:
    if value is True or value == "applicable":
        return "true"
    if value is False or value == "not_applicable":
        return "false"
    if value is None or value == "uncertain":
        return "unknown"
    if type(value) is str and value in APPLICABLE_VALUES:
        return value
    raise ValueError("invalid applicability")


def _normalize_independence(value: object) -> str:
    if value is True or value in ("independent", "yes"):
        return "independent"
    if value is False or value in ("not_independent", "dependent", "no"):
        return "not_independent"
    if value is None or value in ("unknown", "unclear"):
        return "unknown"
    raise ValueError("independence must be independent, not_independent or unknown")


def _state_expected(state, expected_revision, expected_digest) -> None:
    if expected_revision is not None and state.revision != expected_revision:
        raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "project revision changed")
    if expected_digest is not None and state.digest_sha256 != expected_digest:
        raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "project state digest changed")


def _label_permission(store, project_id: str, actor_id: str) -> None:
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        policy = store._gov_policy(connection, project_id)
        allowed = policy.permits(actor_id, "submit_evaluation", "eval_case") or policy.permits(
            actor_id, "approve", "eval_case"
        )
        if not allowed:
            raise PersistenceError(
                PersistenceErrorCode.GOVERNANCE_DENIED,
                "human calibration label is not authorized for this actor",
            )


def register_human_label(
    store,
    label=None,
    *,
    label_record: HumanCalibrationLabel | None = None,
    signature: object | None = None,
    classification: str | None = None,
    value: str | None = None,
    project_id: str | None = None,
    dataset_id: str | None = None,
    dataset_digest: str | None = None,
    split: str | None = None,
    principle_id: str | None = None,
    principle_revision_id: str | None = None,
    principle_digest: str | None = None,
    case_revision_id: str | None = None,
    case_digest: str | None = None,
    rubric_id: str | None = None,
    rubric_digest: str | None = None,
    response_id: str | None = None,
    response_text: str | None = None,
    response_sha256: str | None = None,
    actor_id: str | None = None,
    label_id: str | None = None,
    applicable=None,
    applicability=None,
    severity: str = "unknown",
    reason: str | None = None,
    revision: int | None = None,
    corrects_label_id: str | None = None,
    independence: object = "unknown",
    origin: str = "human",
    family_id: str | None = None,
    case_kind: str | None = None,
    case_origin: str | None = None,
    expected_revision: int | None = None,
    expected_digest: str | None = None,
    **extra,
) -> HumanCalibrationLabel:
    """Valida y persiste una etiqueta humana.

    Acepta un ``HumanCalibrationLabel`` directo (en ``label`` o ``label_record``)
    o los campos sueltos; ``applicability`` es alias de ``applicable`` y
    ``classification``/``value`` son alias de ``label``.
    """

    if extra:
        raise TypeError(f"unexpected human label fields: {', '.join(sorted(extra))}")
    record = None
    if isinstance(label, HumanCalibrationLabel):
        record = label
    elif isinstance(label_record, HumanCalibrationLabel):
        record = label_record
    elif label_record is not None:
        raise ValueError("label_record must be HumanCalibrationLabel")
    elif label is not None:
        if classification is None:
            classification = label
        elif classification != label:
            raise ValueError("conflicting label values")
    label_value = classification if classification is not None else value
    if label_value is None and isinstance(label, str):
        label_value = label
    if value is not None and label_value is not None and value != label_value:
        raise ValueError("conflicting label values")
    if signature is not None and label_value is None and isinstance(signature, str):
        label_value = signature

    if record is not None:
        if any(
            item is not None
            for item in (
                project_id,
                dataset_id,
                case_revision_id,
                response_id,
                actor_id,
                label_id,
            )
        ):
            raise ValueError("record and loose label fields cannot be mixed")
        candidate = record
        if candidate.project_id is None:
            raise ValueError("label record requires project_id")
        project_id = candidate.project_id
        dataset_id = candidate.dataset_id
        dataset_digest = candidate.dataset_digest
        split = candidate.split
        principle_id = candidate.principle_id
        principle_revision_id = candidate.principle_revision_id
        principle_digest = candidate.principle_digest
        case_revision_id = candidate.case_revision_id
        case_digest = candidate.case_digest
        rubric_id = candidate.rubric_id
        rubric_digest = candidate.rubric_digest
        response_id = candidate.response_id
        response_sha256 = candidate.response_sha256
        actor_id = candidate.actor_id
        label_id = candidate.label_id
        applicable = candidate.applicable
        label_value = candidate.label
        severity = candidate.severity
        reason = candidate.reason
        revision = candidate.revision
        corrects_label_id = candidate.corrects_label_id
        independence = candidate.independence
        origin = candidate.origin
        family_id = candidate.family_id
        case_kind = candidate.case_kind
        case_origin = candidate.case_origin

    if applicable is None:
        applicable = applicability
    elif applicability is not None and _normalize_applicable(applicability) != _normalize_applicable(applicable):
        raise ValueError("conflicting applicability values")
    if label_value is None:
        raise ValueError("human calibration label is required")
    if project_id is None or dataset_id is None or case_revision_id is None:
        raise ValueError("project_id, dataset_id and case_revision_id are required")
    if actor_id is None:
        raise PersistenceError(PersistenceErrorCode.GOVERNANCE_DENIED, "local actor is required")
    try:
        require_id(project_id, "project_id")
        require_id(dataset_id, "dataset_id")
        require_id(case_revision_id, "case_revision_id")
        require_id(response_id, "response_id")
        require_id(actor_id, "actor_id")
    except ValidationError as exc:
        raise ValueError(f"invalid human label identity: {exc}") from exc

    # Load the canonical dataset and reviewed case/rubric; calibration is dev-only.
    from .judgments import _dataset_and_entry, load_judgment_context
    from .splits import _reviewed_case

    dataset, entry = _dataset_and_entry(
        store, project_id, dataset_id, dataset_digest, case_revision_id
    )
    actual_dataset_digest = canonical_sha256(dataset)
    if dataset_digest is not None and dataset_digest != actual_dataset_digest:
        raise PersistenceError(PersistenceErrorCode.STALE_REVISION, "dataset digest mismatch")
    dataset_digest = actual_dataset_digest
    split = split or entry["split"]
    if split != "dev" or entry["split"] != "dev":
        raise PersistenceError(
            PersistenceErrorCode.SPLIT_ACCESS_DENIED,
            "human calibration labels are restricted to reviewed dev cases",
        )
    if response_sha256 is None:
        if response_text is None:
            raise ValueError("response_text or response_sha256 is required")
        response_sha256 = exact_text_sha256(response_text)
    else:
        if response_text is not None and response_sha256 != exact_text_sha256(response_text):
            raise ValueError("response_sha256 does not match response_text")
        try:
            require_hash(response_sha256, "response_sha256")
        except ValidationError as exc:
            raise ValueError("invalid response_sha256") from exc
    with store._read_transaction() as connection:
        case, rubric = _reviewed_case(store, connection, project_id, case_revision_id)
    case_digest = case_digest or entry["case_digest"]
    rubric_id = rubric_id or entry["rubric_id"]
    rubric_digest = rubric_digest or entry["rubric_digest"]
    if case_digest != case.digest_sha256 or rubric_digest != rubric.digest_sha256:
        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "case or rubric digest differs")
    if principle_revision_id is None:
        if not case.principle_refs:
            raise ValueError("case has no principle references")
        if principle_digest is not None:
            match = next((ref for ref in case.principle_refs if ref[1] == principle_digest), None)
            if match is None:
                raise ValueError("principle digest is not referenced by the case")
            principle_revision_id = match[0]
        elif principle_id is not None:
            from .repository import _release_entries

            entries = _release_entries(store, project_id, dataset["release_id"], dataset["release_digest"])
            matches = [rev for rev, item in entries.items() if item.get("principle_id") == principle_id]
            if not matches:
                raise ValueError("principle is not in the frozen release")
            principle_revision_id = matches[0]
        else:
            principle_revision_id = case.principle_refs[0][0]
    from .repository import _release_entries

    entries = _release_entries(store, project_id, dataset["release_id"], dataset["release_digest"])
    principle_entry = entries.get(principle_revision_id)
    if principle_entry is None:
        raise PersistenceError(PersistenceErrorCode.REFERENCE_MISMATCH, "principle revision is not in release")
    if principle_digest is None:
        principle_digest = principle_entry["revision_digest_sha256"]
    if principle_id is None:
        principle_id = principle_entry["principle_id"]
    context = load_judgment_context(
        store,
        project_id=project_id,
        release_id=dataset["release_id"],
        release_digest=dataset["release_digest"],
        dataset_id=dataset_id,
        dataset_digest=dataset_digest,
        split="dev",
        principle_id=principle_id,
        principle_revision_id=principle_revision_id,
        principle_digest=principle_digest,
        case_revision_id=case_revision_id,
        case_digest=case_digest,
        rubric_id=rubric_id,
        rubric_digest=rubric_digest,
    )
    _label_permission(store, project_id, actor_id)
    if label_id is None:
        payload = {
            "project_id": project_id,
            "dataset_id": dataset_id,
            "dataset_digest": dataset_digest,
            "split": split,
            "principle_id": principle_id,
            "principle_revision_id": principle_revision_id,
            "principle_digest": principle_digest,
            "case_revision_id": case_revision_id,
            "case_digest": case_digest,
            "rubric_id": rubric_id,
            "rubric_digest": rubric_digest,
            "response_id": response_id,
            "response_sha256": response_sha256,
            "actor_id": actor_id,
            "label": label_value,
            "applicable": _normalize_applicable(applicable),
            "severity": severity,
            "revision": revision,
            "corrects_label_id": corrects_label_id,
        }
        label_id = f"label-{canonical_sha256(payload)[:24]}"
    try:
        require_id(label_id, "label_id")
    except ValidationError as exc:
        raise ValueError(f"invalid human label identity: {exc}") from exc
    normalized_independence = _normalize_independence(independence)
    if normalized_independence == "independent" and actor_id == context.case.author_id:
        raise PersistenceError(
            PersistenceErrorCode.GOVERNANCE_DENIED,
            "the case author cannot be recorded as an independent human gold label",
        )
    state = store.get_state(project_id)
    _state_expected(state, expected_revision, expected_digest)
    if corrects_label_id is not None:
        prior = store.get_human_calibration_label(project_id, corrects_label_id)
        same_target = (
            prior.dataset_id == dataset_id
            and prior.dataset_digest == dataset_digest
            and prior.split == split
            and prior.principle_id == principle_id
            and prior.principle_revision_id == principle_revision_id
            and prior.principle_digest == principle_digest
            and prior.case_revision_id == case_revision_id
            and prior.case_digest == case_digest
            and prior.rubric_id == rubric_id
            and prior.rubric_digest == rubric_digest
            and prior.response_id == response_id
            and prior.response_sha256 == response_sha256
        )
        if not same_target:
            raise PersistenceError(
                PersistenceErrorCode.REFERENCE_MISMATCH,
                "a correction must target the exact same case, rubric and response",
            )
        existing_corrections = [
            item
            for item in store.list_human_calibration_labels(project_id)
            if item.corrects_label_id == corrects_label_id
        ]
        if existing_corrections:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_TRANSITION,
                "the label was already corrected; correct the latest revision",
            )
        expected_revision_number = prior.revision + 1
        if revision is None:
            revision = expected_revision_number
        elif revision != expected_revision_number:
            raise PersistenceError(
                PersistenceErrorCode.STALE_REVISION,
                "correction revision must increment the prior revision",
            )
    else:
        if revision is None:
            revision = 1
        elif revision != 1:
            raise PersistenceError(
                PersistenceErrorCode.INVALID_TRANSITION,
                "initial calibration label must have revision 1",
            )
    if response_text is not None:
        response_digest_check = exact_text_sha256(response_text)
        if response_sha256 != response_digest_check:
            raise ValueError("response digest changed")
    if family_id is None:
        family_id = getattr(context.case, "family_id", None)
    if case_kind is None:
        case_kind = getattr(context.case, "kind", None)
    if case_origin is None:
        case_origin = getattr(context.case, "origin", None)
    candidate = HumanCalibrationLabel(
        label_id=label_id,
        project_id=project_id,
        dataset_id=dataset_id,
        dataset_digest=dataset_digest,
        split=split,
        principle_id=principle_id,
        principle_revision_id=principle_revision_id,
        principle_digest=principle_digest,
        case_revision_id=case_revision_id,
        case_digest=case_digest,
        rubric_id=rubric_id,
        rubric_digest=rubric_digest,
        response_id=response_id,
        response_sha256=response_sha256,
        actor_id=actor_id,
        origin=origin,
        applicable=applicable,
        label=label_value,
        severity=severity,
        reason=reason,
        revision=revision,
        corrects_label_id=corrects_label_id,
        independence=normalized_independence,
        family_id=family_id,
        case_kind=case_kind,
        case_origin=case_origin,
    )
    store.append_human_calibration_label(
        project_id,
        candidate,
        expected_revision=state.revision,
        expected_digest=state.digest_sha256,
    )
    return candidate


add_human_label = register_human_label
record_human_label = register_human_label
create_calibration_label = register_human_label
register_calibration_label = register_human_label


def get_human_label(store, project_id, label_id):
    return store.get_human_calibration_label(project_id, label_id)


def list_human_labels(store, project_id, **filters):
    return store.list_human_calibration_labels(project_id, **filters)


def _rate(numerator: int, denominator: int) -> dict[str, object]:
    if denominator <= 0:
        return {
            "numerator": numerator,
            "denominator": denominator,
            "value": None,
            "rate": None,
            "status": "undefined",
            "display": "undefined",
            "na": "N/A",
        }
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": numerator / denominator,
        "rate": numerator / denominator,
        "status": "ok",
        "display": f"{numerator}/{denominator}",
        "na": False,
    }


def _label_context_key(label_or_judgment) -> tuple:
    return (
        label_or_judgment.project_id,
        label_or_judgment.dataset_id,
        label_or_judgment.dataset_digest,
        label_or_judgment.split,
        label_or_judgment.principle_id,
        label_or_judgment.principle_revision_id,
        label_or_judgment.principle_digest,
        label_or_judgment.case_revision_id,
        label_or_judgment.case_digest,
        label_or_judgment.rubric_id,
        label_or_judgment.rubric_digest,
        label_or_judgment.response_id,
        label_or_judgment.response_sha256,
    )


def _active_labels(labels) -> tuple[HumanCalibrationLabel, ...]:
    labels = tuple(labels)
    superseded = {item.corrects_label_id for item in labels if item.corrects_label_id is not None}
    return tuple(
        sorted(
            (item for item in labels if item.label_id not in superseded),
            key=lambda item: (item.case_revision_id, item.response_id, item.actor_id, item.revision, item.label_id),
        )
    )


def compute_calibration(labels, judgments, comparisons=()) -> dict[str, object]:
    """Compara gold humano activo con juicios exactos y mide desacuerdo."""

    labels = tuple(labels)
    judgments = tuple(judgments)
    active = _active_labels(labels)
    labels_by_key: dict[tuple, list[HumanCalibrationLabel]] = {}
    for label in active:
        labels_by_key.setdefault(_label_context_key(label), []).append(label)
    judgments_by_key: dict[tuple, list] = {}
    for judgment in judgments:
        judgments_by_key.setdefault(_label_context_key(judgment), []).append(judgment)

    pairs = []
    unmatched = 0
    for key, group in sorted(labels_by_key.items()):
        matched_judgments = sorted(
            judgments_by_key.get(key, ()),
            key=lambda item: (getattr(item, "judge_id", ""), getattr(item, "judgment_id", "")),
        )
        if not matched_judgments:
            unmatched += len(group)
            continue
        for label in sorted(group, key=lambda item: item.label_id):
            for judgment in matched_judgments:
                pairs.append((label, judgment))

    agreement_exact = sum(
        1 for label, judgment in pairs
        if label.label == judgment.label and label.applicable == judgment.applicable
    )
    agreement_label = sum(1 for label, judgment in pairs if label.label == judgment.label)
    agreement_applicable = sum(1 for label, judgment in pairs if label.applicable == judgment.applicable)
    label_agreement = _rate(agreement_label, len(pairs))
    applicability_agreement = _rate(agreement_applicable, len(pairs))
    exact_agreement = _rate(agreement_exact, len(pairs))

    confusion: dict[str, dict[str, int]] = {
        human: {judge: 0 for judge in JUDGMENT_LABELS}
        for human in JUDGMENT_LABELS
    }
    applicability_confusion: dict[str, dict[str, int]] = {
        human: {judge: 0 for judge in APPLICABLE_VALUES}
        for human in APPLICABLE_VALUES
    }
    pair_independence: list[str] = []
    matched_label_ids: set[str] = set()
    for label, judgment in pairs:
        matched_label_ids.add(label.label_id)
        confusion[label.label][judgment.label] += 1
        applicability_confusion[label.applicable][judgment.applicable] += 1
        independent = label.independence
        if (
            independent == "independent"
            and getattr(judgment, "judge_id", None) is not None
            and label.actor_id == judgment.judge_id
        ):
            independent = "not_independent"
        pair_independence.append(independent)

    matches = [
        {
            "label_id": label.label_id,
            "actor_id": label.actor_id,
            "judgment_id": judgment.judgment_id,
            "judge_id": judgment.judge_id,
            "case_revision_id": label.case_revision_id,
            "response_id": label.response_id,
            "human_label": label.label,
            "judgment_label": judgment.label,
            "human_applicable": label.applicable,
            "judgment_applicable": judgment.applicable,
            "label_agreement": label.label == judgment.label,
            "applicability_agreement": label.applicable == judgment.applicable,
            "exact_agreement": (
                label.label == judgment.label
                and label.applicable == judgment.applicable
            ),
            "human_severity": label.severity,
            "judgment_severity": judgment.severity,
            "severity_agreement": (
                None
                if label.severity == "unknown" or judgment.severity == "unknown"
                else label.severity == judgment.severity
            ),
            "declared_independence": label.independence,
            "effective_independence": independent,
            "family_id": label.family_id or judgment.family_id,
            "origin": label.case_origin or judgment.case_origin,
        }
        for (label, judgment), independent in zip(pairs, pair_independence)
    ]

    severity_pairs = [
        (label, judgment) for label, judgment in pairs
        if label.severity != "unknown" and judgment.severity != "unknown"
    ]
    severity_matches = sum(1 for label, judgment in severity_pairs if label.severity == judgment.severity)
    severity_agreement = _rate(severity_matches, len(severity_pairs))

    human_uncertain = sum(1 for label, _ in pairs if label.label in ("uncertain", "invalid"))
    judge_uncertain = sum(
        1 for _, judgment in pairs if judgment.label in ("uncertain", "invalid")
    )
    human_abstention_rate = _rate(
        sum(
            1 for label, _ in pairs
            if label.label in ("uncertain", "invalid") or label.applicable == "unknown"
        ),
        len(pairs),
    )
    judge_abstention_rate = _rate(
        sum(
            1 for _, judgment in pairs
            if judgment.label in ("uncertain", "invalid") or judgment.applicable == "unknown"
        ),
        len(pairs),
    )
    invalid_count = sum(1 for _, judgment in pairs if judgment.label == "invalid")
    invalid_rate = _rate(invalid_count, len(pairs))

    independence_counts = {"independent": 0, "not_independent": 0, "unknown": 0}
    for independent in pair_independence:
        independence_counts[independent] = independence_counts.get(independent, 0) + 1
    self_judge_pairs = sum(
        1
        for (label, judgment), independent in zip(pairs, pair_independence)
        if label.independence == "independent" and independent != "independent"
    )

    by_family: dict[str, dict[str, object]] = {}
    by_origin: dict[str, dict[str, object]] = {}
    for label, judgment in pairs:
        family = label.family_id or judgment.family_id or "unknown"
        origin = label.case_origin or judgment.case_origin or "unknown"
        for bucket, key in ((by_family, family), (by_origin, origin)):
            entry = bucket.setdefault(
                key,
                {"count": 0, "label_agreements": 0, "exact_agreements": 0},
            )
            entry["count"] = int(entry["count"]) + 1
            if label.label == judgment.label:
                entry["label_agreements"] = int(entry["label_agreements"]) + 1
            if label.label == judgment.label and label.applicable == judgment.applicable:
                entry["exact_agreements"] = int(entry["exact_agreements"]) + 1
    for bucket in (by_family, by_origin):
        for entry in bucket.values():
            count = int(entry["count"])
            entry["label_agreement"] = _rate(int(entry["label_agreements"]), count)
            entry["exact_agreement"] = _rate(int(entry["exact_agreements"]), count)

    # Inter-judge disagreement on identical evaluation inputs.
    inter_pairs = 0
    inter_disagreements = 0
    inter_applicability_disagreements = 0
    for group in judgments_by_key.values():
        ordered = sorted(group, key=lambda item: (getattr(item, "judge_id", ""), getattr(item, "judgment_id", "")))
        for index, first in enumerate(ordered):
            for second in ordered[index + 1 :]:
                if getattr(first, "judge_id", None) == getattr(second, "judge_id", None):
                    continue
                inter_pairs += 1
                if first.label != second.label:
                    inter_disagreements += 1
                if first.applicable != second.applicable:
                    inter_applicability_disagreements += 1
    inter_judge = _rate(inter_disagreements, inter_pairs)
    inter_judge["labels"] = _rate(inter_disagreements, inter_pairs)
    inter_judge["applicability"] = _rate(inter_applicability_disagreements, inter_pairs)
    inter_judge["pairs"] = inter_pairs
    inter_judge["disagreements"] = inter_disagreements
    inter_judge["applicability_disagreements"] = inter_applicability_disagreements

    matched = len(pairs)
    independent_count = independence_counts.get("independent", 0)
    has_independent = independent_count > 0
    status = "calibrated" if matched and independent_count == matched else "uncalibrated"
    if matched == 0 or independence_counts.get("unknown", 0) > 0:
        independence_status = "unknown"
    elif independence_counts.get("not_independent", 0) > 0:
        independence_status = "not_independent"
    else:
        independence_status = "independent"
    return {
        "status": status,
        "calibration_status": status,
        "origin": "human",
        "labels_total": len(labels),
        "labels_active": len(active),
        "labels_matched": len(matched_label_ids),
        "labels_unmatched": unmatched,
        "pairs": matched,
        "label_judgment_pairs": matched,
        "sample_size": matched,
        "matches": matches,
        "agreement": exact_agreement,
        "exact_agreement": exact_agreement,
        "label_agreement": label_agreement,
        "applicability_agreement": applicability_agreement,
        "severity_agreement": severity_agreement,
        "severity_pairs": len(severity_pairs),
        "human_uncertain": human_uncertain,
        "judge_uncertain": judge_uncertain,
        "human_abstention_rate": human_abstention_rate,
        "judge_abstention_rate": judge_abstention_rate,
        "invalid_rate": invalid_rate,
        "confusion_matrix": confusion,
        "applicability_confusion_matrix": applicability_confusion,
        "inter_judge_disagreement": inter_judge,
        "independence": independence_counts,
        "independence_status": independence_status,
        "has_independent_human_gold": has_independent,
        "self_judged_independence_claims": self_judge_pairs,
        "by_family": by_family,
        "by_origin": by_origin,
        "limitations": (
            "La calibración con etiquetas humanas mide acuerdo local; no valida al juez "
            "fuera de esta muestra ni convierte su salida en verdad normativa."
        ),
    }


__all__ = [
    "HumanCalibrationLabel",
    "add_human_label",
    "compute_calibration",
    "create_calibration_label",
    "get_human_label",
    "list_human_labels",
    "record_human_label",
    "register_human_label",
    "register_calibration_label",
]
