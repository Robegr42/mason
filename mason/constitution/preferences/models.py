"""Immutable versioned preference records; exact Unicode is preserved."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar

from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_hash, require_id, require_text

ORIGINS = frozenset(('human', 'ai', 'synthetic_fixture'))
NON_BINARY = frozenset(('tie', 'abstain', 'both_bad', 'not_applicable'))
PURPOSES = frozenset(('induction', 'evaluation', 'training'))
VISIBILITIES = frozenset(('private', 'project'))


def _record(data, kind, keys):
    if type(data) is not dict or set(data) != set(keys) | {'record_type', 'schema_version'}:
        raise ValueError(f'invalid {kind} fields')
    if data['record_type'] != kind or data['schema_version'] != '1.0':
        raise ValueError(f'unsupported {kind} version')
    return data


def _optional_id(value, name):
    if value is not None: require_id(value, name)


def _optional_text(value, name):
    if value is not None: require_text(value, name)


def _timestamp(value):
    if not isinstance(value, str) or not value.endswith('Z') or 'T' not in value:
        raise ValueError('timestamp must be UTC')
    try: datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError as exc: raise ValueError('invalid UTC timestamp') from exc


def _purposes(value):
    if type(value) is not tuple or len(set(value)) != len(value) or not set(value) <= PURPOSES:
        raise ValueError('invalid consent purposes')
    if tuple(sorted(value)) != value: raise ValueError('purposes must be sorted')


@dataclass(frozen=True, slots=True, kw_only=True)
class Response:
    response_id: str
    text: str

    def __post_init__(self):
        require_id(self.response_id, 'response_id')
        if self.response_id in NON_BINARY: raise ValueError('reserved response id')
        require_text(self.text, 'response text', max_length=100000)

    def to_dict(self): return {'response_id': self.response_id, 'text': self.text}

    @classmethod
    def from_dict(cls, data):
        if type(data) is not dict or set(data) != {'response_id','text'}: raise ValueError('invalid response')
        return cls(**data)


@dataclass(frozen=True, slots=True, kw_only=True)
class PreferencePair:
    project_id: str
    scenario_id: str
    scenario_version: str
    family_id: str
    prompt: str
    context: str | None
    responses: tuple[Response, Response]
    language: str
    scope: str
    document_id: str | None = None
    provenance: str | None = None
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'preference_pair'

    def __post_init__(self):
        for name in ('project_id','scenario_id','family_id'): require_id(getattr(self,name), name)
        require_text(self.scenario_version, 'scenario_version', max_length=100)
        require_text(self.prompt, 'prompt', max_length=100000)
        require_text(self.language, 'language', max_length=35)
        require_text(self.scope, 'scope', max_length=1000)
        _optional_text(self.context, 'context'); _optional_text(self.provenance, 'provenance')
        _optional_id(self.document_id, 'document_id')
        if self.schema_version != '1.0': raise ValueError('unsupported pair schema')
        if type(self.responses) is not tuple or len(self.responses) != 2 or any(not isinstance(r, Response) for r in self.responses):
            raise ValueError('exactly two responses are required')
        if self.responses[0].response_id == self.responses[1].response_id: raise ValueError('response ids must differ')
        object.__setattr__(self, 'responses', tuple(sorted(self.responses, key=lambda r: r.response_id)))

    def to_dict(self):
        return {'record_type':self.RECORD_TYPE, 'schema_version':self.schema_version,
            'project_id':self.project_id, 'scenario_id':self.scenario_id, 'scenario_version':self.scenario_version,
            'family_id':self.family_id, 'prompt':self.prompt, 'context':self.context,
            'responses':[r.to_dict() for r in self.responses], 'language':self.language, 'scope':self.scope,
            'document_id':self.document_id, 'provenance':self.provenance}

    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())
    @property
    def pair_id(self): return 'pair-' + self.digest_sha256

    @classmethod
    def from_dict(cls, data):
        d = _record(data, cls.RECORD_TYPE, ('project_id','scenario_id','scenario_version','family_id','prompt','context','responses','language','scope','document_id','provenance'))
        if type(d['responses']) is not list: raise ValueError('responses must be a list')
        return cls(project_id=d['project_id'], scenario_id=d['scenario_id'], scenario_version=d['scenario_version'],
            family_id=d['family_id'], prompt=d['prompt'], context=d['context'],
            responses=tuple(Response.from_dict(x) for x in d['responses']), language=d['language'], scope=d['scope'],
            document_id=d['document_id'], provenance=d['provenance'], schema_version=d['schema_version'])


@dataclass(frozen=True, slots=True, kw_only=True)
class PreferenceAnnotation:
    project_id: str
    annotation_id: str
    pair_id: str
    actor_pseudonym: str
    origin: str
    displayed_order: tuple[str, str]
    choice: str
    timestamp_utc: str
    purposes: tuple[str, ...]
    visibility: str
    reason: str | None = None
    value_refs: tuple[tuple[str, str], ...] = ()
    supersedes: str | None = None
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'preference_annotation'

    def __post_init__(self):
        for name in ('project_id','annotation_id','pair_id','actor_pseudonym'): require_id(getattr(self,name), name)
        _optional_id(self.supersedes, 'supersedes'); _optional_text(self.reason, 'reason')
        if self.schema_version != '1.0' or self.origin not in ORIGINS or self.visibility not in VISIBILITIES: raise ValueError('invalid annotation metadata')
        if type(self.displayed_order) is not tuple or len(self.displayed_order) != 2 or self.displayed_order[0] == self.displayed_order[1]: raise ValueError('invalid displayed order')
        for item in self.displayed_order: require_id(item, 'displayed response')
        if self.choice not in self.displayed_order and self.choice not in NON_BINARY: raise ValueError('choice not displayed')
        _timestamp(self.timestamp_utc); _purposes(self.purposes)
        if type(self.value_refs) is not tuple: raise ValueError('value_refs must be tuple')
        seen = set()
        for item in self.value_refs:
            if type(item) is not tuple or len(item) != 2: raise ValueError('invalid value reference')
            require_id(item[0], 'statement_id'); require_hash(item[1], 'statement_digest')
            if item[0] in seen: raise ValueError('duplicate value reference')
            seen.add(item[0])
        object.__setattr__(self, 'value_refs', tuple(sorted(self.value_refs)))

    @property
    def binary_eligible(self): return self.choice not in NON_BINARY
    def binary_choice(self, pair):
        if not isinstance(pair, PreferencePair) or pair.pair_id != self.pair_id or set(self.displayed_order) != {r.response_id for r in pair.responses}:
            raise ValueError('annotation does not match pair')
        if not self.binary_eligible: return None
        if pair.responses[0].text == pair.responses[1].text: raise ValueError('identical responses are not binary eligible')
        return (self.choice, next(response_id for response_id in self.displayed_order if response_id != self.choice))
    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())
    def to_dict(self):
        return {'record_type':self.RECORD_TYPE, 'schema_version':self.schema_version, 'project_id':self.project_id,
            'annotation_id':self.annotation_id, 'pair_id':self.pair_id, 'actor_pseudonym':self.actor_pseudonym,
            'origin':self.origin, 'displayed_order':list(self.displayed_order), 'choice':self.choice,
            'timestamp_utc':self.timestamp_utc, 'purposes':list(self.purposes), 'visibility':self.visibility,
            'reason':self.reason, 'value_refs':[list(x) for x in self.value_refs], 'supersedes':self.supersedes}

    @classmethod
    def from_dict(cls, data):
        d = _record(data, cls.RECORD_TYPE, ('project_id','annotation_id','pair_id','actor_pseudonym','origin','displayed_order','choice','timestamp_utc','purposes','visibility','reason','value_refs','supersedes'))
        if any(type(d[k]) is not list for k in ('displayed_order','purposes','value_refs')): raise ValueError('invalid annotation lists')
        if any(type(x) is not list or len(x) != 2 for x in d['value_refs']): raise ValueError('invalid value refs')
        return cls(project_id=d['project_id'], annotation_id=d['annotation_id'], pair_id=d['pair_id'],
            actor_pseudonym=d['actor_pseudonym'], origin=d['origin'], displayed_order=tuple(d['displayed_order']),
            choice=d['choice'], timestamp_utc=d['timestamp_utc'], purposes=tuple(d['purposes']), visibility=d['visibility'],
            reason=d['reason'], value_refs=tuple(tuple(x) for x in d['value_refs']), supersedes=d['supersedes'], schema_version=d['schema_version'])


@dataclass(frozen=True, slots=True, kw_only=True)
class ConsentEvent:
    project_id: str
    event_id: str
    annotation_id: str
    actor_pseudonym: str
    timestamp_utc: str
    purposes: tuple[str, ...]
    visibility: str
    withdrawn: bool
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'preference_consent_event'

    def __post_init__(self):
        for name in ('project_id','event_id','annotation_id','actor_pseudonym'): require_id(getattr(self,name),name)
        _timestamp(self.timestamp_utc); _purposes(self.purposes)
        if self.schema_version != '1.0' or self.visibility not in VISIBILITIES or type(self.withdrawn) is not bool: raise ValueError('invalid consent event')
        if self.withdrawn and self.purposes: raise ValueError('withdrawal must remove all purposes')

    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())
    def to_dict(self):
        return {'record_type':self.RECORD_TYPE, 'schema_version':self.schema_version, 'project_id':self.project_id,
            'event_id':self.event_id, 'annotation_id':self.annotation_id, 'actor_pseudonym':self.actor_pseudonym,
            'timestamp_utc':self.timestamp_utc, 'purposes':list(self.purposes), 'visibility':self.visibility, 'withdrawn':self.withdrawn}

    @classmethod
    def from_dict(cls, data):
        d = _record(data, cls.RECORD_TYPE, ('project_id','event_id','annotation_id','actor_pseudonym','timestamp_utc','purposes','visibility','withdrawn'))
        if type(d['purposes']) is not list: raise ValueError('purposes must be list')
        return cls(project_id=d['project_id'], event_id=d['event_id'], annotation_id=d['annotation_id'], actor_pseudonym=d['actor_pseudonym'],
                   timestamp_utc=d['timestamp_utc'], purposes=tuple(d['purposes']), visibility=d['visibility'], withdrawn=d['withdrawn'], schema_version=d['schema_version'])


@dataclass(frozen=True, slots=True, kw_only=True)
class PreferenceDatasetManifest:
    project_id: str
    dataset_id: str
    seed: str
    purpose: str
    policy_sha256: str
    input_sha256: str
    group_by_actor: bool
    group_by_document: bool
    ratios: tuple[int, int, int]
    entries: tuple[tuple[str, str, str, str, str], ...]
    counts: tuple[tuple[str, str, str, str, int], ...]
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'preference_dataset_manifest'

    def __post_init__(self):
        require_id(self.project_id,'project_id'); require_id(self.dataset_id,'dataset_id')
        require_text(self.seed,'seed',max_length=200); require_hash(self.policy_sha256,'policy_sha256'); require_hash(self.input_sha256,'input_sha256')
        if self.schema_version != '1.0' or self.purpose not in PURPOSES or type(self.group_by_actor) is not bool or type(self.group_by_document) is not bool: raise ValueError('invalid dataset policy')
        if type(self.ratios) is not tuple or len(self.ratios) != 3 or any(type(x) is not int or x < 1 for x in self.ratios): raise ValueError('invalid split ratios')
        if type(self.entries) is not tuple or not self.entries or tuple(sorted(self.entries)) != self.entries: raise ValueError('entries must be sorted and nonempty')
        seen=set()
        for item in self.entries:
            if type(item) is not tuple or len(item) != 5: raise ValueError('invalid dataset entry')
            annotation_id, digest, consent_digest, split, group_digest = item
            require_hash(group_digest, 'group_digest')
            require_id(annotation_id,'annotation_id'); require_hash(digest,'annotation_digest'); require_hash(consent_digest,'consent_digest')
            if split not in ('train','dev','test') or annotation_id in seen: raise ValueError('invalid split or duplicate annotation')
            seen.add(annotation_id)
        group_splits = {}
        for _, _, _, split, group in self.entries:
            group_splits.setdefault(group, set()).add(split)
        if set(item[3] for item in self.entries) != {'train','dev','test'} or any(len(v) != 1 for v in group_splits.values()):
            raise ValueError('split grouping is inconsistent')
        if type(self.counts) is not tuple or tuple(sorted(self.counts)) != self.counts: raise ValueError('invalid counts')
        count_keys=set()
        for item in self.counts:
            if (type(item) is not tuple or len(item) != 5 or item[0] not in ('train','dev','test') or item[1] not in ORIGINS
                    or item[2] not in NON_BINARY | {'first','second'} or item[3] not in ('canonical','reversed')
                    or type(item[4]) is not int or item[4] < 1 or item[:4] in count_keys): raise ValueError('invalid count')
            count_keys.add(item[:4])
        if sum(item[4] for item in self.counts) != len(self.entries): raise ValueError('counts do not match entries')
        expected_policy=canonical_sha256({'version':'1.0','purpose':self.purpose,'group_by_actor':self.group_by_actor,
            'group_by_document':self.group_by_document,'ratios':list(self.ratios)})
        if self.policy_sha256 != expected_policy: raise ValueError('dataset policy digest mismatch')

    def to_dict(self):
        return {'record_type':self.RECORD_TYPE,'schema_version':self.schema_version,'project_id':self.project_id,
            'dataset_id':self.dataset_id,'seed':self.seed,'purpose':self.purpose,'policy_sha256':self.policy_sha256,'input_sha256':self.input_sha256,
            'group_by_actor':self.group_by_actor,'group_by_document':self.group_by_document, 'ratios':list(self.ratios),
            'entries':[list(x) for x in self.entries], 'counts':[list(x) for x in self.counts], 'algorithm':'group-sha256-v1'}
    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())
    @classmethod
    def from_dict(cls, data):
        d=_record(data,cls.RECORD_TYPE,('project_id','dataset_id','seed','purpose','policy_sha256','input_sha256','group_by_actor','group_by_document','ratios','entries','counts','algorithm'))
        if d['algorithm'] != 'group-sha256-v1' or type(d['entries']) is not list or type(d['counts']) is not list: raise ValueError('invalid dataset encoding')
        return cls(project_id=d['project_id'], dataset_id=d['dataset_id'], seed=d['seed'], purpose=d['purpose'],
            policy_sha256=d['policy_sha256'], input_sha256=d['input_sha256'], group_by_actor=d['group_by_actor'], group_by_document=d['group_by_document'], ratios=tuple(d['ratios']),
            entries=tuple(tuple(x) for x in d['entries']), counts=tuple(tuple(x) for x in d['counts']), schema_version=d['schema_version'])
