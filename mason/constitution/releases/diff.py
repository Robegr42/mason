"""Deterministic structural comparison; it does not infer compatibility."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from mason.contracts.canonical import canonical_json_bytes, parse_json_object


@dataclass(frozen=True, slots=True)
class DiffChange:
    category: str
    identifier: str
    kind: str
    fields: tuple[str, ...]
    before_json: bytes | None
    after_json: bytes | None

    def to_dict(self) -> dict[str, object]:
        return {'category': self.category, 'identifier': self.identifier, 'kind': self.kind,
                'fields': list(self.fields),
                'before': parse_json_object(self.before_json) if self.before_json is not None else None,
                'after': parse_json_object(self.after_json) if self.after_json is not None else None}


@dataclass(frozen=True, slots=True)
class StructuralDiff:
    changes: tuple[DiffChange, ...]
    limitations: tuple[str, ...] = (
        'Structural changes can affect evaluations and datasets; semantic compatibility is not inferred.',
    )

    def to_dict(self) -> dict[str, object]:
        return {'record_type': 'structural_release_diff', 'schema_version': '1.0',
                'changes': [item.to_dict() for item in self.changes], 'limitations': list(self.limitations)}

    def to_bytes(self) -> bytes:
        return canonical_json_bytes(self.to_dict())


def _index(items: object, key: str | tuple[str, ...], category: str) -> dict[str, dict[str, object]]:
    if not isinstance(items, (list, tuple)):
        raise ValueError(f'{category} must be a sequence')
    fields = (key,) if isinstance(key, str) else key
    result: dict[str, dict[str, object]] = {}
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError(f'{category} entries must be mappings')
        parts = tuple(item.get(field) for field in fields)
        if any(not isinstance(part, str) or not part for part in parts):
            raise ValueError(f'{category} entry requires {key}')
        identifier = parts[0] if len(parts) == 1 else canonical_json_bytes(parts).decode('utf-8')
        if identifier in result:
            raise ValueError(f'duplicate {category} identifier {identifier!r}')
        # Round-trip through canonical JSON to detach from mutable caller data.
        result[identifier] = parse_json_object(canonical_json_bytes(dict(item)))
    return result


def compare_snapshots(before: Mapping[str, object], after: Mapping[str, object]) -> StructuralDiff:
    """Compare frozen projections by stable IDs; an absent group is empty.

    Each projection contains revisions (keyed by principle_id), relations,
    sources and cases. Items are JSON-compatible mappings. The caller must
    supply snapshots from the same project; this function does not authorize
    or ratify their contents.
    """
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        raise TypeError('snapshots must be mappings')
    project_id = before.get('project_id')
    if not isinstance(project_id, str) or not project_id or project_id != after.get('project_id'):
        raise ValueError('snapshots must belong to the same project')
    changes: list[DiffChange] = []
    for category, key in (('revisions', 'principle_id'), ('relations', 'relation_id'),
                          ('sources', ('source_id', 'source_revision')), ('cases', 'case_id')):
        left = _index(before.get(category, ()), key, category)
        right = _index(after.get(category, ()), key, category)
        for identifier in sorted(left.keys() | right.keys()):
            old, new = left.get(identifier), right.get(identifier)
            if old == new:
                continue
            kind = 'added' if old is None else 'removed' if new is None else 'changed'
            fields = tuple(sorted(set(old or {}) | set(new or {}))) if old is None or new is None else tuple(
                sorted(field for field in old.keys() | new.keys() if old.get(field) != new.get(field) or (field in old) != (field in new)))
            changes.append(DiffChange(category, identifier, kind, fields,
                                      canonical_json_bytes(old) if old is not None else None,
                                      canonical_json_bytes(new) if new is not None else None))
    return StructuralDiff(tuple(changes))
