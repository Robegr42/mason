"""Immutable human contributions, editorial provenance and case decisions."""
from __future__ import annotations
from dataclasses import dataclass
from typing import ClassVar
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_id, require_hash, require_text


def _pairs(items):
    if type(items) is not tuple: raise ValueError('references must be a tuple')
    ids = []
    for entity_id, digest in items:
        require_id(entity_id, 'reference'); require_hash(digest, 'digest'); ids.append(entity_id)
    if len(ids) != len(set(ids)): raise ValueError('duplicate references')


def _record(d, cls, fields):
    if type(d) is not dict or set(d) != fields | {'record_type', 'schema_version'} or d['record_type'] != cls.RECORD_TYPE or d['schema_version'] != '1.0': raise ValueError('invalid artifact encoding')


@dataclass(frozen=True, slots=True, kw_only=True)
class StatementInput:
    project_id: str
    statement_id: str
    actor_id: str
    text: str
    channel: str
    consent: bool
    visibility: str
    objections: tuple[str, ...] = ()
    parent_statement_id: str | None = None
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'statement_input'

    def __post_init__(self):
        for name in ('project_id','statement_id','actor_id'): require_id(getattr(self,name),name)
        if self.parent_statement_id is not None: require_id(self.parent_statement_id,'parent_statement_id')
        require_text(self.text,'text'); require_text(self.channel,'channel')
        if self.schema_version != '1.0' or type(self.consent) is not bool or self.visibility not in ('private','project') or type(self.objections) is not tuple: raise ValueError('invalid statement policy')
        if self.visibility == 'project' and not self.consent: raise ValueError('project visibility requires consent')
        for item in self.objections: require_text(item,'objection')

    def to_dict(self):
        return {'record_type':self.RECORD_TYPE,'schema_version':self.schema_version,'project_id':self.project_id,'statement_id':self.statement_id,'actor_id':self.actor_id,'text':self.text,'channel':self.channel,'consent':self.consent,'visibility':self.visibility,'objections':list(self.objections),'parent_statement_id':self.parent_statement_id}

    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls,d):
        _record(d,cls,{'project_id','statement_id','actor_id','text','channel','consent','visibility','objections','parent_statement_id'})
        if type(d['objections']) is not list: raise ValueError('invalid objections')
        return cls(project_id=d['project_id'],statement_id=d['statement_id'],actor_id=d['actor_id'],text=d['text'],channel=d['channel'],consent=d['consent'],visibility=d['visibility'],objections=tuple(d['objections']),parent_statement_id=d['parent_statement_id'],schema_version=d['schema_version'])


@dataclass(frozen=True, slots=True, kw_only=True)
class EditorialTransformation:
    project_id: str
    transformation_id: str
    actor_id: str
    operation: str
    reason: str
    policy_digest: str
    input_revisions: tuple[tuple[str,str], ...]
    input_statements: tuple[tuple[str,str], ...]
    output_revisions: tuple[tuple[str,str], ...]
    relation_ids: tuple[str, ...]
    input_candidates: tuple[tuple[str,str], ...] = ()
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'editorial_transformation'

    def __post_init__(self):
        for name in ('project_id','transformation_id','actor_id'): require_id(getattr(self,name),name)
        require_text(self.reason,'reason'); require_hash(self.policy_digest,'policy_digest')
        for refs in (self.input_revisions,self.input_statements,self.output_revisions,self.input_candidates): _pairs(refs)
        if self.operation not in ('propose','rewrite','translate','merge','split','exclude','review') or self.schema_version != '1.0': raise ValueError('invalid editorial operation')
        if self.operation == 'propose' and (self.input_revisions or not (self.input_candidates or self.input_statements)): raise ValueError('proposal needs contribution or candidate inputs')
        if self.operation != 'propose' and not self.input_revisions: raise ValueError('editorial revision inputs required')
        if type(self.relation_ids) is not tuple or len(self.relation_ids) != len(set(self.relation_ids)): raise ValueError('invalid relation ids')
        for item in self.relation_ids: require_id(item,'relation_id')

    def to_dict(self):
        return {'record_type':self.RECORD_TYPE,'schema_version':self.schema_version,'project_id':self.project_id,'transformation_id':self.transformation_id,'actor_id':self.actor_id,'operation':self.operation,'reason':self.reason,'policy_digest':self.policy_digest,'input_revisions':[list(x) for x in self.input_revisions],'input_statements':[list(x) for x in self.input_statements],'output_revisions':[list(x) for x in self.output_revisions],'relation_ids':list(self.relation_ids),'input_candidates':[list(x) for x in self.input_candidates]}

    @classmethod
    def from_dict(cls,d):
        fields={'project_id','transformation_id','actor_id','operation','reason','policy_digest','input_revisions','input_statements','output_revisions','relation_ids','input_candidates'}
        _record(d,cls,fields)
        for k in ('input_revisions','input_statements','output_revisions','relation_ids','input_candidates'):
            if type(d[k]) is not list: raise ValueError('invalid artifact list')
        return cls(project_id=d['project_id'],transformation_id=d['transformation_id'],actor_id=d['actor_id'],operation=d['operation'],reason=d['reason'],policy_digest=d['policy_digest'],input_revisions=tuple(tuple(x) for x in d['input_revisions']),input_statements=tuple(tuple(x) for x in d['input_statements']),output_revisions=tuple(tuple(x) for x in d['output_revisions']),relation_ids=tuple(d['relation_ids']),input_candidates=tuple(tuple(x) for x in d['input_candidates']),schema_version=d['schema_version'])


