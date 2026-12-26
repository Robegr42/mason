"""Build immutable inquiry pools from current, authorized inputs."""
from collections import Counter, defaultdict
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.models import OriginKind, CandidateStatus, ConflictStatus
from ..core.fields import require_id
from ..persistence.errors import PersistenceError
from ..preferences.splits import _read_split_connection
from .models import ActiveInquiry, SelectionRound


def _load(connection, table, key, project_id, identifier):
    row = connection.execute(f'SELECT canonical_json,digest_sha256 FROM {table} WHERE project_id=? AND {key}=?', (project_id,identifier)).fetchone()
    if row is None or sha256_bytes(bytes(row['canonical_json'])) != row['digest_sha256']:
        raise PersistenceError('ENTITY_NOT_FOUND', 'active artifact is unavailable')
    data = parse_json_object(bytes(row['canonical_json']))
    if data.get('project_id') != project_id or data.get(key) != identifier or canonical_json_bytes(data) != bytes(row['canonical_json']):
        raise PersistenceError('CORRUPT_RECORD', 'active artifact identity mismatch')
    if table == 'active_inquiries':
        ActiveInquiry.from_dict(data)
    elif table == 'active_rounds':
        SelectionRound(bytes(row['canonical_json']))
    return data


def _save(connection, table, key, data):
    raw = canonical_json_bytes(data)
    connection.execute(f'INSERT INTO {table}(project_id,{key},canonical_json,digest_sha256) VALUES(?,?,?,?)',
                       (data['project_id'],data[key],raw,sha256_bytes(raw)))


def _preference_groups(store, connection, project_id, dataset_id, dataset_digest, actor_id, split):
    items = _read_split_connection(store, connection, project_id, dataset_id, manifest_digest=dataset_digest,
                                   split=split, use='generation' if split == 'train' else 'selection', actor_id=actor_id)
    grouped = defaultdict(list)
    for pair, annotation in items:
        # Private annotations are not eligible for a shared review queue.
        from ..preferences.service import _effective_consent
        if _effective_consent(connection, annotation)[1] == 'project':
            grouped[pair.pair_id].append((pair, annotation))
    return grouped


def _preference_inquiry(project_id, dataset_id, dataset_digest, actor_id, split, entries):
    pair = entries[0][0]
    votes = [a for _,a in entries]
    choices = Counter(a.choice for a in votes if a.binary_eligible)
    abstentions = sum(not a.binary_eligible for a in votes)
    refs = sorted((a.annotation_id,a.digest_sha256) for a in votes)
    target_digest = canonical_sha256({'pair_digest':pair.digest_sha256,'annotations':refs})
    signals = {'severity':None,'uncertainty':None,'low_support':len(votes) < 2,
               'coverage':None,'disagreement':len(choices) > 1 if sum(choices.values()) >= 2 else None,
               'abstention':abstentions > 0,'minority':len(choices) > 1 if sum(choices.values()) >= 2 else None}
    identifier = 'inquiry-' + canonical_sha256({'project_id':project_id,'dataset':dataset_id,'split':split,
                                                 'pair':pair.pair_id,'digest':target_digest,'actor_id':actor_id})
    return ActiveInquiry(project_id=project_id,inquiry_id=identifier,kind='preference',target_type='preference',
        target_id=pair.pair_id,target_digest=target_digest,
        family_id='family-'+canonical_sha256({'project_id':project_id,'family':pair.family_id}),
        scope='scope-'+canonical_sha256({'project_id':project_id,'scope':pair.scope}),
        signals=tuple(sorted(signals.items())),
        participant_tokens=tuple(sorted({canonical_sha256({'project_id':project_id,'actor':a.actor_pseudonym}) for a in votes if a.origin == 'human'})),
        dataset_id=dataset_id,dataset_digest=dataset_digest,split=split,actor_id=actor_id)


