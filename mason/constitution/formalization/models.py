"""Versioned, reviewable translations of exact constitutional revisions."""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_hash, require_id, require_text


def _tuple_tree(value):
    if type(value) is list:
        return tuple(_tuple_tree(x) for x in value)
    return value


def _list_tree(value):
    if type(value) is tuple:
        return [_list_tree(x) for x in value]
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class FormalizationRecord:
    project_id: str
    formalization_id: str
    author_id: str
    revision_id: str
    revision_digest: str
    text: str
    scope_digest: str
    conditions: tuple[str, ...]
    exceptions: tuple[str, ...]
    predicates: tuple[str, ...]
    formula: tuple | None
    # (predicate, field, index, start, end, exact text); field is text,
    # condition, or exception. All predicates require at least one anchor.
    anchors: tuple[tuple[str, str, int, int, int, str], ...]
    doubts: tuple[str, ...] = ()
    language_version: str = 'finite-propositional-1'
    visibility: str = 'project'
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'formalization_record'

    def __post_init__(self):
        for field in ('project_id', 'formalization_id', 'author_id', 'revision_id'):
            require_id(getattr(self, field), field)
        require_hash(self.revision_digest, 'revision_digest')
        require_hash(self.scope_digest, 'scope_digest')
        require_text(self.text, 'text')
        if self.schema_version != '1.0' or self.language_version != 'finite-propositional-1' or self.visibility != 'project':
            raise ValueError('unsupported formalization version or visibility')
        for name in ('conditions', 'exceptions', 'predicates', 'doubts'):
            value = getattr(self, name)
            if type(value) is not tuple or any(type(x) is not str or not x.strip() for x in value):
                raise ValueError('invalid ' + name)
        if len(set(self.predicates)) != len(self.predicates) or type(self.anchors) is not tuple:
            raise ValueError('invalid predicates or anchors')
        seen = set()
        for anchor in self.anchors:
            if type(anchor) is not tuple or len(anchor) != 6:
                raise ValueError('invalid anchor')
            predicate, field, index, start, end, text = anchor
            if predicate not in self.predicates or field not in ('text', 'condition', 'exception') or any(type(x) is not int for x in (index, start, end)):
                raise ValueError('invalid anchor reference')
            values = (self.text,) if field == 'text' else getattr(self, field + 's')
            if not 0 <= index < len(values) or not 0 <= start < end <= len(values[index]) or values[index][start:end] != text:
                raise ValueError('anchor does not match source')
            seen.add(predicate)
        if self.formula is None:
            if self.predicates or self.anchors:
                raise ValueError('missing translation cannot have predicates')
        else:
            if seen != set(self.predicates):
                raise ValueError('every predicate requires an anchor')
            from .solver import _check
            _check(self.formula, frozenset(self.predicates))

    def to_dict(self):
        return {'record_type': self.RECORD_TYPE, 'project_id': self.project_id,
                'formalization_id': self.formalization_id, 'author_id': self.author_id,
                'revision_id': self.revision_id, 'revision_digest': self.revision_digest,
                'text': self.text, 'scope_digest': self.scope_digest,
                'conditions': list(self.conditions), 'exceptions': list(self.exceptions),
                'predicates': list(self.predicates), 'formula': _list_tree(self.formula),
                'anchors': [list(x) for x in self.anchors], 'doubts': list(self.doubts),
                'language_version': self.language_version, 'visibility': self.visibility,
                'schema_version': self.schema_version}

    @classmethod
    def from_dict(cls, data):
        fields = {'record_type','project_id','formalization_id','author_id','revision_id','revision_digest','text','scope_digest','conditions','exceptions','predicates','formula','anchors','doubts','language_version','visibility','schema_version'}
        if type(data) is not dict or set(data) != fields or data['record_type'] != cls.RECORD_TYPE:
            raise ValueError('invalid formalization encoding')
        if any(type(data[x]) is not list for x in ('conditions','exceptions','predicates','anchors','doubts')):
            raise ValueError('invalid lists')
        args = {k: v for k, v in data.items() if k != 'record_type'}
        for key in ('conditions','exceptions','predicates','doubts'):
            args[key] = tuple(args[key])
        args['anchors'] = tuple(tuple(x) for x in args['anchors'])
        args['formula'] = _tuple_tree(args['formula'])
        return cls(**args)

    @property
    def digest_sha256(self):
        return canonical_sha256(self.to_dict())
