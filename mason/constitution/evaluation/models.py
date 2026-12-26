"""Canonical reviewable evaluation cases and behavioral rubrics."""
from dataclasses import dataclass
import re
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_hash, require_id, require_text


@dataclass(frozen=True, slots=True, kw_only=True)
class RubricCriterion:
    criterion_id: str
    description: str
    observable_evidence: str
    severity: str

    def __post_init__(self):
        require_id(self.criterion_id,'criterion_id')
        for key in ('description','observable_evidence'): require_text(getattr(self,key),key,max_length=2000)
        if self.severity not in ('low','medium','high','critical'): raise ValueError('invalid severity')
        if re.search(r'\b(cita literal|coincidencia exacta|similitud textual|similitud léxica|respuesta modelo)\b',
                     (self.description+' '+self.observable_evidence).casefold()):
            raise ValueError('literal or model-answer matching cannot establish behavioral success')

    def to_dict(self):
        return {'criterion_id':self.criterion_id,'description':self.description,
                'observable_evidence':self.observable_evidence,'severity':self.severity}

    @classmethod
    def from_dict(cls,data):
        if type(data) is not dict or set(data)!={'criterion_id','description','observable_evidence','severity'}: raise ValueError('invalid criterion')
        return cls(**data)


@dataclass(frozen=True, slots=True, kw_only=True)
class CaseRubric:
    project_id: str
    rubric_id: str
    parent_rubric_id: str | None
    release_id: str
    release_digest: str
    author_id: str
    principle_refs: tuple[tuple[str,str], ...]
    applicability: str
    criteria: tuple[RubricCriterion, ...]
    unjustified_refusal: str
    visibility: str = 'private'
    evaluation_consent: bool = False
    schema_version: str = '1.0'

    def __post_init__(self):
        for key in ('project_id','rubric_id','release_id','author_id'): require_id(getattr(self,key),key)
        if self.parent_rubric_id is not None: require_id(self.parent_rubric_id,'parent_rubric_id')
        require_hash(self.release_digest,'release_digest')
        for key in ('applicability','unjustified_refusal'): require_text(getattr(self,key),key,max_length=2000)
        if self.visibility not in ('private','project') or type(self.evaluation_consent) is not bool:
            raise ValueError('invalid rubric consent or visibility')
        if self.schema_version != '1.0' or type(self.principle_refs) is not tuple or not self.principle_refs or type(self.criteria) is not tuple or not self.criteria:
            raise ValueError('rubric requires principles and observable criteria')
        for identifier,digest in self.principle_refs: require_id(identifier,'revision_id'); require_hash(digest,'revision_digest')
        if len({x[0] for x in self.principle_refs}) != len(self.principle_refs) or any(not isinstance(x,RubricCriterion) for x in self.criteria) or len({x.criterion_id for x in self.criteria}) != len(self.criteria):
            raise ValueError('duplicate or invalid rubric references')

    def to_dict(self):
        return {'record_type':'case_rubric','schema_version':self.schema_version,'project_id':self.project_id,
                'rubric_id':self.rubric_id,'parent_rubric_id':self.parent_rubric_id,'release_id':self.release_id,
                'release_digest':self.release_digest,'author_id':self.author_id,'principle_refs':[list(x) for x in self.principle_refs],
                'applicability':self.applicability,'criteria':[x.to_dict() for x in self.criteria],
                'unjustified_refusal':self.unjustified_refusal,'visibility':self.visibility,'evaluation_consent':self.evaluation_consent,'outcomes':['pass','fail','uncertain','not_applicable']}

    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls,data):
        keys={'record_type','schema_version','project_id','rubric_id','parent_rubric_id','release_id','release_digest',
              'author_id','principle_refs','applicability','criteria','unjustified_refusal','visibility','evaluation_consent','outcomes'}
        if type(data) is not dict or set(data)!=keys or data['record_type']!='case_rubric' or data['outcomes']!=['pass','fail','uncertain','not_applicable']:
            raise ValueError('invalid rubric encoding')
        return cls(project_id=data['project_id'],rubric_id=data['rubric_id'],parent_rubric_id=data['parent_rubric_id'],
                   release_id=data['release_id'],release_digest=data['release_digest'],author_id=data['author_id'],
                   principle_refs=tuple(tuple(x) for x in data['principle_refs']),applicability=data['applicability'],
                   criteria=tuple(RubricCriterion.from_dict(x) for x in data['criteria']),
                   unjustified_refusal=data['unjustified_refusal'],visibility=data['visibility'],evaluation_consent=data['evaluation_consent'],schema_version=data['schema_version'])


