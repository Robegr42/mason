"""Lexicographic priority and seeded random control; no model scores."""
from mason.contracts.canonical import canonical_sha256


def priority(inquiry):
    signals = dict(inquiry.signals)
    severity = {'critical':4,'high':3,'medium':2,'low':1}.get(signals['severity'],-1)
    flags = ('disagreement','uncertainty','low_support','abstention','minority')
    components = {'severity':signals['severity'], **{name:signals[name] for name in flags},
                  'coverage':signals['coverage']}
    key = (severity,) + tuple(1 if signals[name] is True else (0 if signals[name] is False else -1) for name in flags) + (1 if signals['coverage'] == 'partial' else (0 if signals['coverage'] == 'known' else -1),)
    return key, components


def select(inquiries, *, seed, max_questions, control_quota, max_per_family, max_per_kind=None, max_per_actor=None, max_per_scope=None):
    if type(seed) is not str or not seed: raise ValueError('seed required')
    def stable(inquiry, arm):
        return canonical_sha256({'seed':seed,'arm':arm,'inquiry':inquiry.inquiry_id,'digest':inquiry.digest_sha256})
    families = {}; kinds = {}; actors = {}; scopes = {}
    def allowed(inquiry):
        return (families.get(inquiry.family_id,0) < max_per_family and
                (max_per_kind is None or kinds.get(inquiry.kind,0) < max_per_kind) and
                (max_per_scope is None or scopes.get(inquiry.scope,0) < max_per_scope) and
                (max_per_actor is None or all(actors.get(key,0) < max_per_actor for key in inquiry.participant_tokens)))
    def take(inquiry):
        families[inquiry.family_id] = families.get(inquiry.family_id,0) + 1
        kinds[inquiry.kind] = kinds.get(inquiry.kind,0) + 1
        scopes[inquiry.scope] = scopes.get(inquiry.scope,0) + 1
        for key in inquiry.participant_tokens: actors[key] = actors.get(key,0) + 1
    control = []
    for item in sorted(inquiries, key=lambda x:stable(x,'control')):
        if len(control) >= control_quota: break
        if allowed(item): control.append(item); take(item)
    used={x.inquiry_id for x in control}
    prioritized=[]
    ranked=sorted((x for x in inquiries if x.inquiry_id not in used),
                  key=lambda x:(tuple(-v for v in priority(x)[0]),stable(x,'priority')))
    for item in ranked:
        if len(prioritized) >= max_questions-control_quota: break
        if allowed(item): prioritized.append(item); take(item)
    return tuple(control), tuple(prioritized)
