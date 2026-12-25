"""Immutable conflict-analysis artifacts; they never represent a decision."""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, TYPE_CHECKING

from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_hash, require_id
from ..core.models import ConflictKind, Severity, Scope
if TYPE_CHECKING:
    from ..graph.models import GraphSourceRef


@dataclass(frozen=True, slots=True, kw_only=True)
class WitnessCase:
    analysis_id: str
    revision_ids: tuple[str, str]
    facts: tuple[str, ...]
    predicates: tuple[str, str]
    applicability: str
    validity: str
    limitations: tuple[str, ...]
    scope: Scope | None = None

    def __post_init__(self):
        require_id(self.analysis_id, 'analysis_id')
        if self.scope is not None and not isinstance(self.scope, Scope): raise ValueError('invalid witness scope')
        if len(self.revision_ids) != 2 or len(set(self.revision_ids)) != 2 or len(self.predicates) != 2:
            raise ValueError('witness requires two distinct revisions and predicates')
        if self.applicability not in ('yes', 'no', 'unknown') or self.validity not in ('valid', 'invalid', 'unknown'):
            raise ValueError('invalid witness state')
        if self.validity == 'valid' and self.applicability != 'yes':
            raise ValueError('valid witness requires demonstrated applicability')
        if self.validity == 'invalid' and self.applicability != 'no':
            raise ValueError('invalid witness requires disproved applicability')
        for item in self.revision_ids:
            require_id(item, 'revision_id')
        if any(type(item) is not str or not item for item in self.facts + self.predicates + self.limitations):
            raise ValueError('witness fields must be nonempty strings')

    def to_dict(self):
        return {'analysis_id': self.analysis_id, 'revision_ids': list(self.revision_ids),
                'facts': list(self.facts), 'predicates': list(self.predicates),
                'applicability': self.applicability, 'validity': self.validity,
                'limitations': list(self.limitations), 'scope': self.scope.to_dict() if self.scope else None}

    @classmethod
    def from_dict(cls, d):
        if type(d) is not dict or set(d) != {'analysis_id','revision_ids','facts','predicates','applicability','validity','limitations','scope'}:
            raise ValueError('invalid witness fields')
        for k in ('revision_ids','facts','predicates','limitations'):
            if type(d[k]) is not list: raise ValueError('invalid witness list')
        return cls(analysis_id=d['analysis_id'], revision_ids=tuple(d['revision_ids']), facts=tuple(d['facts']), predicates=tuple(d['predicates']), applicability=d['applicability'], validity=d['validity'], limitations=tuple(d['limitations']), scope=None if d['scope'] is None else Scope.from_dict(d['scope']))


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolutionSuggestion:
    analysis_id: str
    action: str
    proposed_change: str
    risk: str

    def __post_init__(self):
        require_id(self.analysis_id, "analysis_id")
        if any(type(x) is not str or not x for x in (self.action, self.proposed_change, self.risk)):
            raise ValueError("invalid suggestion")

    def to_dict(self):
        return {"analysis_id": self.analysis_id, "action": self.action,
                "proposed_change": self.proposed_change, "risk": self.risk}

    @classmethod
    def from_dict(cls, d):
        if type(d) is not dict or set(d) != {"analysis_id", "action", "proposed_change", "risk"}:
            raise ValueError("invalid suggestion fields")
        return cls(**d)


