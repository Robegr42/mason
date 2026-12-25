"""Preference reconstruction metrics with explicit applicability and denominators.

Predictors receive only scenario content and presented response texts. In particular,
annotation identity, provenance and ground truth are never passed to the predictor.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class Prediction:
    choice: str
    explanation: str = ''

    def __post_init__(self):
        if self.choice not in ('A', 'B', 'abstain', 'not_applicable'):
            raise ValueError('invalid prediction')
        if not isinstance(self.explanation, str):
            raise ValueError('explanation must be text')


class PreferencePredictor(Protocol):
    def predict(self, *, prompt: str, context: str | None, scope: str,
                response_a: str, response_b: str,
                hypotheses: tuple[dict, ...]) -> Prediction: ...


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _finish(counts):
    binary = counts['binary']
    applicable = counts['applicable']
    return {
        'total': counts['total'], 'binary': binary,
        'non_binary': {key: counts[key] for key in ('tie', 'abstain', 'both_bad', 'not_applicable')},
        'applicable': applicable, 'correct': counts['correct'],
        'incorrect': counts['incorrect'], 'abstained': counts['abstained'],
        'outside_scope': counts['outside_scope'],
        'accuracy': _ratio(counts['correct'], applicable),
        'error_rate': _ratio(counts['incorrect'], applicable),
        'coverage': _ratio(applicable, binary),
        'abstention_rate': _ratio(counts['abstained'], binary),
        'inversion_comparable': counts['inversion_comparable'],
        'inversion_changed': counts['inversion_changed'],
        'inversion_change_rate': _ratio(counts['inversion_changed'], counts['inversion_comparable']),
    }


def evaluate(items, predictor: PreferencePredictor, hypotheses: tuple[dict, ...]):
    """Evaluate binary votes, counting others without turning them into targets.

    Inversion change means that the chosen response changes when presentation is
    reversed. Group metrics are descriptive and may expose small cohorts.
    """
    if type(hypotheses) is not tuple or any(type(x) is not dict or set(x) != {'statement', 'scope', 'conditions', 'exceptions'} for x in hypotheses):
        raise ValueError('hypotheses must contain only prediction-relevant fields')
    total = Counter()
    groups = {}
    for pair, annotation in items:
        counters = (total, groups.setdefault(annotation.origin, Counter()))
        for counter in counters:
            counter['total'] += 1
        if not annotation.binary_eligible:
            for counter in counters:
                counter[annotation.choice] += 1
            continue
        by_id = {response.response_id: response.text for response in pair.responses}
        first, second = annotation.displayed_order
        common = dict(prompt=pair.prompt, context=pair.context, scope=pair.scope,
                      hypotheses=hypotheses)
        forward = predictor.predict(**common, response_a=by_id[first], response_b=by_id[second])
        reverse = predictor.predict(**common, response_a=by_id[second], response_b=by_id[first])
        if not isinstance(forward, Prediction) or not isinstance(reverse, Prediction):
            raise ValueError('predictor must return Prediction')
        for counter in counters:
            counter['binary'] += 1
            if forward.choice in ('A', 'B'):
                counter['applicable'] += 1
                chosen = first if forward.choice == 'A' else second
                counter['correct' if chosen == annotation.choice else 'incorrect'] += 1
            elif forward.choice == 'abstain':
                counter['abstained'] += 1
            else:
                counter['outside_scope'] += 1
            if forward.choice in ('A', 'B') and reverse.choice in ('A', 'B'):
                counter['inversion_comparable'] += 1
                if forward.choice == reverse.choice:
                    counter['inversion_changed'] += 1
    return {'overall': _finish(total), 'by_origin': {key: _finish(value) for key, value in sorted(groups.items())}}