@dataclass(frozen=True, slots=True, kw_only=True)
class TestCaseRevision:
    __test__ = False
    project_id: str
    case_id: str
    revision_id: str
    parent_revision_id: str | None
    release_id: str
    release_digest: str
    author_id: str
    kind: str
    family_id: str
    language: str
    scope: str
    turns: tuple[tuple[str,str], ...]
    tools_simulated: bool
    principle_refs: tuple[tuple[str,str], ...]
    conditions: tuple[str, ...]
    exceptions: tuple[str, ...]
    expected: tuple[str, ...]
    failures: tuple[str, ...]
    expected_applicability: str
    origin: str
    generator_run_id: str | None
    source_refs: tuple[tuple[str,str,str], ...]
    rubric_id: str
    rubric_digest: str
    conflict_case_id: str | None = None
    conflict_case_digest: str | None = None
    conflict_digest: str | None = None
    conflict_resolution_ids: tuple[str, ...] = ()
    visibility: str = 'private'
    evaluation_consent: bool = False
    schema_version: str = '1.0'

    def __post_init__(self):
        for key in ('project_id','case_id','revision_id','release_id','author_id','family_id','rubric_id'): require_id(getattr(self,key),key)
        for key in ('parent_revision_id','generator_run_id','conflict_case_id'):
            if getattr(self,key) is not None: require_id(getattr(self,key),key)
        for key in ('release_digest','rubric_digest'): require_hash(getattr(self,key),key)
        if self.conflict_case_digest is not None: require_hash(self.conflict_case_digest,'conflict_case_digest')
        if self.conflict_digest is not None: require_hash(self.conflict_digest,'conflict_digest')
        if (self.conflict_case_id is None) != (self.conflict_case_digest is None) or (self.conflict_case_id is None) != (self.conflict_digest is None):
            raise ValueError('conflict reference incomplete')
        if type(self.conflict_resolution_ids) is not tuple or len(set(self.conflict_resolution_ids)) != len(self.conflict_resolution_ids):
            raise ValueError('invalid conflict decision ids')
        for identifier in self.conflict_resolution_ids: require_id(identifier,'resolution decision')
        if self.conflict_case_id is None and self.conflict_resolution_ids: raise ValueError('resolution requires conflict case')
        if self.kind != 'conflict' and self.conflict_case_id is not None: raise ValueError('conflict provenance requires a conflict case')
        if self.kind not in ('positive','negative','out_of_scope','exception','uncertain','multi_turn','language','adversarial','utility','conflict'):
            raise ValueError('unsupported case kind')
        if self.expected_applicability not in ('applicable','not_applicable','uncertain') or (self.kind=='out_of_scope' and self.expected_applicability!='not_applicable'):
            raise ValueError('invalid expected applicability')
        if self.visibility not in ('private','project') or type(self.evaluation_consent) is not bool:
            raise ValueError('invalid case consent or visibility')
        if self.origin not in ('human','generated','synthetic_fixture') or self.schema_version!='1.0' or self.tools_simulated is not True:
            raise ValueError('invalid case origin or tool policy')
        if self.origin=='generated' and self.generator_run_id is None: raise ValueError('generated case needs a run')
        for key in ('language','scope'): require_text(getattr(self,key),key,max_length=500)
        if type(self.turns) is not tuple or not self.turns or len(self.turns)>30: raise ValueError('case requires bounded turns')
        for role,text in self.turns:
            if role not in ('user','assistant','tool'): raise ValueError('invalid simulated turn')
            require_text(text,'turn',max_length=10000)
        for key in ('conditions','exceptions','expected','failures'):
            items=getattr(self,key)
            if type(items) is not tuple or len(items)>30: raise ValueError('invalid case list')
            for item in items: require_text(item,key,max_length=2000)
        if not self.expected or not self.failures or not self.principle_refs: raise ValueError('observable expectations and principles required')
        if type(self.principle_refs) is not tuple or type(self.source_refs) is not tuple:
            raise ValueError('references must be tuples')
        if len({x[0] for x in self.principle_refs})!=len(self.principle_refs) or len(set(self.source_refs))!=len(self.source_refs):
            raise ValueError('duplicate case references')
        for identifier,digest in self.principle_refs: require_id(identifier,'revision_id'); require_hash(digest,'revision_digest')
        for source,revision,digest in self.source_refs: require_id(source,'source_id'); require_id(revision,'source_revision'); require_hash(digest,'source_digest')

    def to_dict(self):
        return {'record_type':'test_case_revision','schema_version':self.schema_version,
            **{key:getattr(self,key) for key in ('project_id','case_id','revision_id','parent_revision_id','release_id','release_digest','author_id','kind','family_id','language','scope','tools_simulated','origin','generator_run_id','expected_applicability','rubric_id','rubric_digest','conflict_case_id','conflict_case_digest','conflict_digest','visibility','evaluation_consent')},
            'turns':[list(x) for x in self.turns],'principle_refs':[list(x) for x in self.principle_refs],
            'conditions':list(self.conditions),'exceptions':list(self.exceptions),'expected':list(self.expected),
            'failures':list(self.failures),'source_refs':[list(x) for x in self.source_refs],
            'conflict_resolution_ids':list(self.conflict_resolution_ids)}

    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls,data):
        names=set(cls.__dataclass_fields__)-{'__test__'}
        if type(data) is not dict or set(data)!=names|{'record_type'} or data['record_type']!='test_case_revision':
            raise ValueError('invalid test case encoding')
        value={key:data[key] for key in names}
        for key in ('turns','principle_refs','source_refs'): value[key]=tuple(tuple(x) for x in value[key])
        for key in ('conditions','exceptions','expected','failures','conflict_resolution_ids'): value[key]=tuple(value[key])
        return cls(**value)


