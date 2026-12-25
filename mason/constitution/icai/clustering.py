"""Conservative clusters: only exact hypotheses under whitespace normalization.

Conditions, exceptions and scope participate in the key; no lexical similarity
is treated as semantic equivalence. Every member is retained.
"""
import re
from collections import defaultdict


def _normalize(value):
    return re.sub(r'\s+', ' ', value).strip().casefold()


def cluster(hypotheses):
    groups = defaultdict(list)
    for item in hypotheses:
        key = (_normalize(item.statement), _normalize(item.scope),
               tuple(_normalize(x) for x in item.conditions),
               tuple(_normalize(x) for x in item.exceptions))
        groups[key].append(item)
    return tuple(tuple(groups[key]) for key in sorted(groups))
