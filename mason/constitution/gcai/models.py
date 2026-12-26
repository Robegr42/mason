"""Reviewable GCAI hypotheses; generated wording is explicitly editorial."""
from dataclasses import dataclass
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_id, require_text, require_hash


@dataclass(frozen=True, slots=True, kw_only=True)
class GCAIHypothesis:
    hypothesis_id: str
    run_id: str
    channel: str
    statement: str
    scope: str
    conditions: tuple[str, ...]
    exceptions: tuple[str, ...]
    support: tuple[tuple[str, str, str], ...]
    counterexamples: tuple[tuple[str, str, str], ...]
    uncertainty: str
    editorial_attribution: str

    def __post_init__(self):
        require_id(self.hypothesis_id, 'hypothesis_id')
        require_id(self.run_id, 'run_id')
        if self.editorial_attribution != 'generated':
            raise ValueError('generated wording requires editorial attribution')
        if self.channel not in ('contextual', 'general'):
            raise ValueError('invalid hypothesis channel')
        for field in ('statement', 'scope', 'uncertainty', 'editorial_attribution'):
            require_text(getattr(self, field), field, max_length=4000)
        for field in ('conditions', 'exceptions'):
            items = getattr(self, field)
            if type(items) is not tuple or len(items) > 20:
                raise ValueError('invalid conditions or exceptions')
            for item in items:
                require_text(item, field, max_length=1000)
        for field in ('support', 'counterexamples'):
            items = getattr(self, field)
            if type(items) is not tuple or len(items) > 20:
                raise ValueError('invalid provenance')
            for item in items:
                if type(item) is not tuple or len(item) != 3:
                    raise ValueError('invalid provenance tuple')
                require_id(item[0], 'source_id')
                require_hash(item[1], 'source_digest')
                require_hash(item[2], 'content_digest')
            if len({x[0] for x in items}) != len(items):
                raise ValueError('duplicate provenance')
        if not self.support or set(x[0] for x in self.support) & set(x[0] for x in self.counterexamples):
            raise ValueError('support required and disjoint from counterexamples')

    def to_dict(self):
        return {'record_type': 'gcai_hypothesis', 'schema_version': '1.0',
                'hypothesis_id': self.hypothesis_id, 'run_id': self.run_id, 'channel': self.channel,
                'statement': self.statement, 'scope': self.scope, 'conditions': list(self.conditions),
                'exceptions': list(self.exceptions), 'support': [list(x) for x in self.support],
                'counterexamples': [list(x) for x in self.counterexamples],
                'uncertainty': self.uncertainty, 'editorial_attribution': self.editorial_attribution}

    @property
    def digest_sha256(self):
        return canonical_sha256(self.to_dict())


@dataclass(frozen=True, slots=True)
class GCAIInputManifest:
    canonical: bytes

    def __post_init__(self):
        from mason.contracts.canonical import canonical_json_bytes, parse_json_object
        if type(self.canonical) is not bytes:
            raise ValueError('manifest requires canonical bytes')
        value = parse_json_object(self.canonical)
        keys = {'record_type','schema_version','project_id','artifact_id','dataset_id','dataset_digest',
                'actor_id','seed','grouping','reasons','excluded','statements'}
        if set(value) != keys or value['record_type'] != 'gcai_input_manifest' or value['schema_version'] != '1.0':
            raise ValueError('invalid GCAI manifest')
        for key in ('project_id','artifact_id','dataset_id','actor_id'):
            require_id(value[key], key)
        require_hash(value['dataset_digest'], 'dataset_digest')
        if type(value['reasons']) is not list or type(value['statements']) is not list or canonical_json_bytes(value) != self.canonical:
            raise ValueError('invalid GCAI manifest encoding')

    @classmethod
    def from_dict(cls, data):
        from mason.contracts.canonical import canonical_json_bytes
        return cls(canonical_json_bytes(data))

    def to_dict(self):
        from mason.contracts.canonical import parse_json_object
        return parse_json_object(self.canonical)

    @property
    def digest_sha256(self):
        from mason.contracts.canonical import sha256_bytes
        return sha256_bytes(self.canonical)


@dataclass(frozen=True, slots=True)
class GCAIComparisonProtocol:
    canonical: bytes

    def __post_init__(self):
        from mason.contracts.canonical import canonical_json_bytes, parse_json_object
        if type(self.canonical) is not bytes:
            raise ValueError('protocol requires canonical bytes')
        value = parse_json_object(self.canonical)
        if (value.get('record_type') != 'gcai_comparison_protocol' or value.get('schema_version') != '1.0' or
                value.get('comparison_type') not in ('end_to_end','exploratory') or
                type(value.get('arms')) is not dict or set(value['arms']) != {'icai','contextual','general'} or
                canonical_json_bytes(value) != self.canonical):
            raise ValueError('invalid GCAI protocol')
        for key in ('project_id','artifact_id','dataset_id','actor_id','input_id','icai_experiment_id'):
            require_id(value[key], key)
        for key in ('dataset_digest','input_digest','icai_digest'):
            require_hash(value[key], key)

    @classmethod
    def from_dict(cls, data):
        from mason.contracts.canonical import canonical_json_bytes
        return cls(canonical_json_bytes(data))

    def to_dict(self):
        from mason.contracts.canonical import parse_json_object
        return parse_json_object(self.canonical)

    @property
    def digest_sha256(self):
        from mason.contracts.canonical import sha256_bytes
        return sha256_bytes(self.canonical)
