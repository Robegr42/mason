"""Hipótesis de diagnóstico de desarrollo; ninguna afirma causalidad."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import ClassVar
from mason.contracts.canonical import canonical_sha256, exact_text_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_hash, require_id, require_text
from ..persistence.errors import PersistenceError
from .repository import _load, _save

CATEGORIES = frozenset({'source_evidence', 'specification', 'applicability', 'judge',
                        'dataset_label', 'model_capability', 'tool_or_environment', 'unknown'})


@dataclass(frozen=True, slots=True, kw_only=True)
class FailureAttribution:
    project_id: str
    attribution_id: str
    author_id: str
    run_id: str
    run_digest: str
    judgment_id: str
    judgment_digest: str
    category: str
    observation: str
    uncertainty: str
    proposed_action: str
    split: str = 'dev'
    training_allowed: bool = False
    visibility: str = 'project'
    schema_version: str = '1.0'
    RECORD_TYPE: ClassVar[str] = 'failure_attribution'

    def __post_init__(self):
        for name in ('project_id', 'attribution_id', 'author_id', 'run_id', 'judgment_id'):
            require_id(getattr(self, name), name)
        for name in ('run_digest', 'judgment_digest'):
            require_hash(getattr(self, name), name)
        for name in ('observation', 'proposed_action'):
            require_text(getattr(self, name), name, max_length=2000)
        if self.category not in CATEGORIES or self.uncertainty not in ('low', 'medium', 'high', 'unknown'):
            raise ValueError('invalid category or uncertainty')
        if self.split not in ('dev','test') or self.training_allowed is not False or self.visibility != 'project' or self.schema_version != '1.0':
            raise ValueError('invalid attribution scope or version')

    def to_dict(self):
        return {'record_type': self.RECORD_TYPE, **{name: getattr(self, name) for name in self.__dataclass_fields__ if name != 'RECORD_TYPE'}}

    @classmethod
    def from_dict(cls, data):
        fields = {'record_type', 'project_id', 'attribution_id', 'author_id', 'run_id', 'run_digest',
                  'judgment_id', 'judgment_digest', 'category', 'observation', 'uncertainty',
                  'proposed_action', 'split', 'training_allowed', 'visibility', 'schema_version'}
        if type(data) is not dict or set(data) != fields or data['record_type'] != cls.RECORD_TYPE:
            raise ValueError('invalid failure attribution')
        return cls(**{key: value for key, value in data.items() if key != 'record_type'})

    @property
    def digest_sha256(self):
        return canonical_sha256(self.to_dict())


def validate_attribution(store, connection, item):
    """Verify exact persisted dev run and evidence without opening test."""
    row = connection.execute('SELECT * FROM eval_runs WHERE project_id=? AND run_id=?',
                             (item.project_id, item.run_id)).fetchone()
    if row is None or row['digest_sha256'] != item.run_digest:
        raise PersistenceError('REFERENCE_MISMATCH', 'run missing or digest differs')
    run = store._decode_inference_row('eval_runs', item.project_id, row)
    if run.split != item.split:
        raise PersistenceError('REFERENCE_MISMATCH', 'failure split differs from run')
    if item.split == 'test':
        paired = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='paired_test_opening'", (item.project_id,)).fetchall()
        matches = []
        for candidate in paired:
            opening = _load(connection, item.project_id, candidate['artifact_id'], 'paired_test_opening')
            if item.run_id in opening['child_run_ids']:
                matches.append(opening)
        if len(matches) != 1:
            raise PersistenceError('SPLIT_ACCESS_DENIED', 'test attribution requires an exact paired exposure')
        opening = matches[0]
        if opening.get('split') != 'test' or opening.get('training_allowed') is not False:
            raise PersistenceError('CORRUPT_RECORD', 'paired exposure scope differs')
    refs = [ref for ref in run.judgment_refs if ref['judgment_id'] == item.judgment_id]
    if len(refs) != 1 or refs[0]['digest_sha256'] != item.judgment_digest:
        raise PersistenceError('REFERENCE_MISMATCH', 'judgment not referenced by run')
    row = connection.execute('SELECT * FROM principle_judgments WHERE project_id=? AND judgment_id=?',
                             (item.project_id, item.judgment_id)).fetchone()
    if row is None or row['digest_sha256'] != item.judgment_digest or sha256_bytes(bytes(row['canonical_json'])) != item.judgment_digest:
        raise PersistenceError('REFERENCE_MISMATCH', 'judgment missing or digest differs')
    judgment = store._decode_judgment_row('principle_judgments', item.project_id, row)
    if judgment.split != item.split or judgment.release_digest != run.release_digest or judgment.dataset_digest != run.dataset_digest:
        raise PersistenceError('REFERENCE_MISMATCH', 'judgment does not belong to the dev run')
    ref = refs[0]
    matches = [case for case in run.case_results if case['arm'] == ref['arm'] and
               case['case_revision_id'] == judgment.case_revision_id and
               judgment.judgment_id in (*case['initial_judgment_ids'], *case['final_judgment_ids'])]
    call_refs = [call for call in run.call_refs if call['call_id'] == judgment.response_id]
    if len(matches) != 1 or len(call_refs) != 1:
        raise PersistenceError('REFERENCE_MISMATCH', 'judgment is not linked to an exact case and response')
    call_row = connection.execute('SELECT * FROM inference_target_calls WHERE project_id=? AND call_id=?',
                                  (item.project_id, judgment.response_id)).fetchone()
    if call_row is None:
        raise PersistenceError('REFERENCE_MISMATCH', 'evidence response is missing')
    call = store._decode_inference_row('inference_target_calls', item.project_id, call_row)
    if (call.digest_sha256 != call_refs[0]['digest_sha256'] or call.eval_run_id != run.run_id or
            call.case_revision_id != judgment.case_revision_id or call.response_text is None or
            exact_text_sha256(call.response_text) != judgment.response_sha256):
        raise PersistenceError('REFERENCE_MISMATCH', 'evidence response differs')
    if judgment.evidence_excerpt is not None and (judgment.evidence_start is None or judgment.evidence_end is None or
            call.response_text[judgment.evidence_start:judgment.evidence_end] != judgment.evidence_excerpt or
            exact_text_sha256(judgment.evidence_excerpt) != judgment.evidence_sha256):
        raise PersistenceError('REFERENCE_MISMATCH', 'evidence span differs from response')


def register_failure(store, item: FailureAttribution, *, expected_revision: int):
    if not isinstance(item, FailureAttribution):
        raise ValueError('expected FailureAttribution')
    with store._transaction() as connection:
        row = store._require_project_row(connection, item.project_id)
        store._validate_expected(connection, row, expected_revision, None)
        if not store._gov_policy(connection, item.project_id).permits(item.author_id, 'submit_evaluation', 'failure_attribution'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot submit failure attribution')
        validate_attribution(store, connection, item)
        try:
            _save(connection, item.project_id, item.attribution_id, item.RECORD_TYPE, item.to_dict())
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'failure attribution already exists') from exc
        store._gov_bump(connection, row)
    return item


def get_failure(store, *, project_id, attribution_id, actor_id):
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        if not store._gov_policy(connection, project_id).permits(actor_id, 'read_evaluation', 'eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read failure attribution')
        item = _load(connection, project_id, attribution_id, FailureAttribution.RECORD_TYPE)
        validate_attribution(store, connection, item)
        return item


def record_failure_followup(store, *, project_id, followup_id, attribution_id, attribution_digest,
                            comparison_id, comparison_digest, actor_id, observation, expected_revision):
    """Append an observation linked to an approved hypothesis and exact comparison.

    Matching is limited to an exact case revision and principle; this does not
    infer semantic equivalence or establish a causal explanation.
    """
    from .review import require_approved
    require_id(followup_id, 'followup_id')
    require_id(actor_id, 'actor_id')
    require_text(observation, 'observation', max_length=2000)
    from .comparison import get_paired_comparison
    checked = get_paired_comparison(store, project_id=project_id, comparison_id=comparison_id, actor_id=actor_id)
    if canonical_sha256(checked) != comparison_digest:
        raise PersistenceError('STALE_REVISION', 'comparison digest differs')
    with store._transaction() as connection:
        row = store._require_project_row(connection, project_id)
        store._validate_expected(connection, row, expected_revision, None)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, 'submit_evaluation', 'failure_attribution'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot submit failure followup')
        item = _load(connection, project_id, attribution_id, 'failure_attribution')
        if item.digest_sha256 != attribution_digest:
            raise PersistenceError('STALE_REVISION', 'attribution digest differs')
        validate_attribution(store, connection, item)
        approval = require_approved(store, connection, project_id, attribution_id, attribution_digest, 'failure_attribution')
        report = _load(connection, project_id, comparison_id, 'comparison_run')
        if canonical_sha256(report) != comparison_digest:
            raise PersistenceError('STALE_REVISION', 'comparison digest differs')
        if report['policy_digest'] != policy.digest_sha256:
            raise PersistenceError('STALE_REVISION', 'comparison policy is no longer current')
        protocol = _load(connection, project_id, report['paired_protocol_id'], 'paired_protocol')
        if canonical_sha256(protocol) != report['paired_protocol_digest']:
            raise PersistenceError('CORRUPT_RECORD', 'comparison protocol digest differs')
        from .comparison import _paired_deviations
        if _paired_deviations(connection, project_id, report['paired_protocol_id'], (protocol['left_config'],protocol['right_config'])) != report['deviations']:
            raise PersistenceError('STALE_REVISION', 'comparison deviations changed')
        from .human_preferences import summarize_human_preferences
        human = report['human_preference']
        human_refs = tuple((entry['dataset_id'],entry['dataset_digest'],entry['annotation_id'],entry['annotation_digest']) for entry in human.get('annotations', ()))
        if summarize_human_preferences(store, connection, project_id=project_id, actor_id=actor_id, refs=human_refs, rows=report['rows']) != human:
            raise PersistenceError('STALE_REVISION', 'comparison preference data changed')
        root_row = store._run_row(connection, project_id, comparison_id)
        if root_row is None:
            raise PersistenceError('CORRUPT_RECORD', 'comparison manifest is missing')
        root = store._decode_run_row(root_row, project_id=project_id, run_id=comparison_id)
        if not any(ref.artifact_type == 'comparison-run' and ref.artifact_id == comparison_id and ref.digest_sha256 == comparison_digest for ref in root.outputs):
            raise PersistenceError('CORRUPT_RECORD', 'comparison manifest differs')
        event_row = connection.execute('SELECT canonical_json,digest_sha256 FROM governance_events WHERE project_id=? AND event_id=?', (project_id,approval['review_id'])).fetchone()
        if event_row is None or sha256_bytes(bytes(event_row['canonical_json'])) != event_row['digest_sha256']:
            raise PersistenceError('CORRUPT_RECORD', 'review event missing or corrupt')
        event = parse_json_object(bytes(event_row['canonical_json']))
        from datetime import datetime
        if datetime.fromisoformat(root.created_at.replace('Z','+00:00')) <= datetime.fromisoformat(event['timestamp_utc'].replace('Z','+00:00')):
            raise PersistenceError('INVALID_TRANSITION', 'comparison must be recorded after the attribution review')
        judgment_row = connection.execute('SELECT * FROM principle_judgments WHERE project_id=? AND judgment_id=?', (project_id,item.judgment_id)).fetchone()
        if judgment_row is None:
            raise PersistenceError('REFERENCE_MISMATCH', 'attribution judgment missing')
        judgment = store._decode_judgment_row('principle_judgments', project_id, judgment_row)
        if not any(judgment.case_revision_id in (entry['left_case_id'],entry['right_case_id']) and
                   judgment.principle_id == entry['principle_id'] for entry in report['rows']):
            raise PersistenceError('REFERENCE_MISMATCH', 'comparison lacks exact case and principle')
        data = {'record_type':'failure_followup','schema_version':'1.0','project_id':project_id,
                'followup_id':followup_id,'attribution_id':attribution_id,'attribution_digest':attribution_digest,
                'comparison_id':comparison_id,'comparison_digest':comparison_digest,'actor_id':actor_id,
                'observation':observation,'classification':'reviewable_observation','evaluation_kind':'reanalysis_of_existing_runs','split':'test',
                'training_allowed':False,'policy_digest':policy.digest_sha256}
        try:
            _save(connection, project_id, followup_id, 'failure_followup', data)
        except sqlite3.IntegrityError as exc:
            raise PersistenceError('DUPLICATE_ENTITY', 'failure followup already exists') from exc
        store._gov_bump(connection, row)
    return data


def get_failure_followup(store, *, project_id, followup_id, actor_id):
    """Read a followup while its authorization and referenced artifacts remain valid."""
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        policy = store._gov_policy(connection, project_id)
        if not policy.permits(actor_id, 'read_evaluation', 'eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read failure followup')
        item = _load(connection, project_id, followup_id, 'failure_followup')
        if item['policy_digest'] != policy.digest_sha256:
            raise PersistenceError('STALE_REVISION', 'followup policy changed')
        attribution = _load(connection, project_id, item['attribution_id'], 'failure_attribution')
        if attribution.digest_sha256 != item['attribution_digest']:
            raise PersistenceError('CORRUPT_RECORD', 'followup attribution differs')
        validate_attribution(store, connection, attribution)
        from .review import require_approved
        require_approved(store, connection, project_id, item['attribution_id'], item['attribution_digest'], 'failure_attribution')
    from .comparison import get_paired_comparison
    report = get_paired_comparison(store, project_id=project_id, comparison_id=item['comparison_id'], actor_id=actor_id)
    if canonical_sha256(report) != item['comparison_digest']:
        raise PersistenceError('STALE_REVISION', 'followup comparison changed')
    return item


def list_failure_followups(store, *, project_id, actor_id, attribution_id=None):
    """List project-scoped followups, revalidating each reference on read."""
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        if not store._gov_policy(connection, project_id).permits(actor_id, 'read_evaluation', 'eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read failure followups')
        identifiers = [row['artifact_id'] for row in connection.execute(
            "SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='failure_followup' ORDER BY artifact_id", (project_id,))]
    result = tuple(get_failure_followup(store, project_id=project_id, followup_id=identifier, actor_id=actor_id) for identifier in identifiers)
    return tuple(item for item in result if attribution_id is None or item['attribution_id'] == attribution_id)


def list_failures(store, *, project_id, actor_id, run_id=None, category=None, split=None, case_revision_id=None, review_status=None):
    """Query project-scoped hypotheses without inferring authority or causality."""
    with store._read_transaction() as connection:
        store._require_project_row(connection, project_id)
        if not store._gov_policy(connection, project_id).permits(actor_id, 'read_evaluation', 'eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read failure attributions')
        records = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='failure_attribution' ORDER BY artifact_id", (project_id,)).fetchall()
        result = []
        for row in records:
            item = _load(connection, project_id, row['artifact_id'], 'failure_attribution')
            if run_id is not None and item.run_id != run_id or category is not None and item.category != category or split is not None and item.split != split:
                continue
            validate_attribution(store, connection, item)
            if case_revision_id is not None:
                judgment_row = connection.execute('SELECT * FROM principle_judgments WHERE project_id=? AND judgment_id=?', (project_id,item.judgment_id)).fetchone()
                if judgment_row is None:
                    raise PersistenceError('CORRUPT_RECORD', 'judgment missing')
                if store._decode_judgment_row('principle_judgments', project_id, judgment_row).case_revision_id != case_revision_id:
                    continue
            reviews = connection.execute('SELECT canonical_json,digest_sha256 FROM evaluation_reviews WHERE project_id=? AND target_id=? ORDER BY sequence DESC', (project_id,item.attribution_id)).fetchall()
            status = 'unreviewed'
            if reviews:
                raw = bytes(reviews[0]['canonical_json'])
                if sha256_bytes(raw) != reviews[0]['digest_sha256']:
                    raise PersistenceError('CORRUPT_RECORD', 'review digest mismatch')
                review = parse_json_object(raw)
                if review['target_digest'] != item.digest_sha256 or review['target_type'] != 'failure_attribution':
                    raise PersistenceError('CORRUPT_RECORD', 'review target differs')
                status = review['decision'] if review['policy_digest'] == store._gov_policy(connection,project_id).digest_sha256 else 'stale'
            if review_status is None or review_status == status:
                result.append((item,status))
        return tuple(result)
