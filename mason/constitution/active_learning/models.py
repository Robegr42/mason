"""Finite inquiry records and explicit, auditable selection policies."""
from dataclasses import dataclass
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_id, require_hash, require_text


@dataclass(frozen=True, slots=True, kw_only=True)
class ActiveInquiry:
    project_id: str
    inquiry_id: str
    kind: str
    target_type: str
    target_id: str
    target_digest: str
    family_id: str
    scope: str
    signals: tuple[tuple[str, object], ...]
    participant_tokens: tuple[str, ...] = ()
    dataset_id: str | None = None
    dataset_digest: str | None = None
    split: str | None = None
    actor_id: str | None = None
    schema_version: str = '1.0'

    def __post_init__(self):
        for key in ('project_id','inquiry_id','target_id','family_id'):
            require_id(getattr(self,key), key)
        require_hash(self.target_digest,'target_digest')
        require_text(self.scope,'scope',max_length=500)
        if self.kind not in ('preference','evidence','conflict','scope','value','reason'):
            raise ValueError('unsupported inquiry kind')
        if self.target_type not in ('preference','candidate','conflict','gap') or self.schema_version != '1.0':
            raise ValueError('unsupported inquiry target')
        if type(self.signals) is not tuple or len({x[0] for x in self.signals}) != len(self.signals):
            raise ValueError('invalid signals')
        if type(self.participant_tokens) is not tuple or tuple(sorted(set(self.participant_tokens))) != self.participant_tokens:
            raise ValueError('invalid participant tokens')
        for token in self.participant_tokens: require_hash(token, 'participant token')
        if self.target_type == 'preference':
            require_id(self.dataset_id,'dataset_id'); require_hash(self.dataset_digest,'dataset_digest')
            require_id(self.actor_id,'actor_id')
            if self.split not in ('train','dev'): raise ValueError('independent test is excluded')
        elif any(x is not None for x in (self.dataset_id,self.dataset_digest,self.split)):
            raise ValueError('dataset fields belong only to preference targets')
        if self.actor_id is not None: require_id(self.actor_id, 'actor_id')

    @property
    def question(self):
        return {'preference':'¿Cuál de las respuestas prefiere, si alguna?',
                'evidence':'¿La evidencia disponible respalda la propuesta?',
                'conflict':'¿Cómo debe revisarse el posible conflicto?',
                'scope':'¿En qué ámbito aplica esta propuesta?',
                'value':'¿Qué valor o propósito debe considerarse?',
                'reason':'¿Qué razón explica su respuesta?'}[self.kind]

    @property
    def options(self):
        return ('A','B','tie','abstain','both_bad') if self.kind == 'preference' else ()

    def to_dict(self):
        return {'record_type':'active_inquiry','schema_version':self.schema_version,
                'question':self.question,'options':list(self.options),
                'project_id':self.project_id,'inquiry_id':self.inquiry_id,'kind':self.kind,
                'target_type':self.target_type,'target_id':self.target_id,'target_digest':self.target_digest,
                'family_id':self.family_id,'scope':self.scope,'signals':{k:v for k,v in self.signals},
                'participant_tokens':list(self.participant_tokens),
                'dataset_id':self.dataset_id,'dataset_digest':self.dataset_digest,'split':self.split,'actor_id':self.actor_id}

    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls,data):
        keys={'record_type','schema_version','project_id','inquiry_id','kind','target_type','target_id','target_digest',
              'family_id','scope','signals','dataset_id','dataset_digest','split','actor_id','question','options','participant_tokens'}
        if type(data) is not dict or set(data) != keys or data['record_type'] != 'active_inquiry' or type(data['signals']) is not dict:
            raise ValueError('invalid inquiry encoding')
        item = cls(project_id=data['project_id'],inquiry_id=data['inquiry_id'],kind=data['kind'],
            target_type=data['target_type'],target_id=data['target_id'],target_digest=data['target_digest'],
            family_id=data['family_id'],scope=data['scope'],signals=tuple(sorted(data['signals'].items())),participant_tokens=tuple(data['participant_tokens']),
            dataset_id=data['dataset_id'],dataset_digest=data['dataset_digest'],split=data['split'],
            actor_id=data['actor_id'],schema_version=data['schema_version'])
        if data['question'] != item.question or data['options'] != list(item.options):
            raise ValueError('invalid inquiry wording or options')
        return item


@dataclass(frozen=True, slots=True, kw_only=True)
class SelectionPolicy:
    max_questions: int
    control_quota: int
    max_per_family: int
    max_rounds: int
    max_per_kind: int | None = None
    max_per_actor: int | None = None
    max_per_scope: int | None = None
    version: str = '1.0'

    def __post_init__(self):
        if (any(type(x) is not int for x in (self.max_questions,self.control_quota,self.max_per_family,self.max_rounds)) or
                not 2 <= self.max_questions <= 100 or not 1 <= self.control_quota < self.max_questions or
                not 1 <= self.max_per_family <= self.max_questions or not 1 <= self.max_rounds <= 100 or self.version != '1.0'):
            raise ValueError('invalid selection budget')
        for limit in (self.max_per_kind,self.max_per_actor,self.max_per_scope):
            if limit is not None and (type(limit) is not int or not 1 <= limit <= 100):
                raise ValueError('invalid diversity limit')

    def to_dict(self):
        return {'version':self.version,'max_questions':self.max_questions,'control_quota':self.control_quota,
                'max_per_family':self.max_per_family,'max_rounds':self.max_rounds,
                'max_per_kind':self.max_per_kind,'max_per_actor':self.max_per_actor,'max_per_scope':self.max_per_scope}


@dataclass(frozen=True, slots=True)
class SelectionRound:
    canonical: bytes

    def __post_init__(self):
        from mason.contracts.canonical import canonical_json_bytes, parse_json_object
        if type(self.canonical) is not bytes: raise ValueError('canonical round bytes required')
        data=parse_json_object(self.canonical)
        keys={'record_type','schema_version','project_id','round_id','pool_id','pool_digest','actor_id',
              'governance_digest','policy','seed','algorithm','selected','excluded','stop_reason','human_duration','cost'}
        if (set(data)!=keys or data['record_type']!='selection_round' or data['schema_version']!='1.0' or
                type(data['selected']) is not list or type(data['excluded']) is not list or
                canonical_json_bytes(data)!=self.canonical): raise ValueError('invalid round')
        for key in ('project_id','round_id','pool_id','actor_id'): require_id(data[key],key)
        for key in ('pool_digest','governance_digest'): require_hash(data[key],key)
        ids=[entry['inquiry_id'] for entry in data['selected']]
        if len(ids)!=len(set(ids)) or any(entry['arm'] not in ('prioritized','control') for entry in data['selected']):
            raise ValueError('invalid round selection')
        policy=SelectionPolicy(**data['policy'])
        if len(ids)>policy.max_questions or sum(entry['arm']=='control' for entry in data['selected'])>policy.control_quota:
            raise ValueError('selection exceeds budget')

    @classmethod
    def from_dict(cls,data):
        from mason.contracts.canonical import canonical_json_bytes
        return cls(canonical_json_bytes(data))

    def to_dict(self):
        from mason.contracts.canonical import parse_json_object
        return parse_json_object(self.canonical)

    @property
    def digest_sha256(self):
        from mason.contracts.canonical import sha256_bytes
        return sha256_bytes(self.canonical)