def _gap_target(store, connection, project_id, gap_id):
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    from mason.contracts import PermissionPurpose, PermissionStatus, SourceStatus
    spec=_SPECS_BY_APPEND_ATTR['gap_suggestions']
    row=store._entity_row(connection,spec,project_id,(gap_id,))
    if row is None: raise PersistenceError('ENTITY_NOT_FOUND','gap is unavailable')
    gap=store._load_spec_entity_from_row(spec,row)
    source_spec=_SPECS_BY_APPEND_ATTR['sources']
    revision_spec=_SPECS_BY_APPEND_ATTR['document_revisions']
    sources=store._fetch_all(connection,source_spec,project_id)
    for ref in gap.inspected_sources:
        source_row=store._entity_row(connection,source_spec,project_id,(ref.source_id,ref.source_revision))
        revision_row=store._entity_row(connection,revision_spec,project_id,(ref.document_id,ref.revision_id))
        if source_row is None or revision_row is None or source_row['digest_sha256']!=ref.source_digest_sha256 or revision_row['digest_sha256']!=ref.revision_digest_sha256:
            raise PersistenceError('STALE_REVISION','gap source changed')
        if any(item.source_id==ref.source_id and item.source_revision!=ref.source_revision for item in sources):
            raise PersistenceError('STALE_REVISION','gap source has another revision')
        source=store._load_spec_entity_from_row(source_spec,source_row)
        if source.status is not SourceStatus.ACCEPTED or not any(p.purpose is PermissionPurpose.CONSTITUTIONAL_SOURCES and p.status is PermissionStatus.ALLOWED for p in source.permissions):
            raise PersistenceError('GOVERNANCE_DENIED','gap source is not authorized')
    return gap,row['digest_sha256']


def _check_target_sources(store, connection, project_id, target_type, target_id):
    from types import SimpleNamespace
    if target_type not in ('candidate','conflict'): return
    refs=store._gov_target_evidence(connection,project_id,target_type,target_id)
    store._gov_check_task_sources(connection,SimpleNamespace(project_id=project_id,
        source_ids=tuple(sorted({item[0] for item in refs})),evidence_refs=refs))


def _evidence_signals(store, connection, project_id, target, target_digest):
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    assessments=store._fetch_all(connection,_SPECS_BY_APPEND_ATTR['evidence_assessments'],project_id)
    current=[item for item in assessments if item.candidate_id==target.candidate_id and item.candidate_digest_sha256==target_digest]
    if not current: return None,None
    low=any(item.verdict.value in ('partially_supported','contradictory','insufficient','requires_context') for item in current)
    return low,canonical_sha256(sorted(canonical_sha256(item.to_dict()) for item in current))


def validate_inquiry(store, connection, inquiry, *, actor_id=None):
    if inquiry.target_type == 'preference':
        actor = actor_id or inquiry.actor_id
        groups = _preference_groups(store,connection,inquiry.project_id,inquiry.dataset_id,inquiry.dataset_digest,actor,inquiry.split)
        entries = groups.get(inquiry.target_id)
        if not entries:
            raise PersistenceError('STALE_REVISION','preference inquiry is unavailable')
        current = _preference_inquiry(inquiry.project_id,inquiry.dataset_id,inquiry.dataset_digest,inquiry.actor_id,inquiry.split,entries)
        if current != inquiry:
            raise PersistenceError('STALE_REVISION','preference signals or consent changed')
    else:
        if inquiry.target_type == 'gap':
            target,digest = _gap_target(store,connection,inquiry.project_id,inquiry.target_id)
        else:
            target,digest,_ = store._gov_target(connection,inquiry.project_id,inquiry.target_type,inquiry.target_id)
        if digest != inquiry.target_digest:
            raise PersistenceError('STALE_REVISION','active inquiry target changed')
        _check_target_sources(store,connection,inquiry.project_id,inquiry.target_type,inquiry.target_id)
        if inquiry.target_type == 'candidate':
            low,evidence_digest=_evidence_signals(store,connection,inquiry.project_id,target,digest)
            signals=dict(inquiry.signals)
            if signals['low_support'] != low or signals.get('evidence_digest') != evidence_digest:
                raise PersistenceError('STALE_REVISION','candidate evidence changed')
        if inquiry.target_type == 'candidate' and (target.origin.kind is OriginKind.FEEDBACK or
                (target.origin.kind is OriginKind.VALUE_INDUCTION and not target.origin.evidence_span_ids)):
            from .provenance import validate_feedback
            validate_feedback(store,connection,target,actor_id or inquiry.actor_id)
    return inquiry


