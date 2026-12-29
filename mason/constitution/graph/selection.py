"""Candidate graph selection from a caller-supplied train/dev projection.

This pure operation does not authorize access to cases or open a test split.
The caller must validate case permissions and freeze provenance before use.
"""
from __future__ import annotations
from dataclasses import dataclass, replace
from typing import Mapping
from mason.contracts.canonical import canonical_sha256
from ..core.fields import require_hash, require_id, require_version
from ..inference.selection import _extract_entries, _extract_relations, select_prompt_revisions
from ..inference.models import PromptSelectionPolicy


@dataclass(frozen=True, slots=True)
class CoverageObservation:
    case_revision_id: str
    case_digest: str
    split: str
    revision_id: str
    revision_digest: str
    applicable: bool
    covered: bool

    def __post_init__(self):
        require_id(self.case_revision_id, 'case_revision_id')
        require_id(self.revision_id, 'revision_id')
        require_hash(self.case_digest, 'case_digest')
        require_hash(self.revision_digest, 'revision_digest')
        if self.split not in ('train', 'dev') or type(self.applicable) is not bool or type(self.covered) is not bool:
            raise ValueError('only train/dev boolean observations are accepted')
        if self.covered and not self.applicable:
            raise ValueError('coverage requires applicability')


@dataclass(frozen=True, slots=True)
class GraphSelectionPolicy:
    policy_id: str
    version: str
    max_optional: int

    def __post_init__(self):
        require_id(self.policy_id, 'policy_id')
        require_version(self.version, 'version')
        if type(self.max_optional) is not int or self.max_optional < 0:
            raise ValueError('invalid optional limit')


def propose(snapshot: Mapping[str, object], prompt_policy: PromptSelectionPolicy,
            graph_policy: GraphSelectionPolicy, observations: tuple[CoverageObservation, ...]):
    if type(observations) is not tuple or any(not isinstance(x, CoverageObservation) for x in observations):
        raise ValueError('typed observations required')
    entries, _ = _extract_entries(snapshot)
    by_id = {e.revision_id: e for e in entries}
    seen = set()
    cases = {}
    for item in observations:
        key = (item.case_revision_id, item.revision_id)
        if key in seen or item.revision_id not in by_id or by_id[item.revision_id].revision_digest_sha256 != item.revision_digest:
            raise ValueError('duplicate or historical observation')
        seen.add(key)
        metadata = (item.case_digest, item.split)
        if item.case_revision_id in cases and cases[item.case_revision_id] != metadata:
            raise ValueError('case provenance differs')
        cases[item.case_revision_id] = metadata
    # Binding rules are retained even if their scope cannot be determined here.
    protected = {e.revision_id for e in entries if e.modality in ('obligation', 'prohibition') or e.content_type == 'hard_constraint' or e.exceptions}
    for relation in _extract_relations(snapshot):
        if relation.status == 'active' and relation.kind in ('overrides', 'exception_to'):
            protected.update((relation.from_revision_id, relation.to_revision_id))
    protected.update(prompt_policy.mandatory_revision_ids)
    candidates = [e for e in entries if e.revision_id not in protected and e.content_type not in ('example', 'context') and e.content_type not in prompt_policy.omit_content_types]
    scores = {e.revision_id: sum(int(x.covered) for x in observations if x.revision_id == e.revision_id) for e in candidates}
    candidates.sort(key=lambda e: (-scores[e.revision_id], e.order_index, e.revision_id))
    picked = tuple(e.revision_id for e in candidates[:graph_policy.max_optional])
    adapted = replace(prompt_policy, mandatory_revision_ids=tuple(sorted(protected | set(picked))), max_optional_revisions=0)
    result = select_prompt_revisions(snapshot, adapted, arm='retrieved')
    case_sets = {e.revision_id: {x.case_revision_id for x in observations if x.revision_id == e.revision_id and x.applicable} for e in entries}
    pairs = []
    for i, left in enumerate(entries):
        for right in entries[i+1:]:
            lset, rset = case_sets[left.revision_id], case_sets[right.revision_id]
            if lset and rset:
                pairs.append({'left':left.revision_id, 'right':right.revision_id,
                              'coapplicable_cases':len(lset & rset),
                              'same_observed_applicability':lset == rset})
    report = {'coverage_counts':{e.revision_id: sum(x.covered for x in observations if x.revision_id == e.revision_id) for e in entries},
              'applicable_counts':{key:len(value) for key,value in case_sets.items()}, 'pairs':pairs,
              'human_preference':None, 'model_adherence':None,
              'interpretation':'synthetic case references; equality of observed sets does not establish semantic redundancy',
              'omitted':[x.to_dict() for x in result.omitted], 'diagnostics':list(result.diagnostics)}
    return {'classification': 'candidate_only', 'snapshot_digest': canonical_sha256(snapshot), 'report':report,
            'policy': {'policy_id': graph_policy.policy_id, 'version': graph_policy.version, 'max_optional': graph_policy.max_optional},
            'observations_digest': canonical_sha256([{'case_revision_id': x.case_revision_id, 'case_digest': x.case_digest,
                'split': x.split, 'revision_id': x.revision_id, 'revision_digest': x.revision_digest,
                'applicable': x.applicable, 'covered': x.covered} for x in observations]),
            'scores': scores, 'selection': result}


def authorized_projection(store, *, project_id, dataset_id, dataset_digest, release_id,
                          release_digest, actor_id):
    """Read reviewed train/dev cases through the existing permission boundary.

    Coverage means a case explicitly references a principle, not model
    adherence or human preference. Uncertain applicability is excluded.
    """
    from ..evaluation.splits import read_split
    splits = []
    for split, use in (('train', 'construction'), ('dev', 'selection')):
        cases = read_split(store, project_id=project_id, dataset_id=dataset_id,
                           dataset_digest=dataset_digest, split=split, use=use, actor_id=actor_id)
        splits.append((split, cases))
    return projection_from_splits(splits, release_id=release_id, release_digest=release_digest)


def projection_from_splits(splits, *, release_id, release_digest):
    observations = []
    for split, cases in splits:
        if split not in ('train', 'dev'):
            raise ValueError('test is not allowed in a projection')
        for case, _rubric in cases:
            if case.release_id != release_id or case.release_digest != release_digest:
                raise ValueError('case release mismatch')
            if case.expected_applicability == 'uncertain':
                continue
            applicable = case.expected_applicability == 'applicable'
            for revision_id, digest in case.principle_refs:
                observations.append(CoverageObservation(case.revision_id, case.digest_sha256, split,
                                                        revision_id, digest, applicable, applicable))
    return tuple(observations)