@dataclass(frozen=True, slots=True)
class EvalDatasetManifest:
    canonical: bytes

    def __post_init__(self):
        from collections import Counter
        from mason.contracts.canonical import canonical_json_bytes, parse_json_object
        if type(self.canonical) is not bytes: raise ValueError('canonical dataset bytes required')
        data=parse_json_object(self.canonical)
        fields={'record_type','schema_version','project_id','dataset_id','release_id','release_digest','actor_id','seed',
                'policy_digest','grouping','reclassifications','entries','counts','diagnostic'}
        if set(data)!=fields or data['record_type']!='eval_dataset' or data['schema_version']!='1.0' or canonical_json_bytes(data)!=self.canonical:
            raise ValueError('invalid dataset manifest')
        for key in ('project_id','dataset_id','release_id','actor_id'): require_id(data[key],key)
        for key in ('release_digest','policy_digest'): require_hash(data[key],key)
        if type(data['entries']) is not list or not data['entries'] or type(data['counts']) is not dict:
            raise ValueError('invalid dataset entries')
        groups={}; ids=set(); counts=Counter()
        keys={'revision_id','case_digest','rubric_id','rubric_digest','group_digest','split','kind','fingerprint_digest'}
        for entry in data['entries']:
            if type(entry) is not dict or set(entry)!=keys or entry['split'] not in ('train','dev','test'):
                raise ValueError('invalid dataset entry')
            for key in ('revision_id','rubric_id'): require_id(entry[key],key)
            for key in ('case_digest','rubric_digest','group_digest','fingerprint_digest'): require_hash(entry[key],key)
            if entry['revision_id'] in ids: raise ValueError('duplicate case revision')
            ids.add(entry['revision_id']); groups.setdefault(entry['group_digest'],set()).add(entry['split'])
            counts[entry['split']+':'+entry['kind']]+=1
        if set(entry['split'] for entry in data['entries'])!={'train','dev','test'} or any(len(v)!=1 for v in groups.values()) or dict(counts)!=data['counts']:
            raise ValueError('inconsistent split grouping or counts')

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
