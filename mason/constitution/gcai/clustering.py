"""Exact-only clustering with unresolved, explicitly provisional tensions."""
import re
from collections import defaultdict


def _norm(value):
    return re.sub(r'\s+', ' ', value).strip().casefold()


def cluster(hypotheses):
    grouped = defaultdict(list)
    for h in hypotheses:
        key = (h['channel'], _norm(h['statement']), _norm(h['scope']),
               tuple(_norm(x) for x in h['conditions']), tuple(_norm(x) for x in h['exceptions']))
        grouped[key].append(h['hypothesis_id'])
    return [grouped[key] for key in sorted(grouped)]


def possible_tensions(hypotheses):
    results = []
    for index, left in enumerate(hypotheses):
        for right in hypotheses[index + 1:]:
            if _norm(left['scope']) == _norm(right['scope']) and _norm(left['statement']) != _norm(right['statement']):
                results.append({'left': left['hypothesis_id'], 'right': right['hypothesis_id'],
                                'status': 'requires_human_review'})
    return results
