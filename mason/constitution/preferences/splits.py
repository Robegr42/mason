"""Group-preserving deterministic splits and purpose-gated access."""
from __future__ import annotations

from collections import Counter
from mason.contracts.canonical import canonical_sha256
from .models import ORIGINS, PreferenceAnnotation, PreferencePair, PreferenceDatasetManifest
from .grouping import group_roots, group_digest
from .service import _effective_consent, _error, _insert, _load, _may_read, _rows


def _input_digest(connection, annotations):
    return canonical_sha256({'annotations': sorted(
        (item.annotation_id, item.digest_sha256, _effective_consent(connection,item)[3])
        for item in annotations)})


def create_dataset(store, project_id, dataset_id, *, seed, actor_id, purpose='induction',
                   group_by_actor=False, group_by_document=True, ratios=(8,1,1), expected_revision=None, expected_digest=None):
    if purpose not in ('induction','evaluation'):
        raise ValueError('dataset purpose must be induction or evaluation')
    if type(group_by_actor) is not bool or type(group_by_document) is not bool:
        raise ValueError('grouping options must be boolean')
    if type(ratios) is not tuple or len(ratios) != 3 or any(type(x) is not int or x <= 0 for x in ratios):
        raise ValueError('three positive integer ratios required')
    if not isinstance(seed,str) or not seed: raise ValueError('seed required')
    with store._transaction() as connection:
        row=store._require_project_row(connection,project_id)
        store._validate_expected(connection,row,expected_revision,expected_digest)
        all_annotations=_rows(connection,project_id,PreferenceAnnotation)
        superseded={item.supersedes for item in all_annotations if item.supersedes}
        selected=[item for item in all_annotations if item.annotation_id not in superseded and _may_read(store,connection,item,actor_id,purpose)]
        if not selected: _error('INSUFFICIENT_GROUPS','no consented annotations')
        pairs={p.pair_id:p for p in _rows(connection,project_id,PreferencePair)}
        manifests = _rows(connection,project_id,PreferenceDatasetManifest)
        # Once a dataset groups an axis, later versions cannot silently discard it.
        group_by_actor = group_by_actor or any(item.group_by_actor for item in manifests)
        group_by_document = group_by_document or any(item.group_by_document for item in manifests)
        roots=group_roots(pairs,all_annotations,group_by_actor=group_by_actor,
                          group_by_document=group_by_document)
        def find(pair_id): return roots[pair_id]
        groups={}
        for item in selected: groups.setdefault(find(item.pair_id),[]).append(item)
        if len(groups) < 3: _error('INSUFFICIENT_GROUPS','three independent groups are required')
        # A previously frozen assignment is binding for all members of its group.
        prior={}
        for manifest in manifests:
            for annotation_id, _, _, split, _ in manifest.entries:
                prior.setdefault(annotation_id,set()).add(split)
        locked={}
        for item in all_annotations:
            if item.annotation_id in prior:
                locked.setdefault(find(item.pair_id),set()).update(prior[item.annotation_id])
        # Evaluation cases already frozen in another subsystem bind matching
        # preference families and lexically near-identical scenarios as well.
        from ..evaluation.repository import _load as load_evaluation
        from ..evaluation.splits import _fingerprints_related, _preference_fingerprint, _load_fingerprint
        eval_rows=connection.execute("SELECT artifact_id FROM evaluation_artifacts WHERE project_id=? AND artifact_type='eval_dataset'", (project_id,)).fetchall()
        for eval_row in eval_rows:
            evaluation=load_evaluation(connection,project_id,eval_row['artifact_id'],'eval_dataset')
            for entry in evaluation['entries']:
                fingerprint=_load_fingerprint(connection,project_id,evaluation['dataset_id'],entry)
                for pair in pairs.values():
                    if _fingerprints_related(fingerprint,_preference_fingerprint(project_id,pair)):
                        locked.setdefault(find(pair.pair_id),set()).add(entry['split'])
        if any(len(splits) > 1 for splits in locked.values()):
            _error('SPLIT_CONFLICT','previous frozen splits conflict with current grouping')
        ordered=sorted(groups, key=lambda g: canonical_sha256({'seed':seed,'group':sorted(p for p in pairs if find(p)==g)}))
        allocation={g:next(iter(locked[g])) for g in ordered if g in locked}
        # Populate any missing split before assigning the remaining components.
        for split in ('train','dev','test'):
            if split not in allocation.values():
                available=next((g for g in ordered if g not in allocation),None)
                if available is None: _error('INSUFFICIENT_GROUPS','frozen assignments cannot cover all splits')
                allocation[available]=split
        for group in ordered:
            if group in allocation: continue
            counts=Counter(allocation.values())
            split=min(zip(('train','dev','test'),ratios), key=lambda x: (counts[x[0]] / x[1], ('train','dev','test').index(x[0])))[0]
            allocation[group]=split
        entries=[]; counts=Counter()
        for group in ordered:
            digest_group=group_digest(roots, group)
            for annotation in groups[group]:
                consent=_effective_consent(connection,annotation)[3]
                split=allocation[group]
                entries.append((annotation.annotation_id,annotation.digest_sha256,consent,split,digest_group))
                choice = ('first' if annotation.choice == annotation.displayed_order[0] else 'second') if annotation.binary_eligible else annotation.choice
                order='canonical' if annotation.displayed_order == tuple(sorted(annotation.displayed_order)) else 'reversed'
                counts[(split,annotation.origin,choice,order)] += 1
        policy=canonical_sha256({'version':'1.0','purpose':purpose,'group_by_actor':group_by_actor,
                                 'group_by_document':group_by_document,'ratios':list(ratios)})
        manifest=PreferenceDatasetManifest(project_id=project_id,dataset_id=dataset_id,seed=seed,purpose=purpose,
            policy_sha256=policy,input_sha256=_input_digest(connection,all_annotations),group_by_actor=group_by_actor,group_by_document=group_by_document,ratios=ratios,
            entries=tuple(sorted(entries)),counts=tuple(sorted((*key,value) for key,value in counts.items())))
        changed=_insert(connection,manifest)
        if changed: store._gov_bump(connection,row)
        return manifest