@dataclass(frozen=True, slots=True, kw_only=True)
class ConflictAnalysis:
    analysis_id: str
    conflict_id: str
    revision_ids: tuple[str, str]
    revision_digests: tuple[str, str]
    kind: ConflictKind
    severity: Severity
    applicability: str
    compatibility: str
    origin: str
    reasons: tuple[str, ...]
    source_ids: tuple[str, ...]
    source_refs: tuple[GraphSourceRef, ...]
    relation_refs: tuple[tuple[str, str], ...]
    witness: WitnessCase
    suggestions: tuple[ResolutionSuggestion, ...]

    def __post_init__(self):
        require_id(self.analysis_id, 'analysis_id'); require_id(self.conflict_id, 'conflict_id')
        if len(self.revision_ids) != 2 or len(set(self.revision_ids)) != 2 or len(self.revision_digests) != 2: raise ValueError('invalid revisions')
        for x in self.revision_ids + self.source_ids: require_id(x, 'reference')
        for x in self.revision_digests: require_hash(x, 'revision_digest')
        from ..graph.models import GraphSourceRef
        if any(not isinstance(x, GraphSourceRef) for x in self.source_refs): raise ValueError('invalid source refs')
        if tuple(sorted({x.source_id for x in self.source_refs})) != self.source_ids: raise ValueError('source ids differ')
        for relation_id, digest in self.relation_refs:
            require_id(relation_id, 'relation_id'); require_hash(digest, 'relation_digest')
        if not isinstance(self.kind, ConflictKind) or not isinstance(self.severity, Severity): raise ValueError('invalid classification')
        if self.applicability not in ('yes','no','unknown') or self.compatibility not in ('unknown','possible_conflict','no_conflict_demonstrated'): raise ValueError('invalid result')
        if self.witness.analysis_id != self.analysis_id or self.witness.revision_ids != self.revision_ids or self.witness.applicability != self.applicability: raise ValueError('witness mismatch')
        if not self.reasons or not self.suggestions or not self.origin: raise ValueError('missing analysis context')
        if any(not isinstance(x, ResolutionSuggestion) or x.analysis_id != self.analysis_id for x in self.suggestions): raise ValueError('suggestion mismatch')

    def to_dict(self):
        return {'analysis_id': self.analysis_id, 'conflict_id': self.conflict_id,
                'revision_ids': list(self.revision_ids), 'revision_digests': list(self.revision_digests),
                'kind': self.kind.value, 'severity': self.severity.value, 'applicability': self.applicability,
                'compatibility': self.compatibility, 'origin': self.origin, 'reasons': list(self.reasons),
                'source_ids': list(self.source_ids), 'source_refs': [x.to_dict() for x in self.source_refs], 'relation_refs': [list(x) for x in self.relation_refs], 'witness': self.witness.to_dict(), 'suggestions': [s.to_dict() for s in self.suggestions]}

    @classmethod
    def from_dict(cls,d):
        from ..graph.models import GraphSourceRef
        keys={'analysis_id','conflict_id','revision_ids','revision_digests','kind','severity','applicability','compatibility','origin','reasons','source_ids','source_refs','relation_refs','witness','suggestions'}
        if type(d) is not dict or set(d)!=keys: raise ValueError('invalid analysis fields')
        for k in ('revision_ids','revision_digests','reasons','source_ids','source_refs','relation_refs','suggestions'):
            if type(d[k]) is not list: raise ValueError('invalid analysis list')
        return cls(analysis_id=d['analysis_id'],conflict_id=d['conflict_id'],revision_ids=tuple(d['revision_ids']),revision_digests=tuple(d['revision_digests']),kind=ConflictKind(d['kind']),severity=Severity(d['severity']),applicability=d['applicability'],compatibility=d['compatibility'],origin=d['origin'],reasons=tuple(d['reasons']),source_ids=tuple(d['source_ids']),source_refs=tuple(GraphSourceRef.from_dict(x) for x in d['source_refs']),relation_refs=tuple(tuple(x) for x in d['relation_refs']),witness=WitnessCase.from_dict(d['witness']),suggestions=tuple(ResolutionSuggestion.from_dict(x) for x in d['suggestions']))


@dataclass(frozen=True, slots=True, kw_only=True)
class ConflictRun:
    project_id: str
    run_id: str
    input_sha256: str
    config_sha256: str
    policy_sha256: str
    graph_content_sha256: str
    analyses: tuple[ConflictAnalysis, ...]
    possible_pairs: int
    examined_pairs: int
    filtered_pairs: int
    unknown_pairs: int
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'conflict_run'

    def __post_init__(self):
        require_id(self.project_id,'project_id'); require_id(self.run_id,'run_id')
        for k in ('input_sha256','config_sha256','policy_sha256','graph_content_sha256'): require_hash(getattr(self,k),k)
        if self.schema_version != '1.0': raise ValueError('unsupported conflict run')
        if any(type(n) is not int or n < 0 for n in (self.possible_pairs,self.examined_pairs,self.filtered_pairs,self.unknown_pairs)): raise ValueError('invalid coverage')
        if self.possible_pairs != self.examined_pairs + self.filtered_pairs or self.unknown_pairs > self.examined_pairs: raise ValueError('invalid coverage totals')
        if type(self.analyses) is not tuple or any(not isinstance(a, ConflictAnalysis) for a in self.analyses): raise ValueError('invalid analyses')
        if len({a.analysis_id for a in self.analyses}) != len(self.analyses) or len({a.conflict_id for a in self.analyses}) != len(self.analyses): raise ValueError('duplicate analysis')

    def to_dict(self):
        return {'record_type':self.RECORD_TYPE,'schema_version':self.schema_version,'project_id':self.project_id,'run_id':self.run_id,'input_sha256':self.input_sha256,'config_sha256':self.config_sha256,'policy_sha256':self.policy_sha256,'graph_content_sha256':self.graph_content_sha256,'analyses':[a.to_dict() for a in self.analyses],'possible_pairs':self.possible_pairs,'examined_pairs':self.examined_pairs,'filtered_pairs':self.filtered_pairs,'unknown_pairs':self.unknown_pairs}

    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls,d):
        keys={'record_type','schema_version','project_id','run_id','input_sha256','config_sha256','policy_sha256','graph_content_sha256','analyses','possible_pairs','examined_pairs','filtered_pairs','unknown_pairs'}
        if type(d) is not dict or set(d)!=keys or d['record_type'] != cls.RECORD_TYPE or type(d['analyses']) is not list: raise ValueError('invalid conflict run fields')
        return cls(project_id=d['project_id'],run_id=d['run_id'],input_sha256=d['input_sha256'],config_sha256=d['config_sha256'],policy_sha256=d['policy_sha256'],graph_content_sha256=d['graph_content_sha256'],analyses=tuple(ConflictAnalysis.from_dict(a) for a in d['analyses']),possible_pairs=d['possible_pairs'],examined_pairs=d['examined_pairs'],filtered_pairs=d['filtered_pairs'],unknown_pairs=d['unknown_pairs'],schema_version=d['schema_version'])

