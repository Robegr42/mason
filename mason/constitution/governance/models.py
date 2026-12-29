"""Local governance contracts. Actor identifiers are not authentication."""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_hash, require_id, require_text, require_version

ROLES = frozenset({'maintainer', 'contributor', 'reviewer', 'ratifier', 'observer'})
TARGETS = frozenset({'ablation_spec', 'active_inquiry', 'candidate', 'case', 'case_alignment', 'composition_policy', 'composition_rule', 'composition_view', 'conflict', 'draft', 'eval_case', 'eval_dataset', 'eval_protocol', 'eval_rubric', 'failure_attribution', 'formalization', 'graph_selection', 'language_variant', 'module_manifest', 'normalization_suggestion', 'pre_split_alignment', 'principle_revision', 'relation', 'statement', 'task', 'training_candidate', 'training_dataset'})
ACTIONS = frozenset({'activate_relation', 'activate_release', 'answer_inquiry', 'approve', 'assign_authority', 'authorize_composition', 'build_eval_dataset', 'build_training_dataset', 'compose_modules', 'confirm_conflict', 'consume_training', 'decide_case', 'dismiss_conflict', 'edit', 'export_evaluation', 'export_training', 'freeze_composition_policy', 'freeze_eval_protocol', 'freeze_module_evaluation', 'open_conflict', 'open_eval_test', 'prepare_ratification', 'ratify', 'read_evaluation', 'register_composition_rule', 'register_module', 'reject', 'resolve_conflict', 'run_module_evaluation', 'submit_evaluation', 'submit_language_variant', 'submit_statement', 'submit_training', 'validate_draft', 'withdraw_release'})


def _mapping(data, keys):
    if type(data) is not dict or set(data) != keys:
        raise ValueError('unexpected record fields')
    return data


