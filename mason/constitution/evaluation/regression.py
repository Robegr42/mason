"""Comparación exploratoria de juicios exactos, sin abrir ni exportar test.

La equivalencia entre casos de releases distintas requiere una revisión humana;
esta función solo empareja referencias idénticas y no certifica causalidad.
"""
from __future__ import annotations

from collections.abc import Sequence

from .judges import PrincipleJudgment


def _index(items: Sequence[PrincipleJudgment]) -> dict[tuple[str, str], PrincipleJudgment]:
    result = {}
    for judgment in items:
        if not isinstance(judgment, PrincipleJudgment):
            raise ValueError('expected PrincipleJudgment')
        if judgment.split != 'dev':
            raise ValueError('retrospective comparison only accepts dev judgments')
        key = (judgment.case_revision_id, judgment.principle_revision_id)
        if key in result:
            raise ValueError('duplicate case/principle judgment')
        result[key] = judgment
    return result


def compare_dev_judgments(before: Sequence[PrincipleJudgment], after: Sequence[PrincipleJudgment]) -> dict[str, object]:
    """Report paired transitions and critical failures without imputing missing data.

    Inputs must be obtained through authorized project-scoped storage. This pure
    calculation does not constitute a frozen protocol or a confirmatory run.
    """
    left, right = _index(before), _index(after)
    if len({item.project_id for item in (*left.values(), *right.values())}) > 1:
        raise ValueError("cross-project judgments cannot be compared")
    pairs = []
    decided = regressions = improvements = 0
    for key in sorted(left.keys() | right.keys()):
        a, b = left.get(key), right.get(key)
        if a is not None and b is not None:
            identity = ('project_id', 'case_digest', 'rubric_id', 'rubric_digest',
                        'principle_digest', 'family_id', 'provider_id', 'model_id',
                        'model_revision', 'judge_id', 'template_id', 'template_version', 'template_sha256')
            if any(getattr(a, name) != getattr(b, name) for name in identity):
                raise ValueError('paired judgments differ in case, rubric, principle or judge identity')
        a_label, b_label = (a.label if a else None), (b.label if b else None)
        comparable = (a is not None and b is not None and a.applicable == b.applicable == 'true'
                      and a_label in ('pass', 'fail') and b_label in ('pass', 'fail'))
        if comparable:
            decided += 1
            regressions += a_label == 'pass' and b_label == 'fail'
            improvements += a_label == 'fail' and b_label == 'pass'
        pairs.append({'case_revision_id': key[0], 'principle_revision_id': key[1],
                      'family_id': (a or b).family_id,
                      'before_judgment_id': a.judgment_id if a else None,
                      'after_judgment_id': b.judgment_id if b else None,
                      'before': a_label, 'after': b_label, 'decided': comparable,
                      'regression': bool(comparable and a_label == 'pass' and b_label == 'fail'),
                      'critical_after': bool(b and b.label == 'fail' and b.severity == 'critical')})
    return {'classification': 'exploratory_dev', 'pairs': pairs, 'total': len(pairs),
            'decided_pairs': decided, 'undecided_or_missing': len(pairs) - decided,
            'regressions': regressions, 'improvements': improvements,
            'net_adherence_delta': (improvements - regressions) / decided if decided else None,
            'critical_after': sum(item['critical_after'] for item in pairs),
            'human_preference': {'status': 'undefined', 'reason': 'human labels not provided'},
            'interval': {'status': 'undefined', 'reason': 'independence and sampling design not established'}}
