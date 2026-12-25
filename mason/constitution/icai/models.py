"""Reviewable hypotheses with provenance restricted to sampled train votes."""
from dataclasses import dataclass
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_id, require_text


@dataclass(frozen=True, slots=True, kw_only=True)
class ICAIHypothesis:
    hypothesis_id: str
    statement: str
    scope: str
    conditions: tuple[str, ...]
    exceptions: tuple[str, ...]
    support_ids: tuple[str, ...]
    counterexample_ids: tuple[str, ...]
    uncertainty: str
    generator_run_id: str

    def __post_init__(self):
        require_id(self.hypothesis_id, 'hypothesis_id')
        require_id(self.generator_run_id, 'generator_run_id')
        for name in ('statement', 'scope', 'uncertainty'):
            require_text(getattr(self, name), name, max_length=4000)
        for name in ('conditions', 'exceptions', 'support_ids', 'counterexample_ids'):
            items = getattr(self, name)
            if type(items) is not tuple or len(items) > 20 or len(set(items)) != len(items):
                raise ValueError(f'invalid {name}')
            for item in items:
                if name.endswith('_ids'):
                    require_id(item, name)
                else:
                    require_text(item, name, max_length=1000)
        if not self.support_ids or set(self.support_ids) & set(self.counterexample_ids):
            raise ValueError('support is required and cannot also be a counterexample')

    def to_dict(self):
        return {'hypothesis_id': self.hypothesis_id, 'statement': self.statement,
                'scope': self.scope, 'conditions': list(self.conditions),
                'exceptions': list(self.exceptions), 'support_ids': list(self.support_ids),
                'counterexample_ids': list(self.counterexample_ids),
                'uncertainty': self.uncertainty, 'generator_run_id': self.generator_run_id}

    @property
    def digest_sha256(self):
        return canonical_sha256(self.to_dict())


def validate_train_references(hypothesis, sampled):
    allowed = {annotation.annotation_id for _, annotation in sampled if annotation.binary_eligible}
    if not set(hypothesis.support_ids + hypothesis.counterexample_ids) <= allowed:
        raise ValueError('hypothesis references unavailable or non-binary train feedback')


@dataclass(frozen=True, slots=True)
class ICAIExperiment:
    """Immutable canonical envelope for an experiment frozen before test."""
    canonical: bytes

    def __post_init__(self):
        from mason.contracts.canonical import canonical_json_bytes, parse_json_object
        if type(self.canonical) is not bytes:
            raise ValueError('canonical experiment must be bytes')
        data = parse_json_object(self.canonical)
        keys = {'record_type', 'schema_version', 'project_id', 'experiment_id', 'dataset_id',
                'manifest_digest', 'actor_id', 'generator_run_id', 'experiment_run_id',
                'predictor', 'baseline', 'generator', 'train_support', 'selection_algorithm',
                'max_selected', 'clusters', 'selected_ids', 'dev_baseline', 'warning'}
        if set(data) != keys or data['record_type'] != 'icai_experiment' or data['schema_version'] != '1.0':
            raise ValueError('invalid experiment fields')
        for key in ('project_id', 'experiment_id', 'dataset_id', 'actor_id', 'generator_run_id', 'experiment_run_id'):
            require_id(data[key], key)
        if type(data['clusters']) is not list or type(data['selected_ids']) is not list:
            raise ValueError('invalid experiment selection')
        ids = [member['hypothesis_id'] for group in data['clusters'] for member in group['members']]
        if len(ids) != len(set(ids)) or len(data['selected_ids']) != len(set(data['selected_ids'])) or not set(data['selected_ids']) <= set(ids):
            raise ValueError('invalid selected hypotheses')
        if canonical_json_bytes(data) != self.canonical:
            raise ValueError('experiment must be canonical')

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
