"""Frozen family-preserving evaluation splits with lexical contamination checks."""
import re
from collections import Counter
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..core.fields import require_id
from ..persistence.errors import PersistenceError
from ..preferences.models import PreferenceAnnotation, PreferenceDatasetManifest, PreferencePair
from ..preferences.service import _load as preference_load, _rows, _may_read
from .models import TestCaseRevision, EvalDatasetManifest
from .repository import _load, _save, validate_current, require_conflict_review
from .review import require_approved


def _tokens(text):
    return frozenset(re.findall(r'\w+',text.casefold(),flags=re.UNICODE))


def _near(a,b):
    if not a or not b: return False
    return len(a & b)/len(a | b) >= .85


def _case_tokens(case):
    return _tokens(' '.join(text for role,text in case.turns if role=='user'))


def _load_fingerprint(connection,project_id,dataset_id,entry):
    row=connection.execute('SELECT canonical_json,digest_sha256 FROM evaluation_fingerprints WHERE project_id=? AND dataset_id=? AND revision_id=?',
                           (project_id,dataset_id,entry['revision_id'])).fetchone()
    if row is None or sha256_bytes(bytes(row['canonical_json']))!=row['digest_sha256'] or row['digest_sha256']!=entry['fingerprint_digest']:
        raise PersistenceError('CORRUPT_RECORD','evaluation fingerprint mismatch')
    data=parse_json_object(bytes(row['canonical_json']))
    if canonical_json_bytes(data)!=bytes(row['canonical_json']):
        raise PersistenceError('CORRUPT_RECORD','noncanonical evaluation fingerprint')
    return data


def _case_documents(store,connection,project_id,case):
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    spec=_SPECS_BY_APPEND_ATTR['sources']
    documents=set()
    for source_id,revision,_ in case.source_refs:
        row=store._entity_row(connection,spec,project_id,(source_id,revision))
        if row is None: raise PersistenceError('REFERENCE_MISMATCH','case source unavailable')
        source=store._load_spec_entity_from_row(spec,row)
        if source.document_id is not None: documents.add(source.document_id)
    return documents


def _fingerprint(project_id, case, documents):
    def digest(kind,value): return canonical_sha256({'project_id':project_id,'kind':kind,'value':value})
    return {'family':digest('family',case.family_id),'case':digest('case',case.case_id),
            'tokens':sorted(digest('token',token) for token in _case_tokens(case)),
            'sources':sorted(digest('source',item[0]) for item in case.source_refs),
            'documents':sorted(digest('document',item) for item in documents),
            'conflict':digest('conflict',case.conflict_case_id) if case.conflict_case_id else None}


def _preference_fingerprint(project_id, pair):
    def digest(kind,value): return canonical_sha256({'project_id':project_id,'kind':kind,'value':value})
    return {'family':digest('family',pair.family_id),'tokens':sorted(digest('token',token) for token in _tokens(pair.prompt)),
            'documents':[digest('document',pair.document_id)] if pair.document_id is not None else []}


def _fingerprints_related(a,b):
    if a['family']==b['family'] or (a.get('case') is not None and a.get('case')==b.get('case')): return True
    if a.get('conflict') is not None and a.get('conflict')==b.get('conflict'): return True
    if set(a.get('sources',())) & set(b.get('sources',())) or set(a.get('documents',())) & set(b.get('documents',())): return True
    return _near(set(a['tokens']),set(b['tokens']))


