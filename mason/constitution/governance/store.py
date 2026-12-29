"""SQLite local governance operations. No remote authentication is implied."""
from __future__ import annotations

import sqlite3
from dataclasses import replace
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_id, require_text
from ..core.models import (CandidateStatus, ConflictStatus, DecisionAction, DecisionTargetType,
    DraftStatus, PolicyReference, RelationStatus, ReviewDecision)
from ..persistence.errors import PersistenceError, PersistenceErrorCode
from .models import GovernancePolicy, ReviewTask

_TARGETS = {'candidate': 'candidates', 'principle_revision': 'revisions', 'relation': 'relations',
            'conflict': 'conflicts', 'draft': 'drafts'}
_MODULE_TARGETS = frozenset({'module_manifest', 'composition_policy', 'composition_rule',
                             'composition_view', 'language_variant'})


def _error(message, code='GOVERNANCE_DENIED'):
    raise PersistenceError(code, message)


class GovernanceStoreMixin:
    def _gov_policy(self, connection, project_id):
        row = connection.execute('SELECT canonical_json, policy_digest FROM governance_policies WHERE project_id=? ORDER BY sequence DESC LIMIT 1', (project_id,)).fetchone()
        if row is None: _error('project has no executable governance policy', 'GOVERNANCE_NOT_CONFIGURED')
        raw = bytes(row['canonical_json'])
        if sha256_bytes(raw) != row['policy_digest']: _error('policy digest mismatch', 'CORRUPT_RECORD')
        policy = GovernancePolicy.from_dict(parse_json_object(raw))
        if canonical_json_bytes(policy.to_dict()) != raw or policy.project_id != project_id: _error('invalid policy', 'CORRUPT_RECORD')
        return policy

    def get_governance_policy(self, project_id):
        return self._gov_policy(self._ensure_open(), project_id)

    def _gov_bump(self, connection, project_row):
        cursor = connection.execute('UPDATE projects SET revision=revision+1, updated_at=? WHERE project_id=? AND revision=?',
                                    (self._clock(), project_row['project_id'], project_row['revision']))
        if cursor.rowcount != 1: _error('project changed', 'STALE_REVISION')
        row = self._require_project_row(connection, project_row['project_id'])
        return self._state_from_row(connection, self, row)

    def _gov_event(self, connection, project_id, event_id, task_id, actor_id, event_type, details):
        for value in (event_id, actor_id): require_id(value, 'event reference')
        seq = connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM governance_events WHERE project_id=?', (project_id,)).fetchone()[0]
        payload = {'event_id':event_id,'project_id':project_id,'task_id':task_id,'actor_id':actor_id,
                   'event_type':event_type,'timestamp_utc':self._clock(),'details':details}
        raw = canonical_json_bytes(payload)
        try:
            connection.execute('INSERT INTO governance_events(project_id,event_id,task_id,sequence,actor_id,event_type,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?,?,?)',
                               (project_id,event_id,task_id,seq,actor_id,event_type,raw,sha256_bytes(raw)))
        except sqlite3.IntegrityError as exc: _error(str(exc), 'DUPLICATE_ENTITY')

    def configure_governance(self, policy, *, actor_id, event_id, expected_revision):
        if not isinstance(policy, GovernancePolicy) or actor_id != policy.configured_by: _error('policy configurator must be the selected actor')
        with self._transaction() as connection:
            row = self._require_project_row(connection, policy.project_id)
            self._validate_expected(connection,row,expected_revision,None)
            previous = connection.execute('SELECT 1 FROM governance_policies WHERE project_id=?', (policy.project_id,)).fetchone()
            if previous:
                old = self._gov_policy(connection,policy.project_id)
                if 'maintainer' not in old.roles_for(actor_id): _error('policy changes require existing maintainer')
                if old.policy_id != policy.policy_id: _error('policy update needs same id')
                prior_rows=connection.execute('SELECT canonical_json FROM governance_policies WHERE project_id=?',(policy.project_id,)).fetchall()
                if any(GovernancePolicy.from_dict(parse_json_object(x['canonical_json'])).version == policy.version for x in prior_rows): _error('policy version already exists','DUPLICATE_ENTITY')
            elif 'maintainer' not in policy.roles_for(actor_id): _error('bootstrap actor must be a maintainer')
            seq = connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM governance_policies WHERE project_id=?', (policy.project_id,)).fetchone()[0]
            try:
                connection.execute('INSERT INTO governance_policies(project_id,sequence,policy_digest,canonical_json) VALUES(?,?,?,?)',
                    (policy.project_id,seq,policy.digest_sha256,canonical_json_bytes(policy.to_dict())))
            except sqlite3.IntegrityError as exc: _error(str(exc), 'DUPLICATE_ENTITY')
            self._gov_event(connection,policy.project_id,event_id,None,actor_id,'policy_configured',{'policy_digest':policy.digest_sha256})
            return self._gov_bump(connection,row)

    def _gov_target(self, connection, project_id, target_type, target_id):
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        if target_type == 'training_candidate':
            from ..training_data.repository import validate_candidate
            candidate = validate_candidate(self, connection, project_id, target_id)
            return candidate, candidate.digest_sha256, None
        if target_type == 'training_dataset':
            from ..training_data.datasets import validate_dataset
            manifest = validate_dataset(self, connection, project_id, target_id)
            return manifest, manifest.digest_sha256, None
        if target_type == 'graph_selection':
            from ..evaluation.repository import _load
            from ..graph.frozen_selection import validate_selection
            value = _load(connection, project_id, target_id, 'graph_selection')
            validate_selection(self, connection, value)
            return value, value.digest_sha256, None
        if target_type == 'formalization':
            from ..formalization.service import load, validate_current
            value = load(connection, project_id, target_id)
            validate_current(self, connection, value)
            return value, value.digest_sha256, None
        if target_type in _MODULE_TARGETS:
            return self._module_target(connection, project_id, target_type, target_id)
        if target_type == 'ablation_spec':
            from ..evaluation.repository import _load
            from ..evaluation.ablation import validate_ablation
            value = _load(connection, project_id, target_id, 'ablation_spec')
            validate_ablation(self, connection, value)
            return value, value.digest_sha256, None
        if target_type == 'pre_split_alignment':
            from ..evaluation.repository import _load
            from ..evaluation.pre_split_alignment import validate_pre_split_alignment
            value = _load(connection, project_id, target_id, 'pre_split_alignment')
            validate_pre_split_alignment(self, connection, value)
            return value, value.digest_sha256, None
        if target_type == 'case_alignment':
            from ..evaluation.repository import _load
            from ..evaluation.alignment import validate_alignment
            value = _load(connection, project_id, target_id, 'case_alignment')
            validate_alignment(self, connection, value)
            return value, value.digest_sha256, None
        if target_type == 'failure_attribution':
            from ..evaluation.repository import _load
            from ..evaluation.failures import validate_attribution
            value = _load(connection, project_id, target_id, 'failure_attribution')
            validate_attribution(self, connection, value)
            return value, value.digest_sha256, None
        if target_type in ('eval_case','eval_rubric'):
            from ..evaluation.repository import _load, validate_current
            kind='test_case_revision' if target_type=='eval_case' else 'case_rubric'
            value=_load(connection,project_id,target_id,kind)
            validate_current(self,connection,value)
            return value,value.digest_sha256,None
        if target_type == 'active_inquiry':
            from ..active_learning.models import ActiveInquiry
            from ..active_learning.pool import _load, validate_inquiry
            data = _load(connection, 'active_inquiries', 'inquiry_id', project_id, target_id)
            inquiry = ActiveInquiry.from_dict(data)
            validate_inquiry(self, connection, inquiry)
            return inquiry, inquiry.digest_sha256, None
        if target_type == 'task':
            target,row=self._gov_task(connection,project_id,target_id)
            return target, canonical_sha256({'task':target.to_dict(),'state':row['state'],'assigned_actor':row['assigned_actor']}), None
        if target_type == 'normalization_suggestion':
            suggestion = self._gov_normalization_target(connection, project_id, target_id)
            return suggestion, canonical_sha256(suggestion.to_dict()), None
        if target_type == 'case':
            from .artifacts import CaseDecision
            case=self._gov_artifact(connection,project_id,target_id,CaseDecision)
            if case.policy_digest != self._gov_policy(connection,project_id).digest_sha256: _error('case policy changed','STALE_REVISION')
            all_revisions=self._fetch_all(connection,_SPECS_BY_APPEND_ATTR['revisions'],project_id)
            refs=dict(case.revision_refs)
            by_id={r.revision_id:r for r in all_revisions}
            if any(rid not in by_id or canonical_sha256(by_id[rid].to_dict()) != digest for rid,digest in refs.items()): _error('case revision changed','STALE_REVISION')
            if any(r.parent_revision_id in refs for r in all_revisions): _error('case revision is historical','STALE_REVISION')
            return case, canonical_sha256(case.to_dict()), None
        if target_type not in _TARGETS: _error('unsupported task target')
        spec = _SPECS_BY_APPEND_ATTR[_TARGETS[target_type]]
        row = self._entity_row(connection,spec,project_id,(target_id,))
        if row is None: _error('target not found','ENTITY_NOT_FOUND')
        value=self._load_spec_entity_from_row(spec,row)
        if target_type == 'principle_revision' and any(r.parent_revision_id == target_id for r in self._fetch_all(connection,spec,project_id)):
            _error('principle revision is historical','STALE_REVISION')
        if target_type in ('relation', 'conflict', 'draft'):
            if target_type == 'relation':
                referenced = {value.from_revision_id, value.to_revision_id}
            elif target_type == 'conflict':
                referenced = set(value.revision_ids)
            else:
                referenced = {item.revision_id for item in value.manifest}
            revisions = self._fetch_all(connection, _SPECS_BY_APPEND_ATTR['revisions'], project_id)
            if any(revision.parent_revision_id in referenced for revision in revisions):
                _error('target references historical principle revisions', 'STALE_REVISION')
        return value, row['digest_sha256'], spec

    def create_review_task(self, task, *, event_id, expected_revision):
        if not isinstance(task, ReviewTask): _error('invalid task')
        with self._transaction() as connection:
            row = self._require_project_row(connection,task.project_id)
            self._validate_expected(connection,row,expected_revision,None)
            policy = self._gov_policy(connection,task.project_id)
            if not policy.roles_for(task.created_by): _error('actor is not assigned')
            if task.snapshot_digest != self._state_digest(connection,row): _error('task snapshot changed','STALE_REVISION')
            if policy.digest_sha256 != task.policy_digest: _error('policy changed','STALE_REVISION')
            self._gov_check_task_sources(connection, task)
            _, digest, _ = self._gov_target(connection,task.project_id,task.target_type,task.target_id)
            expected_evidence=self._gov_target_evidence(connection,task.project_id,task.target_type,task.target_id)
            if set(task.evidence_refs) != set(expected_evidence) or set(task.source_ids) != {x[0] for x in expected_evidence}: _error('task omits or alters target evidence','REFERENCE_MISMATCH')
            if digest != task.target_digest: _error('target changed','STALE_REVISION')
            if task.target_type == 'active_inquiry':
                from ..active_learning.pool import _load
                rounds=connection.execute('SELECT round_id FROM active_rounds WHERE project_id=?',(task.project_id,)).fetchall()
                event_rows=connection.execute('SELECT canonical_json,digest_sha256 FROM active_events WHERE project_id=?',(task.project_id,)).fetchall()
                cancelled=set()
                for event_row in event_rows:
                    raw=bytes(event_row['canonical_json'])
                    if sha256_bytes(raw)!=event_row['digest_sha256']: _error('active event digest mismatch','CORRUPT_RECORD')
                    event=parse_json_object(raw)
                    if event.get('record_type')=='active_round_cancelled': cancelled.add(event['round_id'])
                eligible=False
                for r in rounds:
                    round_id=r['round_id']
                    if round_id in cancelled: continue
                    expected_id='active-task-'+canonical_sha256({'round':round_id,'inquiry':task.target_id})
                    if task.task_id==expected_id and any(item['inquiry_id']==task.target_id and item['inquiry_digest']==digest for item in
                            _load(connection,'active_rounds','round_id',task.project_id,round_id)['selected']):
                        eligible=True; break
                if not eligible: _error('active inquiry is not selected in an active round','REFERENCE_MISMATCH')
            try:
                connection.execute('INSERT INTO governance_tasks(project_id,task_id,target_type,target_id,target_digest,policy_digest,canonical_json,state) VALUES(?,?,?,?,?,?,?,?)',
                    (task.project_id,task.task_id,task.target_type,task.target_id,task.target_digest,task.policy_digest,canonical_json_bytes(task.to_dict()),'queued'))
            except sqlite3.IntegrityError as exc: _error(str(exc),'DUPLICATE_ENTITY')
            self._gov_event(connection,task.project_id,event_id,task.task_id,task.created_by,'queued',{'target_digest':digest,'policy_digest':policy.digest_sha256})
            return self._gov_bump(connection,row)

    def _gov_task(self, connection, project_id, task_id):
        row = connection.execute('SELECT * FROM governance_tasks WHERE project_id=? AND task_id=?', (project_id,task_id)).fetchone()
        if row is None: _error('task not found','ENTITY_NOT_FOUND')
        task = ReviewTask.from_dict(parse_json_object(row['canonical_json']))
        if (task.project_id,task.task_id,task.target_type,task.target_id,task.target_digest,task.policy_digest) != (project_id,task_id,row['target_type'],row['target_id'],row['target_digest'],row['policy_digest']): _error('corrupt task','CORRUPT_RECORD')
        return task,row

    def get_review_task(self, project_id, task_id):
        task,row = self._gov_task(self._ensure_open(),project_id,task_id)
        return task, row['state'], row['assigned_actor']

    def list_review_tasks(self, project_id, *, state=None):
        conn = self._ensure_open()
        rows = conn.execute('SELECT task_id FROM governance_tasks WHERE project_id=? ORDER BY task_id', (project_id,)).fetchall()
        items = tuple(self.get_review_task(project_id,r['task_id']) for r in rows)
        return tuple(x for x in items if state is None or x[1] == state)

    def list_governance_events(self, project_id, *, task_id=None):
        rows = self._ensure_open().execute('SELECT * FROM governance_events WHERE project_id=? ORDER BY sequence',(project_id,)).fetchall()
        result=[]
        for row in rows:
            if task_id is not None and row['task_id'] != task_id: continue
            raw=bytes(row['canonical_json'])
            if sha256_bytes(raw) != row['digest_sha256']: _error('event digest mismatch','CORRUPT_RECORD')
            result.append(parse_json_object(raw))
        return tuple(result)

    def transition_review_task(self, project_id, task_id, *, actor_id, event_id, action, reason, expected_revision):
        require_text(reason,'reason',max_length=5000)
        with self._transaction() as connection:
            row = self._require_project_row(connection,project_id)
            self._validate_expected(connection,row,expected_revision,None)
            policy = self._gov_policy(connection,project_id)
            task, item = self._gov_task(connection,project_id,task_id)
            if task.policy_digest != policy.digest_sha256: _error('task policy changed','STALE_REVISION')
            self._gov_check_task_sources(connection, task)
            self._gov_check_task_consent(connection,task,actor_id)
            _, digest, _ = self._gov_target(connection,project_id,task.target_type,task.target_id)
            if digest != task.target_digest: _error('task target changed','STALE_REVISION')
            roles=set(policy.roles_for(actor_id))
            review_actions={'approve','reject','confirm_conflict','open_conflict','dismiss_conflict','resolve_conflict','activate_relation','validate_draft','assign_authority','answer_inquiry','authorize_composition'}
            if not any(t == task.target_type and a in review_actions and roles.intersection(allowed) for a,t,allowed in policy.permissions): _error('actor cannot review this target')
            if policy.separate_author and (actor_id == task.created_by or actor_id in self._gov_target_authors(connection,task)):
                _error('known author or task creator cannot review own work')
            if policy.separate_author and task.target_type == 'active_inquiry':
                inquiry,_,_=self._gov_target(connection,project_id,'active_inquiry',task.target_id)
                token=canonical_sha256({'project_id':project_id,'actor':actor_id})
                if token in inquiry.participant_tokens:
                    _error('a participant cannot review their own inquiry')
            state, assigned = item['state'], item['assigned_actor']
            if action == 'claim' and state == 'queued': new_state,assigned = 'claimed',actor_id
            elif action == 'defer' and state == 'claimed' and assigned == actor_id: new_state = 'deferred'
            elif action == 'resume' and state == 'deferred' and assigned == actor_id: new_state = 'claimed'
            else: _error('invalid task transition or actor','INVALID_TRANSITION')
            connection.execute('UPDATE governance_tasks SET state=?, assigned_actor=? WHERE project_id=? AND task_id=?', (new_state,assigned,project_id,task_id))
            self._gov_event(connection,project_id,event_id,task_id,actor_id,action,{'reason':reason})
            return self._gov_bump(connection,row)

    def begin_candidate_review(self, project_id, candidate_id, *, actor_id, event_id, expected_revision):
        """Move a proposed candidate into review before creating a decision task."""
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        with self._transaction() as connection:
            row = self._require_project_row(connection, project_id)
            self._validate_expected(connection, row, expected_revision, None)
            policy = self._gov_policy(connection, project_id)
            if not (policy.permits(actor_id, 'approve', 'candidate') or
                    policy.permits(actor_id, 'reject', 'candidate')):
                _error('actor cannot prepare candidate review')
            candidate, digest, spec = self._gov_target(connection, project_id, 'candidate', candidate_id)
            if candidate.status is not CandidateStatus.PROPOSED:
                _error('candidate is not proposed', 'INVALID_TRANSITION')
            updated = replace(candidate, status=CandidateStatus.UNDER_REVIEW)
            self._check_replacement_transition(candidate, updated)
            self._gov_write_core(connection, project_id, spec, updated,
                append=False, project_revision=row['revision']+1)
            self._gov_event(connection, project_id, event_id, None, actor_id,
                'candidate_review_started', {'candidate_id': candidate_id,
                    'previous_digest': digest, 'policy_digest': policy.digest_sha256})
            return self._gov_bump(connection, row)

    def _gov_guard_batch(self, connection, project_id, batch):
        """Deny protected writes through the legacy direct commit interface."""
        if not connection.execute('SELECT 1 FROM governance_policies WHERE project_id=? LIMIT 1',(project_id,)).fetchone():
            return
        if (batch.draft_compositions or batch.intrinsic_reports) and not getattr(self, '_allow_synthesis_commit', False):
            _error('synthesis artifacts require the synthesis service')
        if batch.decisions:
            _error('decisions must use the governed review command')
        for candidate in batch.candidates + batch.replace_candidates:
            if candidate.status in (CandidateStatus.APPROVED, CandidateStatus.REJECTED):
                _error('candidate disposition requires governed review')
        for revision in batch.revisions:
            if revision.parent_revision_id is not None or revision.review_status.value in ('approved','rejected') or revision.authority_ref is not None:
                _error('revision edits, approval and authority require governed review')
        if batch.replace_relations:
            _error('relation changes require governed review')
        for relation in batch.relations:
            if relation.status is not RelationStatus.PROPOSED:
                _error('new relations must remain proposed until governed review')
        if batch.replace_conflicts:
            _error('conflict changes require governed review')
        for conflict in batch.conflicts:
            if conflict.status is not ConflictStatus.SUSPECTED:
                _error('conflict disposition requires governed review')
        for draft in batch.drafts + batch.replace_drafts:
            if draft.status in (DraftStatus.VALIDATED,DraftStatus.READY_FOR_RATIFICATION):
                _error('draft validation requires governed review')
        if batch.replace_drafts:
            from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
            spec = _SPECS_BY_APPEND_ATTR['drafts']
            for draft in batch.replace_drafts:
                row = self._entity_row(connection, spec, project_id, (draft.draft_id,))
                if row is not None:
                    previous = self._load_spec_entity_from_row(spec, row)
                    if previous.status in (DraftStatus.VALIDATED, DraftStatus.READY_FOR_RATIFICATION):
                        _error('validated draft changes require governed review')

    def _gov_write_core(self, connection, project_id, spec, entity, *, append, project_revision):
        from ..persistence.sqlite import _entity_key_values, _event_entity_id
        raw, digest = self._serialize_entity(entity)
        keys = _entity_key_values(spec,entity)
        seq = connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM project_events WHERE project_id=?',(project_id,)).fetchone()[0]
        now = self._clock()
        if append:
            columns = ','.join(spec.key_columns)
            marks = ','.join('?' for _ in keys)
            try:
                connection.execute(f'INSERT INTO {spec.table}(project_id,{columns},sequence,digest_sha256,canonical_json,recorded_at) VALUES(?,{marks},?,?,?,?)',
                    (project_id,*keys,seq,digest,raw,now))
            except sqlite3.IntegrityError as exc: _error(str(exc),'DUPLICATE_ENTITY')
        else:
            where = ' AND '.join(f'{col}=?' for col in spec.key_columns)
            cursor = connection.execute(f'UPDATE {spec.table} SET sequence=?, digest_sha256=?, canonical_json=?, recorded_at=? WHERE project_id=? AND {where}',
                (seq,digest,raw,now,project_id,*keys))
            if cursor.rowcount != 1: _error('target disappeared','STALE_REVISION')
        connection.execute('INSERT INTO project_events(project_id,sequence,revision,action,entity_type,entity_id,digest_sha256,recorded_at) VALUES(?,?,?,?,?,?,?,?)',
            (project_id,seq,project_revision,'append' if append else 'replace',spec.entity_type,_event_entity_id(spec,entity),digest,now))

    def _gov_validate_snapshot(self, connection, project_id, project_row):
        from ..persistence.sqlite import _SPECS
        from ..core.validation import ConstitutionSnapshot, validate_snapshot
        from ..core.diagnostics import DiagnosticSeverity
        maps = {s.table:self._fetch_all(connection,s,project_id) for s in _SPECS if s.in_snapshot}
        snapshot = ConstitutionSnapshot(project=self._decode_project(project_row),
            principles=maps['principle_identities'],candidates=maps['candidates'],
            revisions=maps['principle_revisions'],relations=maps['relations'],
            conflicts=maps['conflicts'],decisions=maps['review_decisions'],drafts=maps['constitution_drafts'])
        if any(x.severity is DiagnosticSeverity.ERROR for x in validate_snapshot(snapshot)):
            _error('governed decision would invalidate snapshot','INVALID_AGGREGATE')

    def submit_review(self, project_id, task_id, *, actor_id, event_id, action,
                      justification, expected_revision, new_revision_id=None, parent_decision_id=None, authority_ref=None):
        """Authorize, decide, mutate and audit atomically under a write lock."""
        from ..core.models import ReviewStatus
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        require_text(justification,'justification',max_length=5000)
        require_id(event_id,'event_id')
        if authority_ref is not None and action != 'assign_authority': _error('authority reference requires explicit assignment')
        with self._transaction() as connection:
            project_row = self._require_project_row(connection,project_id)
            self._validate_expected(connection,project_row,expected_revision,None)
            policy = self._gov_policy(connection,project_id)
            task, row = self._gov_task(connection,project_id,task_id)
            if row['state'] != 'claimed' or row['assigned_actor'] != actor_id: _error('task must be claimed by actor')
            if policy.digest_sha256 != task.policy_digest: _error('task policy changed','STALE_REVISION')
            self._gov_check_task_sources(connection, task)
            self._gov_check_task_consent(connection,task,actor_id)
            if policy.separate_author and (task.created_by == actor_id or actor_id in self._gov_target_authors(connection,task)):
                _error('known author or task creator cannot review own work')
            if not policy.permits(actor_id,action,task.target_type): _error('policy denies action and target')
            target, digest, spec = self._gov_target(connection,project_id,task.target_type,task.target_id)
            if digest != task.target_digest: _error('task target changed','STALE_REVISION')
            allowed = next(roles for a,t,roles in policy.permissions if a == action and t == task.target_type)
            role = sorted(set(policy.roles_for(actor_id)).intersection(allowed))[0]
            action_map = {'approve':DecisionAction.APPROVE,'reject':DecisionAction.REJECT,
                          'resolve_conflict':DecisionAction.RESOLVE_CONFLICT,'confirm_conflict':DecisionAction.MODIFY,
                          'open_conflict':DecisionAction.MODIFY,'dismiss_conflict':DecisionAction.REJECT,
                          'activate_relation':DecisionAction.APPROVE,'assign_authority':DecisionAction.ASSIGN_AUTHORITY,'validate_draft':DecisionAction.VALIDATE_DRAFT,
                          'authorize_composition':DecisionAction.AUTHORIZE_COMPOSITION}
            if action not in action_map: _error('unsupported review action')
            validated_report = None
            target_id = task.target_id
            if task.target_type == 'principle_revision':
                if action not in ('approve','reject','assign_authority') or new_revision_id is None: _error('new revision id is required')
                if action == 'assign_authority': require_id(authority_ref,'authority_ref')
                elif authority_ref is not None: _error('authority reference requires assign_authority')
                require_id(new_revision_id,'new_revision_id')
                target_id = new_revision_id
            if parent_decision_id is not None:
                prior_row=self._entity_row(connection,_SPECS_BY_APPEND_ATTR['decisions'],project_id,(parent_decision_id,))
                if prior_row is None: _error('parent decision missing','ENTITY_NOT_FOUND')
                prior=self._load_spec_entity_from_row(_SPECS_BY_APPEND_ATTR['decisions'],prior_row)
                if prior.target_type.value != task.target_type or prior.target_id != task.target_id: _error('parent decision targets another object','REFERENCE_MISMATCH')
            decision = ReviewDecision(event_id=event_id,project_id=project_id,actor_id=actor_id,actor_role=role,
                timestamp_utc=self._clock(),target_type=DecisionTargetType(task.target_type),target_id=target_id,
                action=action_map[action],justification=justification,
                expected_revision_id=target_id if task.target_type == 'principle_revision' else None,
                parent_event_id=parent_decision_id,
                policy_ref=PolicyReference(policy_id=policy.policy_id,version=policy.version,digest_sha256=policy.digest_sha256))
            if task.target_type in _MODULE_TARGETS and action in ('approve', 'reject', 'authorize_composition'):
                if action == 'authorize_composition' and task.target_type != 'composition_view':
                    _error('composition authority only applies to composition_view')
                new = None
            elif task.target_type in ('normalization_suggestion', 'case', 'task') and action in ('approve','reject'):
                new = None
            elif task.target_type == 'candidate' and action in ('approve','reject'):
                new = replace(target,status=CandidateStatus.APPROVED if action == 'approve' else CandidateStatus.REJECTED)
            elif task.target_type == 'relation' and action == 'activate_relation':
                if target.status is not RelationStatus.PROPOSED: _error('only proposed relations can be activated','INVALID_TRANSITION')
                new = replace(target,status=RelationStatus.ACTIVE,supporting_decision_id=event_id)
            elif task.target_type == 'conflict' and action in ('confirm_conflict','open_conflict','dismiss_conflict'):
                target_status={'confirm_conflict':ConflictStatus.CONFIRMED,'open_conflict':ConflictStatus.OPEN,'dismiss_conflict':ConflictStatus.DISMISSED}[action]
                new = replace(target,status=target_status)
            elif task.target_type == 'conflict' and action == 'resolve_conflict':
                new = replace(target,status=ConflictStatus.RESOLVED,resolution_summary=justification,
                              resolution_decision_ids=target.resolution_decision_ids+(event_id,))
            elif task.target_type == 'draft' and action == 'validate_draft':
                from ..synthesis.validation import require_current_intrinsic_report
                validated_report = require_current_intrinsic_report(self, connection, project_id, target,
                    allowed_statuses=("reviewable", "validated", "ready_for_ratification"))
                new = replace(target,status=DraftStatus.VALIDATED,decision_ids=target.decision_ids+(event_id,))
            elif task.target_type == 'principle_revision' and action in ('approve','reject','assign_authority'):
                status={'approve':ReviewStatus.APPROVED,'reject':ReviewStatus.REJECTED,'assign_authority':ReviewStatus.PROPOSED}[action]
                new = replace(target,revision_id=new_revision_id,parent_revision_id=target.revision_id,
                    review_status=status, authority_ref=authority_ref if action == 'assign_authority' else target.authority_ref,
                    review_decision_ids=(event_id,))
            else:
                _error('action is incompatible with target')
            is_revision = task.target_type == 'principle_revision'
            revalidation = (task.target_type == 'draft' and action == 'validate_draft' and
                            target.status in (DraftStatus.VALIDATED, DraftStatus.READY_FOR_RATIFICATION))
            if new is not None and not is_revision and not revalidation: self._check_replacement_transition(target,new)
            self._gov_write_core(connection,project_id,_SPECS_BY_APPEND_ATTR['decisions'],decision,
                                 append=True,project_revision=project_row['revision']+1)
            if new is not None:
                self._gov_write_core(connection,project_id,spec,new,append=is_revision,project_revision=project_row['revision']+1)
            if is_revision and new is not None:
                from .artifacts import EditorialTransformation, StatementInput
                inherited = self._gov_revision_statements(connection, project_id, (target.revision_id,))
                statements = tuple(self._gov_artifact(connection, project_id, sid, StatementInput)
                                   for sid in sorted(inherited))
                transformation = EditorialTransformation(project_id=project_id,
                    transformation_id='review-'+canonical_sha256({'project_id':project_id,'event_id':event_id}),
                    actor_id=actor_id, operation='review',
                    reason=justification, policy_digest=policy.digest_sha256,
                    input_revisions=((target.revision_id, digest),),
                    input_statements=tuple((item.statement_id, item.digest_sha256) for item in statements),
                    output_revisions=((new.revision_id, canonical_sha256(new.to_dict())),),
                    relation_ids=())
                self._gov_append_artifact(connection, project_id, transformation.transformation_id, transformation)
            self._gov_validate_snapshot(connection,project_id,project_row)
            connection.execute('UPDATE governance_tasks SET state=? WHERE project_id=? AND task_id=?',('decided',project_id,task_id))
            details = {'action':action,'target_digest':digest,'policy_digest':policy.digest_sha256,'decision_id':event_id}
            if task.target_type in _MODULE_TARGETS:
                details['module_target_type'] = task.target_type
                details['module_target_id'] = task.target_id
            if validated_report is not None:
                details['intrinsic_report_id'] = validated_report.report_id
                details['intrinsic_report_sha256'] = canonical_sha256(validated_report.to_dict())
                details['draft_content_sha256'] = validated_report.draft_content_sha256
            self._gov_event(connection,project_id,event_id,task_id,actor_id,'decided', details)
            return self._gov_bump(connection,project_row)

    def _gov_artifact(self, connection, project_id, artifact_id, cls):
        row = connection.execute('SELECT * FROM governance_artifacts WHERE project_id=? AND artifact_id=?', (project_id,artifact_id)).fetchone()
        if row is None: _error('governance artifact not found','ENTITY_NOT_FOUND')
        raw=bytes(row['canonical_json'])
        if row['artifact_type'] != cls.RECORD_TYPE or sha256_bytes(raw) != row['digest_sha256']: _error('artifact digest or type mismatch','CORRUPT_RECORD')
        value=cls.from_dict(parse_json_object(raw))
        if value.project_id != project_id or canonical_json_bytes(value.to_dict()) != raw: _error('invalid governance artifact','CORRUPT_RECORD')
        return value

    def _gov_append_artifact(self, connection, project_id, artifact_id, artifact):
        seq=connection.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM governance_artifacts WHERE project_id=?',(project_id,)).fetchone()[0]
        raw=canonical_json_bytes(artifact.to_dict())
        try:
            connection.execute('INSERT INTO governance_artifacts(project_id,artifact_id,artifact_type,sequence,canonical_json,digest_sha256) VALUES(?,?,?,?,?,?)',
                (project_id,artifact_id,artifact.RECORD_TYPE,seq,raw,sha256_bytes(raw)))
        except sqlite3.IntegrityError as exc: _error(str(exc),'DUPLICATE_ENTITY')

    def record_statement(self, statement, *, actor_id, event_id, expected_revision):
        from .artifacts import StatementInput
        if not isinstance(statement,StatementInput) or statement.actor_id != actor_id: _error('statement actor mismatch')
        with self._transaction() as connection:
            row=self._require_project_row(connection,statement.project_id)
            self._validate_expected(connection,row,expected_revision,None)
            policy=self._gov_policy(connection,statement.project_id)
            if not policy.permits(actor_id,'submit_statement','statement'): _error('policy denies contribution')
            if statement.parent_statement_id:
                parent=self._gov_artifact(connection,statement.project_id,statement.parent_statement_id,StatementInput)
                if parent.actor_id != actor_id: _error('only author can revise statement')
                if self._gov_statement_descendants(connection,statement.project_id,parent.statement_id): _error('statement parent is not current','STALE_REVISION')
            self._gov_append_artifact(connection,statement.project_id,statement.statement_id,statement)
            self._gov_event(connection,statement.project_id,event_id,None,actor_id,'statement_recorded',
                            {'statement_id':statement.statement_id,'digest':statement.digest_sha256,'policy_digest':policy.digest_sha256})
            return self._gov_bump(connection,row)

    def get_statement(self, project_id, statement_id, *, actor_id):
        from .artifacts import StatementInput
        conn=self._ensure_open()
        policy=self._gov_policy(conn,project_id)
        statement=self._gov_artifact(conn,project_id,statement_id,StatementInput)
        if not policy.roles_for(actor_id): _error('actor is not assigned')
        self._gov_check_statement_visibility(conn,statement,actor_id)
        return statement

    def apply_editorial_transformation(self, project_id, *, actor_id, event_id, transformation_id,
            operation, reason, input_revision_ids, statement_ids, new_identities, new_revisions, expected_revision):
        from .artifacts import StatementInput, EditorialTransformation
        from ..core.models import PrincipleIdentity, PrincipleRevision, Relation, RelationKind, ReviewStatus
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        require_text(reason,'reason',max_length=5000)
        require_id(transformation_id,'transformation_id')
        if any(type(x) is not tuple for x in (input_revision_ids,statement_ids,new_identities,new_revisions)): _error('editorial inputs must be tuples')
        if len(set(input_revision_ids)) != len(input_revision_ids) or len(set(statement_ids)) != len(statement_ids): _error('duplicate editorial input')
        counts=(len(input_revision_ids),len(new_revisions))
        if not ((operation in ('rewrite','translate') and counts == (1,1)) or
                (operation == 'merge' and counts[0] >= 2 and counts[1] == 1) or
                (operation == 'split' and counts[0] == 1 and counts[1] >= 2) or
                (operation == 'exclude' and counts[0] >= 1 and counts[1] == 0)):
            _error('operation and input/output counts differ')
        if any(not isinstance(x,PrincipleIdentity) or x.project_id != project_id for x in new_identities) or any(not isinstance(x,PrincipleRevision) or x.project_id != project_id for x in new_revisions): _error('invalid output project or type')
        with self._transaction() as connection:
            row=self._require_project_row(connection,project_id)
            self._validate_expected(connection,row,expected_revision,None)
            policy=self._gov_policy(connection,project_id)
            if not policy.permits(actor_id,'edit','principle_revision'): _error('policy denies editorial change')
            input_revisions=[]
            for revision_id in input_revision_ids:
                obj,digest,_=self._gov_target(connection,project_id,'principle_revision',revision_id)
                input_revisions.append((obj,digest))
            all_revisions=self._fetch_all(connection,_SPECS_BY_APPEND_ATTR['revisions'],project_id)
            if any(r.parent_revision_id in input_revision_ids for r in all_revisions): _error('editorial input is historical','STALE_REVISION')
            inherited=self._gov_revision_statements(connection,project_id,input_revision_ids)
            if not set(inherited) <= set(statement_ids): _error('editorial transformation omits prior contributions')
            statements=[]
            for statement_id in statement_ids:
                statement=self._gov_artifact(connection,project_id,statement_id,StatementInput)
                self._gov_check_statement_visibility(connection,statement,actor_id,for_edit=True)
                statements.append(statement)
            identity_ids={x.principle_id for x in new_identities}
            if len(identity_ids) != len(new_identities): _error('duplicate output identities')
            if operation in ('rewrite','translate'):
                previous=input_revisions[0][0]
                if new_identities or new_revisions[0].principle_id != previous.principle_id or new_revisions[0].parent_revision_id != previous.revision_id: _error('rewrite must create a child of the input revision')
            elif operation in ('merge','split'):
                if len(identity_ids) != len(new_revisions) or {x.principle_id for x in new_revisions} != identity_ids or any(x.parent_revision_id for x in new_revisions): _error('merge and split require fresh output identities')
            elif new_identities: _error('exclude has no output identities')
            if any(x.review_status is not ReviewStatus.PROPOSED or x.authority_ref is not None or x.review_decision_ids for x in new_revisions): _error('editorial output must remain a proposal')
            old_spans={span for revision,_ in input_revisions for span in revision.origin.evidence_span_ids}
            new_spans={span for revision in new_revisions for span in revision.origin.evidence_span_ids}
            if new_revisions and not old_spans <= new_spans: _error('editorial output loses source evidence')
            relations=[]
            if operation in ('merge','split'):
                for out in new_revisions:
                    for previous,_ in input_revisions:
                        rid='lineage-'+canonical_sha256({'transformation':transformation_id,'from':out.revision_id,'to':previous.revision_id})
                        relations.append(Relation(relation_id=rid,project_id=project_id,from_revision_id=out.revision_id,to_revision_id=previous.revision_id,kind=RelationKind.DERIVED_FROM))
            transformation=EditorialTransformation(project_id=project_id,transformation_id=transformation_id,
                actor_id=actor_id,operation=operation,reason=reason,policy_digest=policy.digest_sha256,
                input_revisions=tuple((x.revision_id,digest) for x,digest in input_revisions),
                input_statements=tuple((x.statement_id,x.digest_sha256) for x in statements),
                output_revisions=tuple((x.revision_id,canonical_sha256(x.to_dict())) for x in new_revisions),
                relation_ids=tuple(x.relation_id for x in relations))
            for item in new_identities: self._gov_write_core(connection,project_id,_SPECS_BY_APPEND_ATTR['principles'],item,append=True,project_revision=row['revision']+1)
            for item in new_revisions: self._gov_write_core(connection,project_id,_SPECS_BY_APPEND_ATTR['revisions'],item,append=True,project_revision=row['revision']+1)
            for item in relations: self._gov_write_core(connection,project_id,_SPECS_BY_APPEND_ATTR['relations'],item,append=True,project_revision=row['revision']+1)
            self._gov_append_artifact(connection,project_id,transformation_id,transformation)
            self._gov_validate_snapshot(connection,project_id,row)
            self._gov_event(connection,project_id,event_id,None,actor_id,'editorial_applied',{'transformation_id':transformation_id,'policy_digest':policy.digest_sha256})
            self._gov_bump(connection,row)
            return transformation

    def get_editorial_transformation(self, project_id, transformation_id, *, actor_id):
        from .artifacts import EditorialTransformation
        conn=self._ensure_open()
        if not self._gov_policy(conn,project_id).roles_for(actor_id): _error('actor is not assigned')
        artifact=self._gov_artifact(conn,project_id,transformation_id,EditorialTransformation)
        for statement_id,_ in artifact.input_statements:
            self.get_statement(project_id,statement_id,actor_id=actor_id)
        return artifact

    def record_case_decision(self, case, *, actor_id, event_id, expected_revision):
        from .artifacts import CaseDecision
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        if not isinstance(case,CaseDecision) or case.actor_id != actor_id: _error('case actor mismatch')
        with self._transaction() as connection:
            row=self._require_project_row(connection,case.project_id)
            self._validate_expected(connection,row,expected_revision,None)
            policy=self._gov_policy(connection,case.project_id)
            if policy.digest_sha256 != case.policy_digest: _error('case policy changed','STALE_REVISION')
            if not policy.permits(actor_id,'decide_case','case'): _error('policy denies case decision')
            revisions=[]
            for revision_id,digest in case.revision_refs:
                revision,actual,_=self._gov_target(connection,case.project_id,'principle_revision',revision_id)
                if actual != digest: _error('case revision changed','STALE_REVISION')
                revisions.append(revision)
            all_revisions=self._fetch_all(connection,_SPECS_BY_APPEND_ATTR['revisions'],case.project_id)
            if any(r.parent_revision_id in {x.revision_id for x in revisions} for r in all_revisions): _error('case revision is historical','STALE_REVISION')
            for statement_id in self._gov_revision_statements(connection,case.project_id,tuple(r.revision_id for r in revisions)):
                from .artifacts import StatementInput
                statement=self._gov_artifact(connection,case.project_id,statement_id,StatementInput)
                self._gov_check_statement_visibility(connection,statement,actor_id,for_edit=True)
            if not {c for r in revisions for c in r.conditions} <= set(case.conditions) or not {c for r in revisions for c in r.exceptions} <= set(case.exceptions): _error('case omitted rule conditions or exceptions')
            if case.conflict_id:
                conflict,_,_=self._gov_target(connection,case.project_id,'conflict',case.conflict_id)
                if not set(conflict.revision_ids) <= {r.revision_id for r in revisions}: _error('case omits conflict revisions')
            if case.witness_id:
                from ..conflicts.service import conflict_run_is_current, load_conflict_result
                witness_row=self._entity_row(connection,_SPECS_BY_APPEND_ATTR['conflict_witnesses'],case.project_id,(case.witness_id,))
                if witness_row is None: _error('case witness not found','ENTITY_NOT_FOUND')
                witness=self._load_spec_entity_from_row(_SPECS_BY_APPEND_ATTR['conflict_witnesses'],witness_row)
                if witness.schema_version != '1.1': _error('legacy witness is not verified','REFERENCE_MISMATCH')
                if witness.witness.validity != 'valid': _error('case requires a valid witness','REFERENCE_MISMATCH')
                run_artifact=load_conflict_result(self,case.project_id,witness.run_id)
                if not conflict_run_is_current(self,run_artifact,policy_sha256=run_artifact.policy_sha256):
                    _error('case witness analysis is historical','STALE_REVISION')
                if not set(witness.witness.revision_ids) <= {r.revision_id for r in revisions}: _error('case omits witness revisions')
                if case.conflict_id:
                    run_row=self._entity_row(connection,_SPECS_BY_APPEND_ATTR['conflict_runs'],case.project_id,(witness.run_id,))
                    if run_row is None: _error('witness run missing','REFERENCE_MISMATCH')
                    run=self._load_spec_entity_from_row(_SPECS_BY_APPEND_ATTR['conflict_runs'],run_row)
                    if not any(a.analysis_id == witness.witness.analysis_id and a.conflict_id == case.conflict_id for a in run.analyses): _error('case conflict and witness differ')
            if case.parent_case_id:
                parent=self._gov_artifact(connection,case.project_id,case.parent_case_id,CaseDecision)
                if self._gov_case_children(connection,case.project_id,case.parent_case_id): _error('case parent is historical','STALE_REVISION')
                if parent.conflict_id != case.conflict_id: _error('case correction changes conflict','REFERENCE_MISMATCH')
            self._gov_append_artifact(connection,case.project_id,case.case_id,case)
            self._gov_event(connection,case.project_id,event_id,None,actor_id,'case_decided',
                {'case_id':case.case_id,'case_digest':canonical_sha256(case.to_dict()),'policy_digest':policy.digest_sha256})
            self._gov_bump(connection,row)
            return case

    def get_case_decision(self, project_id, case_id, *, actor_id):
        from .artifacts import CaseDecision
        connection=self._ensure_open()
        if not self._gov_policy(connection,project_id).roles_for(actor_id): _error('actor is not assigned')
        return self._gov_artifact(connection,project_id,case_id,CaseDecision)

    def case_is_current(self, project_id, case_id, *, actor_id):
        case=self.get_case_decision(project_id,case_id,actor_id=actor_id)
        if self.get_governance_policy(project_id).digest_sha256 != case.policy_digest: return False
        if self._gov_case_children(self._ensure_open(),project_id,case_id): return False
        revisions=self.list_principle_revisions(project_id)
        by_id={r.revision_id:r for r in revisions}
        return all(rid in by_id and canonical_sha256(by_id[rid].to_dict()) == digest and
                   not any(r.parent_revision_id == rid for r in revisions) for rid,digest in case.revision_refs)

    def _gov_normalization_target(self, connection, project_id, suggestion_id):
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        from ..persistence.runs import RunStatus
        for artifact in self._fetch_all(connection,_SPECS_BY_APPEND_ATTR['normalization_runs'],project_id):
            for suggestion in (*artifact.pairs,*artifact.clusters,*artifact.atomizations):
                sid=getattr(suggestion,'pair_id',getattr(suggestion,'cluster_id',getattr(suggestion,'suggestion_id',None)))
                if sid != suggestion_id: continue
                row=self._run_row(connection,project_id,artifact.run_id)
                if row is None: _error('normalization run missing','REFERENCE_MISMATCH')
                run=self._decode_run_row(row,project_id=project_id,run_id=artifact.run_id)
                if run.status is not RunStatus.COMPLETED or (run.input_sha256,run.config_sha256,run.policy_sha256) != (artifact.input_sha256,artifact.config_sha256,artifact.policy_sha256) or not any(x.artifact_id == artifact.run_id and x.digest_sha256 == artifact.digest_sha256 and x.artifact_type == 'normalization-run' for x in run.outputs): _error('normalization run incomplete','REFERENCE_MISMATCH')
                if hasattr(suggestion,'member_ids'): candidate_ids=suggestion.member_ids
                elif hasattr(suggestion,'left_candidate_id'): candidate_ids=(suggestion.left_candidate_id,suggestion.right_candidate_id)
                else: candidate_ids=(suggestion.candidate_id,)
                views={x.candidate_id:x for x in artifact.views}
                for cid in candidate_ids:
                    _,digest,_=self._gov_target(connection,project_id,'candidate',cid)
                    view=views[cid]
                    if digest != view.candidate_digest_sha256: _error('normalization candidate changed','STALE_REVISION')
                    for ref in view.sources:
                        for key,attr,expected in ((('span_id',ref.span_id),'evidence_spans',ref.span_digest_sha256),
                                                  (('source_id',ref.source_id,ref.source_revision),'sources',ref.source_digest_sha256),
                                                  (('document_id',ref.document_id,ref.revision_id),'document_revisions',ref.revision_digest_sha256)):
                            entity_row=self._entity_row(connection,_SPECS_BY_APPEND_ATTR[attr],project_id,tuple(key[1:]))
                            if entity_row is None or entity_row['digest_sha256'] != expected: _error('normalization source changed','STALE_REVISION')
                        versions=[x for x in self._fetch_all(connection,_SPECS_BY_APPEND_ATTR['sources'],project_id) if x.source_id == ref.source_id]
                        if any(x.source_revision != ref.source_revision for x in versions): _error('normalization source has newer versions','STALE_REVISION')
                    for ref in view.assessments:
                        entity_row=self._entity_row(connection,_SPECS_BY_APPEND_ATTR['evidence_assessments'],project_id,(ref.assessment_id,))
                        if entity_row is None or entity_row['digest_sha256'] != ref.digest_sha256: _error('normalization assessment changed','STALE_REVISION')
                    assessments=self._fetch_all(connection,_SPECS_BY_APPEND_ATTR['evidence_assessments'],project_id)
                    current={x.assessment_id for x in assessments if x.candidate_id == cid and x.candidate_digest_sha256 == digest}
                    if current != {x.assessment_id for x in view.assessments}: _error('normalization assessment set changed','STALE_REVISION')
                return suggestion
        _error('normalization suggestion not found','ENTITY_NOT_FOUND')

    def _gov_normalization_digest(self, connection, project_id, suggestion_id):
        suggestion=self._gov_normalization_target(connection,project_id,suggestion_id)
        return canonical_sha256(suggestion.to_dict())

    def _gov_check_task_sources(self, connection, task):
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        from mason.contracts import PermissionPurpose, PermissionStatus, SourceStatus
        sources=self._fetch_all(connection,_SPECS_BY_APPEND_ATTR['sources'],task.project_id)
        for source_id in task.source_ids:
            versions=[s for s in sources if s.source_id == source_id]
            if not versions or any(s.status is not SourceStatus.ACCEPTED or not any(p.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES and p.status is PermissionStatus.ALLOWED for p in s.permissions) for s in versions):
                _error('task source unavailable or unauthorized','REFERENCE_MISMATCH')
        for source_id,source_revision,source_digest,span_id,span_digest in task.evidence_refs:
            versions=[s for s in sources if s.source_id == source_id]
            if any(s.source_revision != source_revision for s in versions): _error('task source revision changed','STALE_REVISION')
            source_row=self._entity_row(connection,_SPECS_BY_APPEND_ATTR['sources'],task.project_id,(source_id,source_revision))
            span_row=self._entity_row(connection,_SPECS_BY_APPEND_ATTR['evidence_spans'],task.project_id,(span_id,))
            if source_row is None or span_row is None or source_row['digest_sha256'] != source_digest or span_row['digest_sha256'] != span_digest: _error('task evidence changed','STALE_REVISION')
            span=self._load_spec_entity_from_row(_SPECS_BY_APPEND_ATTR['evidence_spans'],span_row)
            if (span.source_id,span.source_revision) != (source_id,source_revision): _error('task span source mismatch','REFERENCE_MISMATCH')

    def _gov_statement_descendants(self, connection, project_id, statement_id):
        from .artifacts import StatementInput
        rows=connection.execute("SELECT artifact_id FROM governance_artifacts WHERE project_id=? AND artifact_type=?",(project_id,StatementInput.RECORD_TYPE)).fetchall()
        statements=[self._gov_artifact(connection,project_id,r['artifact_id'],StatementInput) for r in rows]
        descendants=[]
        pending=[statement_id]
        while pending:
            parent=pending.pop()
            children=[x for x in statements if x.parent_statement_id == parent]
            descendants.extend(children)
            pending.extend(x.statement_id for x in children)
        return tuple(descendants)

    def _gov_check_statement_visibility(self, connection, statement, actor_id, *, for_edit=False):
        versions=(statement,)+self._gov_statement_descendants(connection,statement.project_id,statement.statement_id)
        if actor_id != statement.actor_id and any(x.visibility == 'private' or not x.consent for x in versions):
            _error('statement is not visible to this actor')
        if for_edit and any(not x.consent or x.objections for x in versions):
            _error('consent withdrawn or objection requires review')

    def prepare_review_task(self, *, project_id, task_id, target_type, target_id, actor_id,
                            reason, expected_revision, priority=50, source_ids=(), evidence_refs=(), options=()):
        with self._read_transaction() as connection:
            row=self._require_project_row(connection,project_id)
            self._validate_expected(connection,row,expected_revision,None)
            policy=self._gov_policy(connection,project_id)
            snapshot_digest=self._state_digest(connection,row)
            _,digest,_=self._gov_target(connection,project_id,target_type,target_id)
            expected_evidence=self._gov_target_evidence(connection,project_id,target_type,target_id)
            expected_sources=tuple(sorted({x[0] for x in expected_evidence}))
            if evidence_refs and set(evidence_refs) != set(expected_evidence): _error('provided evidence differs from target','REFERENCE_MISMATCH')
            if source_ids and set(source_ids) != set(expected_sources): _error('provided sources differ from target','REFERENCE_MISMATCH')
        return ReviewTask(project_id=project_id,task_id=task_id,target_type=target_type,target_id=target_id,
            target_digest=digest,policy_digest=policy.digest_sha256,created_by=actor_id,reason=reason,
            snapshot_digest=snapshot_digest,priority=priority,source_ids=expected_sources,evidence_refs=expected_evidence,options=tuple(options))

    def _gov_target_authors(self, connection, task):
        from .artifacts import EditorialTransformation, StatementInput, CaseDecision
        authors=set()
        if task.target_type in ('eval_case','eval_rubric','failure_attribution','case_alignment','pre_split_alignment','ablation_spec','training_candidate','training_dataset','formalization','graph_selection') or task.target_type in _MODULE_TARGETS:
            target,_,_=self._gov_target(connection,task.project_id,task.target_type,task.target_id)
            if getattr(target, 'author_id', None):
                authors.add(target.author_id)
            if task.target_type == 'training_candidate':
                from ..preferences.models import PreferenceAnnotation
                from ..preferences.service import _load
                from ..evaluation.repository import _load as load_evaluation
                case = load_evaluation(connection,task.project_id,target.to_dict()['case_revision_id'],'test_case_revision')
                authors.add(case.author_id)
                annotation_id = target.to_dict()['annotation_id']
                if annotation_id is not None:
                    authors.add(_load(connection,task.project_id,PreferenceAnnotation,annotation_id).actor_pseudonym)
            if task.target_type == 'training_dataset':
                from ..training_data.repository import _load_candidate
                from ..preferences.models import PreferenceAnnotation
                from ..preferences.service import _load
                from ..evaluation.repository import _load as load_evaluation
                for entry in target.to_dict()['entries']:
                    candidate = _load_candidate(connection,task.project_id,entry['candidate_id'])
                    authors.add(candidate.author_id)
                    case = load_evaluation(connection,task.project_id,candidate.to_dict()['case_revision_id'],'test_case_revision')
                    authors.add(case.author_id)
                    annotation_id = candidate.to_dict()['annotation_id']
                    if annotation_id is not None:
                        authors.add(_load(connection,task.project_id,PreferenceAnnotation,annotation_id).actor_pseudonym)
        if task.target_type == 'case':
            case=self._gov_artifact(connection,task.project_id,task.target_id,CaseDecision)
            authors.add(case.actor_id)
        revision_ids=set()
        if task.target_type == 'principle_revision': revision_ids.add(task.target_id)
        elif task.target_type in ('relation','conflict'):
            target,_,_=self._gov_target(connection,task.project_id,task.target_type,task.target_id)
            if task.target_type == 'relation': revision_ids.update((target.from_revision_id,target.to_revision_id))
            else: revision_ids.update(target.revision_ids)
        elif task.target_type == 'case': revision_ids.update(rid for rid,_ in case.revision_refs)
        elif task.target_type == 'draft':
            target,_,_=self._gov_target(connection,task.project_id,'draft',task.target_id)
            revision_ids.update(item.revision_id for item in target.manifest)
        revision_ids = self._gov_revision_lineage(connection, task.project_id, revision_ids)
        rows=connection.execute('SELECT artifact_id FROM governance_artifacts WHERE project_id=? AND artifact_type=?',(task.project_id,EditorialTransformation.RECORD_TYPE)).fetchall()
        for row in rows:
            transformation=self._gov_artifact(connection,task.project_id,row['artifact_id'],EditorialTransformation)
            if revision_ids.intersection(rid for rid,_ in transformation.output_revisions) or (task.target_type == 'relation' and task.target_id in transformation.relation_ids):
                authors.add(transformation.actor_id)
                for statement_id,_ in transformation.input_statements:
                    authors.add(self._gov_artifact(connection,task.project_id,statement_id,StatementInput).actor_id)
        if revision_ids:
            from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
            decisions=self._fetch_all(connection,_SPECS_BY_APPEND_ATTR['decisions'],task.project_id)
            authors.update(d.actor_id for d in decisions if d.target_type is DecisionTargetType.PRINCIPLE_REVISION and d.target_id in revision_ids and d.action is DecisionAction.ASSIGN_AUTHORITY)
        return authors

    def propose_principle(self, project_id, *, actor_id, event_id, transformation_id, reason,
                          candidate_ids, statement_ids, identity, revision, expected_revision):
        """Create a proposed principle explicitly, retaining candidate and statement lineage."""
        from .artifacts import StatementInput, EditorialTransformation
        from ..core.models import PrincipleIdentity, PrincipleRevision, ReviewStatus
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        require_text(reason,'reason',max_length=5000)
        if type(candidate_ids) is not tuple or type(statement_ids) is not tuple or not (candidate_ids or statement_ids): _error('proposal needs candidate or statement inputs')
        if len(set(candidate_ids)) != len(candidate_ids) or len(set(statement_ids)) != len(statement_ids): _error('duplicate proposal inputs')
        if not isinstance(identity,PrincipleIdentity) or not isinstance(revision,PrincipleRevision) or identity.project_id != project_id or revision.project_id != project_id or identity.principle_id != revision.principle_id or revision.parent_revision_id is not None: _error('invalid proposal identity or revision')
        if revision.review_status is not ReviewStatus.PROPOSED or revision.authority_ref is not None or revision.review_decision_ids: _error('new principle must be an unapproved proposal')
        with self._transaction() as connection:
            row=self._require_project_row(connection,project_id)
            self._validate_expected(connection,row,expected_revision,None)
            policy=self._gov_policy(connection,project_id)
            if not policy.permits(actor_id,'edit','principle_revision'): _error('policy denies editorial proposal')
            candidates=[]
            for cid in candidate_ids:
                candidate,digest,_=self._gov_target(connection,project_id,'candidate',cid)
                candidates.append((candidate,digest))
            statements=[]
            for sid in statement_ids:
                statement=self._gov_artifact(connection,project_id,sid,StatementInput)
                self._gov_check_statement_visibility(connection,statement,actor_id,for_edit=True)
                statements.append(statement)
            if not {x for c,_ in candidates for x in c.origin.evidence_span_ids} <= set(revision.origin.evidence_span_ids): _error('proposal loses candidate evidence')
            transform=EditorialTransformation(project_id=project_id,transformation_id=transformation_id,actor_id=actor_id,
                operation='propose',reason=reason,policy_digest=policy.digest_sha256,input_revisions=(),
                input_statements=tuple((x.statement_id,x.digest_sha256) for x in statements),
                input_candidates=tuple((x.candidate_id,d) for x,d in candidates),
                output_revisions=((revision.revision_id,canonical_sha256(revision.to_dict())),),relation_ids=())
            self._gov_write_core(connection,project_id,_SPECS_BY_APPEND_ATTR['principles'],identity,append=True,project_revision=row['revision']+1)
            self._gov_write_core(connection,project_id,_SPECS_BY_APPEND_ATTR['revisions'],revision,append=True,project_revision=row['revision']+1)
            self._gov_append_artifact(connection,project_id,transformation_id,transform)
            self._gov_validate_snapshot(connection,project_id,row)
            self._gov_event(connection,project_id,event_id,None,actor_id,'editorial_proposed',{'transformation_id':transformation_id,'policy_digest':policy.digest_sha256})
            self._gov_bump(connection,row)
            return transform

    def _gov_target_evidence(self, connection, project_id, target_type, target_id):
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        target,_,_=self._gov_target(connection,project_id,target_type,target_id)
        revisions=[]
        candidates=[]
        span_ids=set()
        if target_type in _MODULE_TARGETS: return ()
        if target_type == 'task': return target.evidence_refs
        if target_type == 'active_inquiry':
            if target.target_type in ('candidate','conflict'):
                return self._gov_target_evidence(connection,project_id,target.target_type,target.target_id)
            return ()
        if target_type == 'formalization':
            revisions=[self._gov_target(connection,project_id,'principle_revision',target.revision_id)[0]]
        elif target_type == 'candidate': candidates=[target]
        elif target_type == 'principle_revision': revisions=[target]
        elif target_type == 'relation':
            span_ids.update(target.evidence_span_ids)
            revisions=[self._gov_target(connection,project_id,'principle_revision',rid)[0] for rid in (target.from_revision_id,target.to_revision_id)]
        elif target_type == 'conflict':
            revisions=[self._gov_target(connection,project_id,'principle_revision',rid)[0] for rid in target.revision_ids]
        elif target_type == 'case':
            revisions=[self._gov_target(connection,project_id,'principle_revision',rid)[0] for rid,_ in target.revision_refs]
        elif target_type == 'draft':
            revisions=[self._gov_target(connection,project_id,'principle_revision',entry.revision_id)[0] for entry in target.manifest]
        elif target_type == 'normalization_suggestion':
            if hasattr(target,'member_ids'): ids=target.member_ids
            elif hasattr(target,'left_candidate_id'): ids=(target.left_candidate_id,target.right_candidate_id)
            else: ids=(target.candidate_id,)
            candidates=[self._gov_target(connection,project_id,'candidate',cid)[0] for cid in ids]
        for item in revisions+candidates: span_ids.update(item.origin.evidence_span_ids)
        refs=[]
        for span_id in sorted(span_ids):
            span_row=self._entity_row(connection,_SPECS_BY_APPEND_ATTR['evidence_spans'],project_id,(span_id,))
            if span_row is None: _error('task evidence span missing','REFERENCE_MISMATCH')
            span=self._load_spec_entity_from_row(_SPECS_BY_APPEND_ATTR['evidence_spans'],span_row)
            source_row=self._entity_row(connection,_SPECS_BY_APPEND_ATTR['sources'],project_id,(span.source_id,span.source_revision))
            if source_row is None: _error('task evidence source missing','REFERENCE_MISMATCH')
            refs.append((span.source_id,span.source_revision,source_row['digest_sha256'],span_id,span_row['digest_sha256']))
        return tuple(refs)

    def _gov_revision_lineage(self, connection, project_id, revision_ids):
        from .artifacts import EditorialTransformation
        from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
        revisions = {item.revision_id: item for item in self._fetch_all(
            connection, _SPECS_BY_APPEND_ATTR['revisions'], project_id)}
        rows=connection.execute('SELECT artifact_id FROM governance_artifacts WHERE project_id=? AND artifact_type=?',(project_id,EditorialTransformation.RECORD_TYPE)).fetchall()
        transformations = [self._gov_artifact(connection,project_id,row['artifact_id'],EditorialTransformation) for row in rows]
        ancestors = set(revision_ids)
        pending = list(ancestors)
        while pending:
            revision_id = pending.pop()
            revision = revisions.get(revision_id)
            parents = set()
            if revision is not None and revision.parent_revision_id is not None:
                parents.add(revision.parent_revision_id)
            for transformation in transformations:
                if revision_id in {rid for rid,_ in transformation.output_revisions}:
                    parents.update(rid for rid,_ in transformation.input_revisions)
            for parent in parents - ancestors:
                ancestors.add(parent)
                pending.append(parent)
        return ancestors

    def _gov_revision_statements(self, connection, project_id, revision_ids):
        from .artifacts import EditorialTransformation
        rows=connection.execute('SELECT artifact_id FROM governance_artifacts WHERE project_id=? AND artifact_type=?',(project_id,EditorialTransformation.RECORD_TYPE)).fetchall()
        ancestors = self._gov_revision_lineage(connection, project_id, revision_ids)
        result=set()
        for row in rows:
            transformation=self._gov_artifact(connection,project_id,row['artifact_id'],EditorialTransformation)
            if ancestors.intersection(rid for rid,_ in transformation.output_revisions):
                result.update(sid for sid,_ in transformation.input_statements)
        return result

    def _gov_check_task_consent(self, connection, task, actor_id):
        from .artifacts import StatementInput
        target,_,_=self._gov_target(connection,task.project_id,task.target_type,task.target_id)
        if task.target_type == 'active_inquiry':
            from ..active_learning.pool import validate_inquiry
            validate_inquiry(self, connection, target, actor_id=actor_id)
            if target.target_type in ('candidate','conflict'):
                self._gov_check_task_consent(connection, replace(task, target_type=target.target_type, target_id=target.target_id), actor_id)
            return
        if task.target_type == 'principle_revision': revision_ids=(task.target_id,)
        elif task.target_type == 'relation': revision_ids=(target.from_revision_id,target.to_revision_id)
        elif task.target_type == 'conflict': revision_ids=target.revision_ids
        elif task.target_type == 'case': revision_ids=tuple(rid for rid,_ in target.revision_refs)
        elif task.target_type == 'draft': revision_ids=tuple(x.revision_id for x in target.manifest)
        else: return
        for statement_id in self._gov_revision_statements(connection,task.project_id,revision_ids):
            statement=self._gov_artifact(connection,task.project_id,statement_id,StatementInput)
            self._gov_check_statement_visibility(connection,statement,actor_id,for_edit=True)

    def _gov_case_children(self, connection, project_id, case_id):
        from .artifacts import CaseDecision
        rows=connection.execute('SELECT artifact_id FROM governance_artifacts WHERE project_id=? AND artifact_type=?',(project_id,CaseDecision.RECORD_TYPE)).fetchall()
        return tuple(case for case in (self._gov_artifact(connection,project_id,row['artifact_id'],CaseDecision) for row in rows) if case.parent_case_id == case_id)