@dataclass(frozen=True, slots=True, kw_only=True)
class GovernancePolicy:
    project_id: str
    policy_id: str
    version: str
    configured_by: str
    assignments: tuple[tuple[str, tuple[str, ...]], ...]
    permissions: tuple[tuple[str, str, tuple[str, ...]], ...]
    separate_author: bool = True
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'governance_policy'

    def __post_init__(self):
        for k in ('project_id', 'policy_id', 'configured_by'): require_id(getattr(self, k), k)
        require_version(self.version, 'version')
        if self.schema_version != '1.0' or type(self.separate_author) is not bool: raise ValueError('invalid policy')
        if type(self.assignments) is not tuple or type(self.permissions) is not tuple: raise ValueError('policy lists must be tuples')
        ids = []
        for actor, roles in self.assignments:
            require_id(actor, 'actor_id'); ids.append(actor)
            if type(roles) is not tuple or not roles or len(set(roles)) != len(roles) or not set(roles) <= ROLES: raise ValueError('invalid roles')
        if len(set(ids)) != len(ids) or not any('maintainer' in roles for _, roles in self.assignments): raise ValueError('policy needs unique actors and a maintainer')
        pairs = []
        for action, target, roles in self.permissions:
            pairs.append((action,target))
            if action not in ACTIONS or target not in TARGETS or type(roles) is not tuple or not roles or not set(roles) <= ROLES or len(set(roles)) != len(roles): raise ValueError('invalid permission')
        if len(set(pairs)) != len(pairs): raise ValueError('duplicate permission')

    def roles_for(self, actor_id):
        return next((roles for actor, roles in self.assignments if actor == actor_id), ())

    def permits(self, actor_id, action, target):
        roles = set(self.roles_for(actor_id))
        return any(a == action and t == target and roles.intersection(allowed) for a,t,allowed in self.permissions)

    def to_dict(self):
        return {'record_type':self.RECORD_TYPE,'schema_version':self.schema_version,'project_id':self.project_id,
                'policy_id':self.policy_id,'version':self.version,'configured_by':self.configured_by,
                'assignments':[[a,list(r)] for a,r in self.assignments],
                'permissions':[[a,t,list(r)] for a,t,r in self.permissions], 'separate_author':self.separate_author}

    @property
    def digest_sha256(self): return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, d):
        _mapping(d, {'record_type','schema_version','project_id','policy_id','version','configured_by','assignments','permissions','separate_author'})
        if d['record_type'] != cls.RECORD_TYPE or type(d['assignments']) is not list or type(d['permissions']) is not list: raise ValueError('invalid policy encoding')
        return cls(project_id=d['project_id'],policy_id=d['policy_id'],version=d['version'],configured_by=d['configured_by'],
                   assignments=tuple((x[0],tuple(x[1])) for x in d['assignments']),
                   permissions=tuple((x[0],x[1],tuple(x[2])) for x in d['permissions']),
                   separate_author=d['separate_author'],schema_version=d['schema_version'])


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewTask:
    project_id: str
    task_id: str
    target_type: str
    target_id: str
    target_digest: str
    policy_digest: str
    created_by: str
    reason: str
    snapshot_digest: str
    priority: int = 50
    source_ids: tuple[str, ...] = ()
    evidence_refs: tuple[tuple[str, str, str, str, str], ...] = ()
    options: tuple[str, ...] = ()
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'review_task'

    def __post_init__(self):
        for k in ('project_id','task_id','target_id','created_by'): require_id(getattr(self,k),k)
        require_hash(self.target_digest,'target_digest'); require_hash(self.policy_digest,'policy_digest'); require_hash(self.snapshot_digest,'snapshot_digest')
        require_text(self.reason,'reason',max_length=5000)
        if self.target_type not in TARGETS or type(self.priority) is not int or not 0 <= self.priority <= 100 or self.schema_version != '1.0': raise ValueError('invalid task')
        if type(self.source_ids) is not tuple or type(self.options) is not tuple or type(self.evidence_refs) is not tuple: raise ValueError('invalid task fields')
        for source_id, source_revision, source_digest, span_id, span_digest in self.evidence_refs:
            require_id(source_id,'source_id'); require_id(source_revision,'source_revision'); require_id(span_id,'span_id')
            require_hash(source_digest,'source_digest'); require_hash(span_digest,'span_digest')
            if source_id not in self.source_ids: raise ValueError('evidence source omitted from task')
        for item in self.source_ids: require_id(item,'source_id')
        for item in self.options: require_text(item,'option')

    def to_dict(self):
        return {'record_type':self.RECORD_TYPE,'schema_version':self.schema_version,'project_id':self.project_id,
                'task_id':self.task_id,'target_type':self.target_type,'target_id':self.target_id,
                'target_digest':self.target_digest,'policy_digest':self.policy_digest,'created_by':self.created_by,
                'reason':self.reason,'snapshot_digest':self.snapshot_digest,'priority':self.priority,'source_ids':list(self.source_ids),'evidence_refs':[list(x) for x in self.evidence_refs],'options':list(self.options)}

    @classmethod
    def from_dict(cls,d):
        keys={'record_type','schema_version','project_id','task_id','target_type','target_id','target_digest','policy_digest','created_by','reason','snapshot_digest','priority','source_ids','evidence_refs','options'}
        _mapping(d,keys)
        if d['record_type'] != cls.RECORD_TYPE or type(d['source_ids']) is not list or type(d['options']) is not list or type(d['evidence_refs']) is not list: raise ValueError('invalid task encoding')
        return cls(project_id=d['project_id'],task_id=d['task_id'],target_type=d['target_type'],target_id=d['target_id'],target_digest=d['target_digest'],policy_digest=d['policy_digest'],created_by=d['created_by'],reason=d['reason'],snapshot_digest=d['snapshot_digest'],priority=d['priority'],source_ids=tuple(d['source_ids']),evidence_refs=tuple(tuple(x) for x in d['evidence_refs']),options=tuple(d['options']),schema_version=d['schema_version'])
