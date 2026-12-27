"""Alineación humana propuesta entre casos de releases distintas."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import ClassVar
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_hash, require_id, require_text
from ..persistence.errors import PersistenceError
from .repository import _load, _save, validate_current
from .review import require_approved


@dataclass(frozen=True, slots=True, kw_only=True)
class CaseAlignment:
    project_id: str
    alignment_id: str
    author_id: str
    left_dataset_id: str
    left_dataset_digest: str
    left_case_id: str
    left_case_digest: str
    left_rubric_digest: str
    right_dataset_id: str
    right_dataset_digest: str
    right_case_id: str
    right_case_digest: str
    right_rubric_digest: str
    rationale: str
    visibility: str = 'project'
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'case_alignment'

    def __post_init__(self):
        for name in ('project_id', 'alignment_id', 'author_id', 'left_dataset_id', 'right_dataset_id', 'left_case_id', 'right_case_id'):
            require_id(getattr(self, name), name)
        for name in ('left_dataset_digest', 'right_dataset_digest', 'left_case_digest', 'left_rubric_digest', 'right_case_digest', 'right_rubric_digest'):
            require_hash(getattr(self, name), name)
        require_text(self.rationale, 'rationale', max_length=5000)
        if self.left_case_id == self.right_case_id or self.visibility != 'project' or self.schema_version != '1.0':
            raise ValueError('alignment requires distinct cases and project visibility')

    def to_dict(self):
        return {'record_type': self.RECORD_TYPE, **{name: getattr(self, name) for name in self.__dataclass_fields__ if name != 'RECORD_TYPE'}}

    @classmethod
    def from_dict(cls, data):
        fields = {'record_type', 'project_id', 'alignment_id', 'author_id', 'left_case_id', 'left_case_digest',
                  'left_rubric_digest', 'left_dataset_id', 'left_dataset_digest', 'right_dataset_id', 'right_dataset_digest', 'right_case_id', 'right_case_digest', 'right_rubric_digest', 'rationale',
                  'visibility', 'schema_version'}
        if type(data) is not dict or set(data) != fields or data['record_type'] != cls.RECORD_TYPE:
            raise ValueError('invalid case alignment')
        return cls(**{key: value for key, value in data.items() if key != 'record_type'})

    @property
    def digest_sha256(self):
        return canonical_sha256(self.to_dict())


def validate_alignment(store, connection, item):
    cases = []
    for side in ('left', 'right'):
        dataset = _load(connection, item.project_id, getattr(item, side + '_dataset_id'), 'eval_dataset')
        if dataset['policy_digest'] != store._gov_policy(connection, item.project_id).digest_sha256:
            raise PersistenceError('STALE_REVISION', 'dataset policy is no longer current')
        if canonical_sha256(dataset) != getattr(item, side + '_dataset_digest'):
            raise PersistenceError('REFERENCE_MISMATCH', 'dataset digest differs')
        entry = next((entry for entry in dataset['entries'] if entry['revision_id'] == getattr(item, side + '_case_id')), None)
        if entry is None or entry['split'] != 'dev':
            raise PersistenceError('SPLIT_ACCESS_DENIED', 'alignment proposals currently use dev only')
        case = _load(connection, item.project_id, getattr(item, side + '_case_id'), 'test_case_revision')
        if dataset['release_id'] != case.release_id or dataset['release_digest'] != case.release_digest:
            raise PersistenceError('REFERENCE_MISMATCH', 'dataset release differs')
        if entry['case_digest'] != case.digest_sha256 or entry['rubric_digest'] != case.rubric_digest:
            raise PersistenceError('REFERENCE_MISMATCH', 'dataset case or rubric digest differs')
        if case.digest_sha256 != getattr(item, side + '_case_digest') or case.rubric_digest != getattr(item, side + '_rubric_digest'):
            raise PersistenceError('REFERENCE_MISMATCH', 'case or rubric digest differs')
        validate_current(store, connection, case)
        rubric = _load(connection, item.project_id, case.rubric_id, 'case_rubric')
        if rubric.digest_sha256 != case.rubric_digest:
            raise PersistenceError('REFERENCE_MISMATCH', 'rubric digest differs')
        validate_current(store, connection, rubric)
        require_approved(store, connection, item.project_id, case.revision_id, case.digest_sha256, 'eval_case')
        require_approved(store, connection, item.project_id, rubric.rubric_id, rubric.digest_sha256, 'eval_rubric')
        if not case.evaluation_consent or not rubric.evaluation_consent or case.visibility != 'project' or rubric.visibility != 'project':
            raise PersistenceError('GOVERNANCE_DENIED', 'cases and rubrics must be visible and consent to evaluation')
        cases.append(case)
    if cases[0].release_digest == cases[1].release_digest:
        raise PersistenceError('REFERENCE_MISMATCH', 'alignment must span distinct releases')


def register_alignment(store, item: CaseAlignment, *, expected_revision: int):
    if not isinstance(item, CaseAlignment):
        raise ValueError('expected CaseAlignment')
    with store._transaction() as connection:
        row = store._require_project_row(connection, item.project_id)
        store._validate_expected(connection, row, expected_revision, None)
        if not store._gov_policy(connection, item.project_id).permits(item.author_id, 'submit_evaluation', 'case_alignment'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot submit case alignment')
        validate_alignment(store, connection, item)
        try:
            _save(connection, item.project_id, item.alignment_id, item.RECORD_TYPE, item.to_dict())
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'case alignment already exists') from exc
        store._gov_bump(connection, row)
    return item


def get_alignment(store, *, project_id, alignment_id, actor_id):
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        if not store._gov_policy(connection, project_id).permits(actor_id, 'read_evaluation', 'eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read case alignment')
        return _load(connection, project_id, alignment_id, CaseAlignment.RECORD_TYPE)