@dataclass(frozen=True, slots=True, kw_only=True)
class CaseDecision:
    project_id: str
    case_id: str
    actor_id: str
    policy_digest: str
    revision_refs: tuple[tuple[str,str], ...]
    facts: tuple[str, ...]
    omitted_facts: tuple[str, ...]
    conditions: tuple[str, ...]
    exceptions: tuple[str, ...]
    outcome: str
    justification: str
    alternatives: tuple[str, ...]
    dissent: tuple[str, ...]
    conflict_id: str | None = None
    witness_id: str | None = None
    parent_case_id: str | None = None
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'case_decision'

    def __post_init__(self):
        for name in ('project_id','case_id','actor_id'): require_id(getattr(self,name),name)
        for name in ('conflict_id','witness_id','parent_case_id'):
            if getattr(self,name) is not None: require_id(getattr(self,name),name)
        require_hash(self.policy_digest,'policy_digest'); _pairs(self.revision_refs)
        if not self.revision_refs or self.schema_version != '1.0': raise ValueError('case needs revisions')
        require_text(self.outcome,'outcome'); require_text(self.justification,'justification')
        for name in ('facts','omitted_facts','conditions','exceptions','alternatives','dissent'):
            values = getattr(self,name)
            if type(values) is not tuple: raise ValueError('case fields must be tuples')
            for value in values: require_text(value,name)
        if not self.facts or not self.alternatives: raise ValueError('case needs facts and alternatives')

    def to_dict(self):
        return {'record_type':self.RECORD_TYPE,'schema_version':self.schema_version,'project_id':self.project_id,'case_id':self.case_id,'actor_id':self.actor_id,'policy_digest':self.policy_digest,'revision_refs':[list(x) for x in self.revision_refs],'facts':list(self.facts),'omitted_facts':list(self.omitted_facts),'conditions':list(self.conditions),'exceptions':list(self.exceptions),'outcome':self.outcome,'justification':self.justification,'alternatives':list(self.alternatives),'dissent':list(self.dissent),'conflict_id':self.conflict_id,'witness_id':self.witness_id,'parent_case_id':self.parent_case_id}

    @classmethod
    def from_dict(cls,d):
        fields={'project_id','case_id','actor_id','policy_digest','revision_refs','facts','omitted_facts','conditions','exceptions','outcome','justification','alternatives','dissent','conflict_id','witness_id','parent_case_id'}
        _record(d,cls,fields)
        for k in ('revision_refs','facts','omitted_facts','conditions','exceptions','alternatives','dissent'):
            if type(d[k]) is not list: raise ValueError('invalid case list')
        return cls(project_id=d['project_id'],case_id=d['case_id'],actor_id=d['actor_id'],policy_digest=d['policy_digest'],revision_refs=tuple(tuple(x) for x in d['revision_refs']),facts=tuple(d['facts']),omitted_facts=tuple(d['omitted_facts']),conditions=tuple(d['conditions']),exceptions=tuple(d['exceptions']),outcome=d['outcome'],justification=d['justification'],alternatives=tuple(d['alternatives']),dissent=tuple(d['dissent']),conflict_id=d['conflict_id'],witness_id=d['witness_id'],parent_case_id=d['parent_case_id'],schema_version=d['schema_version'])