def read_split(store, project_id, dataset_id, *, manifest_digest, split, use, actor_id, confirmatory=False, origin=None):
    """Train for generation, dev for selection, test only for confirmed final evaluation."""
    permitted={'generation':'train','selection':'dev','confirmatory':'test'}
    if use not in permitted or split != permitted[use]: _error('SPLIT_ACCESS_DENIED','use is incompatible with split')
    if origin is not None and origin not in ORIGINS: raise ValueError('invalid origin filter')
    if type(confirmatory) is not bool or (use == 'confirmatory' and not confirmatory):
        _error('SPLIT_ACCESS_DENIED','explicit confirmatory access is required')
    with store._read_transaction() as connection:
        return _read_split_connection(store, connection, project_id, dataset_id, manifest_digest=manifest_digest,
                                      split=split, use=use, actor_id=actor_id, confirmatory=confirmatory, origin=origin)


def read_training_split(store, project_id, dataset_id, *, manifest_digest, actor_id):
    """Read eligible train annotations; this alone does not authorize export.

    Source permissions, review, quality and release lineage must be checked by
    the caller. Protected evaluation families are checked using fingerprints,
    without opening the evaluation cases or their test split.
    """
    with store._read_transaction() as connection:
        return _read_training_split_connection(store, connection, project_id, dataset_id, manifest_digest=manifest_digest, actor_id=actor_id)


def _read_training_split_connection(store, connection, project_id, dataset_id, *, manifest_digest, actor_id):
    items = _read_split_connection(store, connection, project_id, dataset_id,
        manifest_digest=manifest_digest, split='train', use='generation', actor_id=actor_id)
    from ..evaluation.splits import _training_protected_groups
    protected = _training_protected_groups(connection, project_id)
    result = []
    for pair, annotation in items:
        if ('preference', pair.pair_id) in protected:
            _error('STALE_REVISION', 'training group overlaps a protected evaluation family')
        if _may_read(store, connection, annotation, actor_id, 'training'):
            result.append((pair, annotation))
    return tuple(result)


def _read_split_connection(store, connection, project_id, dataset_id, *, manifest_digest, split, use, actor_id, confirmatory=False, origin=None):
    """Read a previously checked split in the caller's existing transaction."""
    permitted = {'generation': 'train', 'selection': 'dev', 'confirmatory': 'test'}
    if use not in permitted or split != permitted[use]: _error('SPLIT_ACCESS_DENIED', 'use is incompatible with split')
    if origin is not None and origin not in ORIGINS: raise ValueError('invalid origin filter')
    if type(confirmatory) is not bool or (use == 'confirmatory' and not confirmatory):
        _error('SPLIT_ACCESS_DENIED', 'explicit confirmatory access is required')
    manifest=_load(connection,project_id,PreferenceDatasetManifest,dataset_id)
    if manifest.digest_sha256 != manifest_digest: _error('STALE_REVISION','manifest digest mismatch')
    if manifest.purpose != 'induction' and use != 'confirmatory':
        _error('SPLIT_ACCESS_DENIED','evaluation-only datasets cannot drive induction')
    all_annotations=_rows(connection,project_id,PreferenceAnnotation)
    if _input_digest(connection,all_annotations) != manifest.input_sha256:
        _error('STALE_REVISION','annotation or consent inputs changed')
    superseded={a.supersedes for a in all_annotations if a.supersedes}
    pairs={p.pair_id:p for p in _rows(connection,project_id,PreferencePair)}
    manifests=_rows(connection,project_id,PreferenceDatasetManifest)
    roots=group_roots(pairs,all_annotations,
        group_by_actor=any(item.group_by_actor for item in manifests),
        group_by_document=any(item.group_by_document for item in manifests))
    observed={}
    for recorded in manifests:
        for item_id,_,_,item_split,_ in recorded.entries:
            item=_load(connection,project_id,PreferenceAnnotation,item_id)
            observed.setdefault(roots[item.pair_id],set()).add(item_split)
    if any(len(values) > 1 for values in observed.values()):
        _error('STALE_REVISION','current groups bridge previously frozen splits')
    result=[]
    # Any changed consent, correction or value invalidates the frozen manifest as a whole.
    for annotation_id,digest,consent_digest,entry_split,stored_group in manifest.entries:
        annotation=_load(connection,project_id,PreferenceAnnotation,annotation_id)
        if (group_digest(roots,roots[annotation.pair_id]) != stored_group or
                annotation.digest_sha256 != digest or annotation_id in superseded or
                _effective_consent(connection,annotation)[3] != consent_digest or
                not _may_read(store,connection,annotation,actor_id,manifest.purpose)):
            _error('STALE_REVISION','dataset consent or annotation is no longer current')
        if entry_split == split and (origin is None or annotation.origin == origin):
            purpose='evaluation' if split == 'test' else 'induction'
            if not _may_read(store,connection,annotation,actor_id,purpose):
                _error('GOVERNANCE_DENIED','purpose or visibility is not authorized')
            result.append((_load(connection,project_id,PreferencePair,annotation.pair_id),annotation))
    return tuple(result)