def _training_protected_groups(connection, project_id):
    """Return protected evaluation entries and preference pairs by closure.

    Fingerprints are sufficient for this calculation; no protected case text
    is loaded. Union also propagates relationships through unfrozen pairs.
    """
    from ..preferences.grouping import group_roots
    pairs = {p.pair_id: p for p in _rows(connection, project_id, PreferencePair)}
    annotations = _rows(connection, project_id, PreferenceAnnotation)
    manifests = _rows(connection, project_id, PreferenceDatasetManifest)
    roots = group_roots(pairs, annotations, group_by_actor=any(m.group_by_actor for m in manifests),
                        group_by_document=any(m.group_by_document for m in manifests))
    annotations_by_id = {a.annotation_id: a for a in annotations}
    protected_roots = {roots[annotations_by_id[e[0]].pair_id] for m in manifests for e in m.entries
                       if e[3] in ('dev', 'test')}
    nodes = [(('preference', p.pair_id), _preference_fingerprint(project_id, p),
              roots[p.pair_id] in protected_roots, roots[p.pair_id]) for p in pairs.values()]
    rows = connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='eval_dataset'", (project_id,)).fetchall()
    for row in rows:
        dataset = _load(connection, project_id, row['artifact_id'], 'eval_dataset')
        for entry in dataset['entries']:
            nodes.append((('evaluation', dataset['dataset_id'], entry['revision_id']),
                _load_fingerprint(connection, project_id, dataset['dataset_id'], entry),
                entry['split'] in ('dev', 'test'), None))
    parent = list(range(len(nodes)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    def union(i, j):
        a, b = find(i), find(j)
        if a != b:
            parent[b] = a
    for i, (_, fingerprint, _, group) in enumerate(nodes):
        for j in range(i):
            if (group is not None and group == nodes[j][3]) or _fingerprints_related(fingerprint, nodes[j][1]):
                union(i, j)
    protected = {find(i) for i, node in enumerate(nodes) if node[2]}
    return {node[0] for i, node in enumerate(nodes) if find(i) in protected}


def _related(a,b,docs_a=frozenset(),docs_b=frozenset()):
    if a.family_id==b.family_id or a.case_id==b.case_id or docs_a & docs_b: return True
    if a.conflict_case_id is not None and a.conflict_case_id==b.conflict_case_id: return True
    if {x[0] for x in a.source_refs} & {x[0] for x in b.source_refs}: return True
    return _near(_case_tokens(a),_case_tokens(b))


def _reviewed_case(store,connection,project_id,revision_id):
    case=_load(connection,project_id,revision_id,'test_case_revision')
    validate_current(store,connection,case)
    rubric=_load(connection,project_id,case.rubric_id,'case_rubric')
    if not case.evaluation_consent or case.visibility!='project' or not rubric.evaluation_consent or rubric.visibility!='project':
        raise PersistenceError('GOVERNANCE_DENIED','case and rubric require evaluation consent and project visibility')
    require_approved(store,connection,project_id,rubric.rubric_id,rubric.digest_sha256,'eval_rubric')
    require_approved(store,connection,project_id,case.revision_id,case.digest_sha256,'eval_case')
    require_conflict_review(store,connection,case)
    return case,rubric


def create_dataset(store, *, project_id, dataset_id, actor_id, release_id, release_digest,
                   case_revision_ids, seed, reclassification_ids=(), expected_revision=None, expected_digest=None):
    require_id(dataset_id,'dataset_id')
    if type(case_revision_ids) is not tuple or len(case_revision_ids)<3 or len(case_revision_ids)>300 or len(set(case_revision_ids))!=len(case_revision_ids):
        raise ValueError('three to 300 unique case revisions required')
    if not isinstance(seed,str) or not seed: raise ValueError('seed required')
    if type(reclassification_ids) is not tuple or len(set(reclassification_ids))!=len(reclassification_ids):
        raise ValueError('reclassifications must be a unique tuple')
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        policy=store._gov_policy(connection,project_id)
        if not policy.permits(actor_id,'build_eval_dataset','eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED','dataset creation is not authorized')
        pairs=[_reviewed_case(store,connection,project_id,identifier) for identifier in case_revision_ids]
        cases=[item[0] for item in pairs]
        if any(c.release_id!=release_id or c.release_digest!=release_digest for c in cases):
            raise PersistenceError('REFERENCE_MISMATCH','case belongs to another release')
        if len({c.case_id for c in cases})!=len(cases): raise ValueError('multiple revisions of one case')
        documents={case.revision_id:_case_documents(store,connection,project_id,case) for case in cases}
        fingerprints={case.revision_id:_fingerprint(project_id,case,documents[case.revision_id]) for case in cases}
        parent=list(range(len(cases)))
        def find(i):
            while parent[i]!=i:
                parent[i]=parent[parent[i]]; i=parent[i]
            return i
        def union(i,j):
            a,b=find(i),find(j)
            if a!=b: parent[b]=a
        for i,case in enumerate(cases):
            for j in range(i):
                if _related(case,cases[j],documents[case.revision_id],documents[cases[j].revision_id]): union(i,j)
        groups={}
        for i,case in enumerate(cases): groups.setdefault(find(i),[]).append(case)
        if len(groups)<3: raise PersistenceError('INSUFFICIENT_GROUPS','three independent groups required')
        # Existing splits remain binding except an explicit, audited demotion of exposed test to dev.
        reclassified={}
        for identifier in reclassification_ids:
            event=_load(connection,project_id,identifier,'eval_reclassification')
            source=_load(connection,project_id,event['dataset_id'],'eval_dataset')
            if event['actor_id']!=actor_id or event['dataset_digest']!=canonical_sha256(source) or event['new_split']!='dev':
                raise PersistenceError('REFERENCE_MISMATCH','invalid reclassification')
            reclassified[(event['dataset_id'],event['source_group_digest'])]=event
        previous=[]
        for item in connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='eval_dataset'",(project_id,)):
            manifest=_load(connection,project_id,item['artifact_id'],'eval_dataset')
            for entry in manifest['entries']:
                prior_split='dev' if (manifest['dataset_id'],entry['group_digest']) in reclassified else entry['split']
                previous.append((_load_fingerprint(connection,project_id,manifest['dataset_id'],entry),prior_split))
        # Preference families and near-identical prompts inherit their frozen split.
        pref=[]
        for manifest in _rows(connection,project_id,PreferenceDatasetManifest):
            for annotation_id,_,_,split,_ in manifest.entries:
                annotation=preference_load(connection,project_id,PreferenceAnnotation,annotation_id)
                if not _may_read(store,connection,annotation,actor_id,manifest.purpose):
                    raise PersistenceError('GOVERNANCE_DENIED','preference data unavailable for contamination check')
                pair=preference_load(connection,project_id,PreferencePair,annotation.pair_id)
                pref.append((pair,split))
        locked={}
        for group,items in groups.items():
            assignments={split for case in items for old,split in previous if _fingerprints_related(fingerprints[case.revision_id],old)}
            for case in items:
                assignments.update(split for pair,split in pref if _fingerprints_related(fingerprints[case.revision_id],_preference_fingerprint(project_id,pair)))
            if len(assignments)>1: raise PersistenceError('SPLIT_CONFLICT','evaluation family bridges frozen splits')
            if assignments: locked[group]=next(iter(assignments))
        order=sorted(groups,key=lambda k:canonical_sha256({'seed':seed,'cases':sorted(c.digest_sha256 for c in groups[k])}))
        allocation=dict(locked)
        for split in ('train','dev','test'):
            if split not in allocation.values():
                free=next((k for k in order if k not in allocation),None)
                if free is None: raise PersistenceError('INSUFFICIENT_GROUPS','locked groups cannot cover all splits')
                allocation[free]=split
        for key in order:
            if key not in allocation:
                counts=Counter(allocation.values())
                allocation[key]=min(('train','dev','test'),key=lambda split:(counts[split],('train','dev','test').index(split)))
        rubrics={case.revision_id:rubric for case,rubric in pairs}
        entries=[]
        for key in order:
            group=canonical_sha256(sorted(c.revision_id for c in groups[key]))
            for case in groups[key]:
                entries.append({'revision_id':case.revision_id,'case_digest':case.digest_sha256,'rubric_id':case.rubric_id,
                                'rubric_digest':rubrics[case.revision_id].digest_sha256,'group_digest':group,
                                'split':allocation[key],'kind':case.kind,'fingerprint_digest':canonical_sha256(fingerprints[case.revision_id])})
        data={'record_type':'eval_dataset','schema_version':'1.0','project_id':project_id,'dataset_id':dataset_id,
              'release_id':release_id,'release_digest':release_digest,'actor_id':actor_id,'seed':seed,
              'policy_digest':policy.digest_sha256,'grouping':'family-source-jaccard85-v1',
              'reclassifications':sorted((key,canonical_sha256(value)) for key,value in reclassified.items()),
              'entries':sorted(entries,key=lambda x:x['revision_id']),
              'counts':dict(sorted(Counter(e['split']+':'+e['kind'] for e in entries).items())),
              'diagnostic':'Lexical grouping does not prove absence of semantic paraphrases.'}
        EvalDatasetManifest.from_dict(data)
        _save(connection,project_id,dataset_id,'eval_dataset',data)
        for case in cases:
            raw=canonical_json_bytes(fingerprints[case.revision_id])
            connection.execute('INSERT INTO evaluation_fingerprints(project_id,dataset_id,revision_id,canonical_json,digest_sha256) VALUES(?,?,?,?,?)',
                               (project_id,dataset_id,case.revision_id,raw,sha256_bytes(raw)))
        store._gov_bump(connection,row)
    return data


def read_split(store, *, project_id, dataset_id, dataset_digest, split, use, actor_id):
    allowed={'construction':'train','selection':'dev'}
    if use not in allowed or allowed[use]!=split: raise PersistenceError('SPLIT_ACCESS_DENIED','split is not authorized for this use')
    with store._read_transaction() as connection:
        dataset=_load(connection,project_id,dataset_id,'eval_dataset')
        if canonical_sha256(dataset)!=dataset_digest or not store._gov_policy(connection,project_id).permits(actor_id,'read_evaluation','eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED','dataset digest or actor invalid')
        return _read_validated(store,connection,dataset,split)


def read_training_split(store, *, project_id, dataset_id, dataset_digest, actor_id):
    """Read reviewed train cases with explicit training source permission.

    Only fingerprints of protected cases are accessed. This is an input gate,
    not approval to publish or train on the returned material.
    """
    with store._read_transaction() as connection:
        return _read_training_split_connection(store, connection, project_id=project_id, dataset_id=dataset_id, dataset_digest=dataset_digest, actor_id=actor_id)


def _read_training_split_connection(store, connection, *, project_id, dataset_id, dataset_digest, actor_id, revision_id=None):
    from mason.contracts import PermissionPurpose, PermissionStatus, SourceStatus
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    dataset = _load(connection, project_id, dataset_id, 'eval_dataset')
    policy = store._gov_policy(connection, project_id)
    if canonical_sha256(dataset) != dataset_digest or policy.digest_sha256 != dataset['policy_digest']:
        raise PersistenceError('STALE_REVISION', 'dataset or governance policy changed')
    if not policy.permits(actor_id, 'read_evaluation', 'eval_dataset'):
        raise PersistenceError('GOVERNANCE_DENIED', 'actor cannot read dataset')
    protected = _training_protected_groups(connection, project_id)
    spec = _SPECS_BY_APPEND_ATTR['sources']
    sources = store._fetch_all(connection, spec, project_id)
    result = []
    for entry in dataset['entries']:
        if entry['split'] != 'train' or (revision_id is not None and entry['revision_id'] != revision_id):
            continue
        if ('evaluation', dataset_id, entry['revision_id']) in protected:
            raise PersistenceError('STALE_REVISION', 'train family overlaps protected data')
        case, rubric = _reviewed_case(store, connection, project_id, entry['revision_id'])
        if case.digest_sha256 != entry['case_digest'] or rubric.digest_sha256 != entry['rubric_digest']:
            raise PersistenceError('STALE_REVISION', 'train case or rubric changed')
        from ..training_data.consent import require_case_consent
        require_case_consent(connection, project_id, dataset_id, dataset_digest, case)
        from ..gcai.permissions import permitted_statement
        for statement_id in store._gov_revision_statements(connection, project_id, tuple(ref[0] for ref in case.principle_refs)):
            permitted_statement(store, connection, project_id, statement_id, actor_id, 'training')
        if not case.source_refs:
            raise PersistenceError('GOVERNANCE_DENIED', 'training case requires source lineage')
        for source_id, revision, digest in case.source_refs:
            row = store._entity_row(connection, spec, project_id, (source_id, revision))
            if row is None or row['digest_sha256'] != digest or any(s.source_id == source_id and s.source_revision != revision for s in sources):
                raise PersistenceError('STALE_REVISION', 'training source changed')
            source = store._load_spec_entity_from_row(spec, row)
            if (source.status is not SourceStatus.ACCEPTED or not source.license or
                    not any(p.purpose is PermissionPurpose.TRAINING and p.status is PermissionStatus.ALLOWED
                            for p in source.permissions)):
                raise PersistenceError('GOVERNANCE_DENIED', 'training source lacks license or permission')
        result.append((case, rubric))
    return tuple(result)


def _read_validated(store,connection,dataset,split):
    if store._gov_policy(connection,dataset['project_id']).digest_sha256!=dataset['policy_digest']:
        raise PersistenceError('STALE_REVISION','evaluation governance policy changed')
    result=[]
    for entry in dataset['entries']:
        _load_fingerprint(connection,dataset['project_id'],dataset['dataset_id'],entry)
        case,rubric=_reviewed_case(store,connection,dataset['project_id'],entry['revision_id'])
        if case.digest_sha256!=entry['case_digest'] or rubric.digest_sha256!=entry['rubric_digest']:
            raise PersistenceError('STALE_REVISION','dataset artifacts changed')
        if entry['split']==split: result.append((case,rubric))
    return tuple(result)