def create_pool(store, *, project_id, pool_id, actor_id, targets=(), dataset_id=None, dataset_digest=None,
                expected_revision=None, expected_digest=None):
    require_id(pool_id,'pool_id'); require_id(actor_id,'actor_id')
    if type(targets) is not tuple or len(targets) > 200 or len(set(targets)) != len(targets):
        raise ValueError('targets must be a unique bounded tuple')
    if (dataset_id is None) != (dataset_digest is None): raise ValueError('dataset id and digest must be supplied together')
    with store._transaction() as connection:
        row = store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        policy = store._gov_policy(connection,project_id)
        if not policy.roles_for(actor_id): raise PersistenceError('GOVERNANCE_DENIED','actor has no role')
        inquiries = []
        excluded = Counter()
        for target_type,target_id in targets:
            if target_type not in ('candidate','conflict','gap'): raise ValueError('unsupported target')
            if target_type == 'gap':
                target,digest = _gap_target(store,connection,project_id,target_id)
            else:
                target,digest,_ = store._gov_target(connection,project_id,target_type,target_id)
            _check_target_sources(store,connection,project_id,target_type,target_id)
            disagreement = None; participant_tokens = (); low_support = None; evidence_digest = None
            if target_type == 'conflict' and target.status in (ConflictStatus.RESOLVED,ConflictStatus.DISMISSED):
                excluded['conflict_not_reviewable'] += 1
                continue
            if target_type == 'candidate':
                if target.status not in (CandidateStatus.PROPOSED,CandidateStatus.UNDER_REVIEW,CandidateStatus.NEEDS_REVISION,CandidateStatus.DEFERRED):
                    excluded['candidate_not_reviewable'] += 1
                    continue
                if target.origin.kind is OriginKind.FEEDBACK or (target.origin.kind is OriginKind.VALUE_INDUCTION and not target.origin.evidence_span_ids):
                    from .provenance import validate_feedback
                    try:
                        disagreement,participant_tokens=validate_feedback(store,connection,target,actor_id)
                    except PersistenceError:
                        excluded['feedback_unavailable_or_private'] += 1
                        continue
            if target_type == 'candidate':
                low_support,evidence_digest=_evidence_signals(store,connection,project_id,target,digest)
            severity = target.severity.value if target_type == 'conflict' else None
            signals = {'severity':severity,'uncertainty':(True if target.doubts else None) if target_type == 'candidate' else ((True if target.uncertainty_notes else None) if target_type == 'conflict' else None),
                       'low_support':low_support,'evidence_digest':evidence_digest,'coverage':(target.coverage.value if target.coverage.value != 'unknown' else None) if target_type == 'gap' else None,'disagreement':disagreement,'abstention':None,'minority':None}
            identifier='inquiry-'+canonical_sha256({'project_id':project_id,'type':target_type,'id':target_id,'digest':digest,'signals':signals,'actor_id':actor_id})
            inquiries.append(ActiveInquiry(project_id=project_id,inquiry_id=identifier,
                kind='conflict' if target_type=='conflict' else ('scope' if target_type=='gap' else 'evidence'),target_type=target_type,
                target_id=target_id,target_digest=digest,family_id=target_id,scope='general',signals=tuple(sorted(signals.items())),participant_tokens=participant_tokens,actor_id=actor_id))
        if dataset_id is not None:
            for split in ('train','dev'):
                groups = _preference_groups(store,connection,project_id,dataset_id,dataset_digest,actor_id,split)
                for entries in groups.values():
                    inquiries.append(_preference_inquiry(project_id,dataset_id,dataset_digest,actor_id,split,entries))
        if len(inquiries) > 500: raise ValueError('pool exceeds maximum size')
        for inquiry in inquiries:
            existing = connection.execute('SELECT canonical_json,digest_sha256 FROM active_inquiries WHERE project_id=? AND inquiry_id=?',(project_id,inquiry.inquiry_id)).fetchone()
            if existing:
                if bytes(existing['canonical_json']) != canonical_json_bytes(inquiry.to_dict()) or existing['digest_sha256'] != inquiry.digest_sha256:
                    raise PersistenceError('DUPLICATE_ENTITY','inquiry identity collision')
            else:
                _save(connection,'active_inquiries','inquiry_id',inquiry.to_dict())
        data={'record_type':'active_pool','schema_version':'1.0','project_id':project_id,'pool_id':pool_id,
              'actor_id':actor_id,'policy_digest':policy.digest_sha256,'inquiries':sorted((x.inquiry_id,x.digest_sha256) for x in inquiries),
              'excluded':dict(sorted(excluded.items())),'independent_test':'excluded'}
        _save(connection,'active_pools','pool_id',data)
        store._gov_bump(connection,row)
    return data
