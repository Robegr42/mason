"""Immutable, self-contained release records.

Constructing a record does not authorize or persist a ratification. Only the
transactional governance service may do so.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Mapping

from mason.contracts.canonical import canonical_json_bytes, parse_json_object, sha256_bytes
from ..core.fields import require_hash, require_id, require_text

_SEMVER = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z')


def _version(value: str) -> None:
    match = _SEMVER.fullmatch(value) if isinstance(value, str) else None
    if not match or (match.group(4) and any(part.isdigit() and len(part) > 1 and part.startswith('0') for part in match.group(4).split('.'))):
        raise ValueError('version must be a valid semantic version')


def _canonical_object(raw: bytes, field: str) -> dict[str, object]:
    if not isinstance(raw, bytes):
        raise TypeError(f'{field} must be canonical JSON bytes')
    value = parse_json_object(raw)
    if canonical_json_bytes(value) != raw:
        raise ValueError(f'{field} must be canonical JSON')
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class RatificationRecord:
    record_id: str
    project_id: str
    draft_id: str
    actor_id: str
    actor_role: str
    timestamp_utc: str
    reason: str
    content_sha256: str
    report_sha256: str
    policy_sha256: str
    expected_revision: int

    def __post_init__(self) -> None:
        for field in ('record_id', 'project_id', 'draft_id', 'actor_id', 'actor_role'):
            require_id(getattr(self, field), field)
        require_text(self.reason, 'reason', max_length=5000)
        for field in ('content_sha256', 'report_sha256', 'policy_sha256'):
            require_hash(getattr(self, field), field)
        if type(self.expected_revision) is not int or self.expected_revision < 1:
            raise ValueError('expected_revision must be a positive integer')
        if not isinstance(self.timestamp_utc, str) or not self.timestamp_utc.endswith('Z'):
            raise ValueError('timestamp must be UTC')
        try:
            datetime.fromisoformat(self.timestamp_utc[:-1] + '+00:00')
        except ValueError as exc:
            raise ValueError('invalid UTC timestamp') from exc

    def to_dict(self) -> dict[str, object]:
        return {'record_type': 'ratification_record', 'schema_version': '1.0',
                **{field: getattr(self, field) for field in self.__dataclass_fields__}}

    @property
    def digest_sha256(self) -> str:
        return sha256_bytes(canonical_json_bytes(self.to_dict()))


@dataclass(frozen=True, slots=True, kw_only=True)
class ConstitutionRelease:
    release_id: str
    project_id: str
    version: str
    parent_release_id: str | None
    draft_id: str
    content_sha256: str
    report_sha256: str
    ratification_id: str
    snapshot_json: bytes
    changelog: str
    change_classification: str

    def __post_init__(self) -> None:
        for field in ('release_id', 'project_id', 'draft_id', 'ratification_id'):
            require_id(getattr(self, field), field)
        if self.parent_release_id is not None:
            require_id(self.parent_release_id, 'parent_release_id')
            if self.parent_release_id == self.release_id:
                raise ValueError('release cannot be its own parent')
        _version(self.version)
        for field in ('content_sha256', 'report_sha256'):
            require_hash(getattr(self, field), field)
        require_text(self.changelog, 'changelog', max_length=10000)
        if self.change_classification not in ('major', 'minor', 'patch'):
            raise ValueError('human change classification must be major, minor or patch')
        snapshot = _canonical_object(self.snapshot_json, 'snapshot_json')
        if snapshot.get('project_id') != self.project_id:
            raise ValueError('snapshot project does not match release')

    @property
    def snapshot(self) -> dict[str, object]:
        return _canonical_object(self.snapshot_json, 'snapshot_json')

    def to_dict(self) -> dict[str, object]:
        return {'record_type': 'constitution_release', 'schema_version': '1.0',
                'release_id': self.release_id, 'project_id': self.project_id, 'version': self.version,
                'parent_release_id': self.parent_release_id, 'draft_id': self.draft_id,
                'content_sha256': self.content_sha256, 'report_sha256': self.report_sha256,
                'ratification_id': self.ratification_id, 'snapshot': self.snapshot,
                'changelog': self.changelog, 'change_classification': self.change_classification}

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> ConstitutionRelease:
        fields = {'record_type', 'schema_version', 'release_id', 'project_id', 'version',
                  'parent_release_id', 'draft_id', 'content_sha256', 'report_sha256',
                  'ratification_id', 'snapshot', 'changelog', 'change_classification'}
        if type(value) is not dict or set(value) != fields or value['record_type'] != 'constitution_release' or value['schema_version'] != '1.0':
            raise ValueError('invalid release record')
        if type(value['snapshot']) is not dict:
            raise ValueError('invalid release snapshot')
        return cls(release_id=value['release_id'], project_id=value['project_id'], version=value['version'],
                   parent_release_id=value['parent_release_id'], draft_id=value['draft_id'],
                   content_sha256=value['content_sha256'], report_sha256=value['report_sha256'],
                   ratification_id=value['ratification_id'], snapshot_json=canonical_json_bytes(value['snapshot']),
                   changelog=value['changelog'], change_classification=value['change_classification'])

    @property
    def digest_sha256(self) -> str:
        return sha256_bytes(canonical_json_bytes(self.to_dict()))
