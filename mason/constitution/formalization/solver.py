"""Bounded propositional enumeration, deliberately independent of model providers."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from time import monotonic
from typing import Mapping


@dataclass(frozen=True, slots=True)
class Evaluation:
    status: str
    witness: tuple[tuple[str, bool], ...] | None
    examined: int
    reason: str
    max_variables: int
    max_assignments: int
    timeout_seconds: float
    solver: str = 'finite-propositional-1'


def _check(expression: object, allowed: frozenset[str], depth: int = 0, nodes: list[int] | None = None) -> None:
    if nodes is None:
        nodes = [0]
    nodes[0] += 1
    if nodes[0] > 4096 or depth > 64 or type(expression) is not tuple or not expression:
        raise ValueError('invalid expression')
    op, *args = expression
    if op == 'var':
        if len(args) != 1 or type(args[0]) is not str or args[0] not in allowed:
            raise ValueError('unknown predicate')
    elif op == 'not':
        if len(args) != 1:
            raise ValueError('invalid negation')
        _check(args[0], allowed, depth + 1, nodes)
    elif op in ('and', 'or'):
        if not args:
            raise ValueError('empty connective')
        for arg in args:
            _check(arg, allowed, depth + 1, nodes)
    else:
        raise ValueError('unsupported operator')


def _value(expression: tuple, assignment: Mapping[str, bool]) -> bool:
    op, *args = expression
    if op == 'var':
        return assignment[args[0]]
    if op == 'not':
        return not _value(args[0], assignment)
    if op == 'and':
        return all(_value(x, assignment) for x in args)
    return any(_value(x, assignment) for x in args)


def verify_witness(formulas: tuple, predicates: tuple[str, ...], witness: Mapping[str, bool]) -> bool:
    if type(predicates) is not tuple or any(type(x) is not str or not x for x in predicates) or len(set(predicates)) != len(predicates):
        return False
    if set(witness) != set(predicates) or any(type(v) is not bool for v in witness.values()):
        return False
    try:
        for formula in formulas:
            _check(formula, frozenset(predicates))
        return all(_value(formula, witness) for formula in formulas)
    except (ValueError, RecursionError, TypeError):
        return False


def evaluate(formulas: tuple | None, predicates: tuple[str, ...], *, max_variables: int = 16,
             max_assignments: int = 65536, timeout_seconds: float = 1.0) -> Evaluation:
    if type(max_variables) is not int or max_variables < 0 or type(max_assignments) is not int or max_assignments < 0 or type(timeout_seconds) not in (int, float) or not 0 <= timeout_seconds <= 3600:
        raise ValueError('invalid limits')
    def result(status, witness, examined, reason):
        return Evaluation(status, witness, examined, reason, max_variables, max_assignments, float(timeout_seconds))
    if formulas is None:
        return result('not_formalized', None, 0, 'missing translation')
    if type(formulas) is not tuple or not formulas or type(predicates) is not tuple or any(type(x) is not str or not x for x in predicates) or len(set(predicates)) != len(predicates):
        return result('unknown', None, 0, 'invalid input')
    try:
        for formula in formulas:
            _check(formula, frozenset(predicates))
    except (ValueError, RecursionError, TypeError):
        return result('unknown', None, 0, 'unsupported expression')
    if len(predicates) > max_variables:
        return result('unknown', None, 0, 'variable limit')
    deadline = monotonic() + timeout_seconds
    examined = 0
    for values in product((False, True), repeat=len(predicates)):
        if examined >= max_assignments or monotonic() >= deadline:
            return result('unknown', None, examined, 'resource limit')
        assignment = dict(zip(predicates, values))
        examined += 1
        if all(_value(formula, assignment) for formula in formulas):
            return result('sat', tuple(assignment.items()), examined, 'witness found')
    return result('unsat', None, examined, 'exhaustive enumeration')
