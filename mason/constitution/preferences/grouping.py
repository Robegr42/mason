"""Shared grouping of every known pair, including later leakage bridges."""
from mason.contracts.canonical import canonical_sha256


def group_roots(pairs, annotations, *, group_by_actor, group_by_document):
    parent={p:p for p in pairs}
    def find(key):
        while parent[key] != key:
            parent[key]=parent[parent[key]]
            key=parent[key]
        return key
    def union(a,b):
        a,b=find(a),find(b)
        if a != b:
            if a > b: a,b=b,a
            parent[b]=a
    by_key={}
    def bind(key, pair_id):
        previous=by_key.setdefault(key,pair_id)
        union(previous,pair_id)
    for pair in pairs.values():
        bind(('family',pair.family_id),pair.pair_id)
        bind(('scenario',pair.scenario_id),pair.pair_id)
        if group_by_document and pair.document_id: bind(('document',pair.document_id),pair.pair_id)
        duplicate=canonical_sha256({'prompt':pair.prompt,'context':pair.context,
            'responses':sorted(r.text for r in pair.responses)})
        bind(('duplicate',duplicate),pair.pair_id)
    if group_by_actor:
        for item in annotations: bind(('actor',item.actor_pseudonym),item.pair_id)
    return {item:find(item) for item in pairs}


def group_digest(roots, root):
    return canonical_sha256({'pair_ids':sorted(key for key,value in roots.items() if value == root)})