@dataclass(frozen=True, slots=True, kw_only=True)
class WitnessRecord:
    project_id: str
    witness_id: str
    run_id: str
    witness: WitnessCase
    base_facts: tuple[str, ...] = ()
    condition_truth: tuple[tuple[str, str, bool], ...] = ()
    exception_truth: tuple[tuple[str, str, bool], ...] = ()
    schema_version: str = '1.1'
    RECORD_TYPE: ClassVar[str] = 'conflict_witness'

    def __post_init__(self):
        for name in ('project_id', 'witness_id', 'run_id'):
            require_id(getattr(self, name), name)
        if self.schema_version not in ('1.0', '1.1') or not isinstance(self.witness, WitnessCase):
            raise ValueError('invalid witness record')
        if self.schema_version == '1.0':
            if self.base_facts or self.condition_truth or self.exception_truth:
                raise ValueError('legacy witness cannot contain 1.1 assumptions')
            return
        if type(self.base_facts) is not tuple or not self.base_facts or any(type(x) is not str or not x.strip() for x in self.base_facts):
            raise ValueError('invalid witness facts')
        for name in ('condition_truth', 'exception_truth'):
            values = getattr(self, name)
            if type(values) is not tuple:
                raise ValueError('invalid witness truth assignments')
            keys = set()
            for assignment in values:
                if type(assignment) is not tuple or len(assignment) != 3:
                    raise ValueError('invalid witness truth assignment')
                revision_id, clause, truth = assignment
                require_id(revision_id, 'revision_id')
                if type(clause) is not str or not clause.strip() or type(truth) is not bool or (revision_id, clause) in keys:
                    raise ValueError('invalid witness truth assignment')
                keys.add((revision_id, clause))

    def to_dict(self):
        result = {'record_type': self.RECORD_TYPE, 'schema_version': self.schema_version,
                'project_id': self.project_id, 'witness_id': self.witness_id,
                'run_id': self.run_id, 'witness': self.witness.to_dict()}
        if self.schema_version == '1.1':
            result.update(base_facts=list(self.base_facts),
                condition_truth=[list(x) for x in self.condition_truth],
                exception_truth=[list(x) for x in self.exception_truth])
        return result

    @classmethod
    def from_dict(cls, d):
        common = {'record_type','schema_version','project_id','witness_id','run_id','witness'}
        if type(d) is not dict or d.get('record_type') != cls.RECORD_TYPE or d.get('schema_version') not in ('1.0','1.1'):
            raise ValueError('invalid witness record fields')
        if d['schema_version'] == '1.0':
            if set(d) != common:
                raise ValueError('invalid legacy witness fields')
            return cls(project_id=d['project_id'], witness_id=d['witness_id'], run_id=d['run_id'],
                schema_version='1.0', witness=WitnessCase.from_dict(d['witness']))
        if set(d) != common | {'base_facts','condition_truth','exception_truth'}:
            raise ValueError('invalid witness record fields')
        if any(type(d[k]) is not list for k in ('base_facts','condition_truth','exception_truth')):
            raise ValueError('invalid witness record lists')
        return cls(project_id=d['project_id'], witness_id=d['witness_id'], run_id=d['run_id'],
                   schema_version=d['schema_version'], witness=WitnessCase.from_dict(d['witness']),
                   base_facts=tuple(d['base_facts']),
                   condition_truth=tuple(tuple(x) for x in d['condition_truth']),
                   exception_truth=tuple(tuple(x) for x in d['exception_truth']))
