"""Reproducible, bounded sampling across observable train strata."""
from collections import Counter, defaultdict
from mason.contracts.canonical import canonical_sha256


def sample_train(items, *, seed: str, max_examples: int):
    if not isinstance(seed, str) or not seed or type(max_examples) is not int or max_examples < 1:
        raise ValueError('seed and positive max_examples are required')
    strata = defaultdict(list)
    excluded = Counter()
    for pair, annotation in items:
        if not annotation.binary_eligible:
            excluded[annotation.choice] += 1
            continue
        strata[(pair.family_id, pair.scope, pair.language, annotation.origin)].append((pair, annotation))
    for key, values in strata.items():
        values.sort(key=lambda item: canonical_sha256({'seed': seed, 'id': item[1].annotation_id}))
    keys = sorted(strata, key=lambda key: canonical_sha256({'seed': seed, 'stratum': list(key)}))
    selected = []
    while keys and len(selected) < max_examples:
        remaining = []
        for key in keys:
            if len(selected) == max_examples:
                break
            selected.append(strata[key].pop(0))
            if strata[key]:
                remaining.append(key)
        keys = remaining
    return tuple(selected), dict(sorted(excluded.items()))
