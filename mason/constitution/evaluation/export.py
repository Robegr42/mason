"""Local deterministic evaluation packages; public and training export are blocked."""
import os
import re
import shutil
import tempfile
from pathlib import Path
from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, sha256_bytes
from ..persistence.errors import PersistenceError
from ..releases.compile import _rename_noreplace
from .repository import _load
from .protocol import open_test_once
from .splits import read_split

_SAFE=re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z')


def export_cases(store, *, project_id, dataset_id, dataset_digest, protocol_id, actor_id, split,
                 root, package_name, target='evaluation', dry_run=False, expected_revision=None):
    if target!='evaluation': raise PersistenceError('EXPORT_POLICY_REQUIRED','only local evaluation export is available')
    if split not in ('train','dev','test') or type(dry_run) is not bool:
        raise ValueError('valid split and dry_run boolean required')
    if not isinstance(package_name,str) or not _SAFE.fullmatch(package_name) or package_name in ('.','..'):
        raise ValueError('unsafe package name')
    base=Path(root).absolute()
    if any(part.is_symlink() for part in (base,*base.parents)) or not base.is_dir():
        raise ValueError('export root must be an existing directory without symlinks')
    destination=base/package_name
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise FileExistsError(destination)
    with store._read_transaction() as connection:
        protocol=_load(connection,project_id,protocol_id,'experiment_protocol')
        dataset=_load(connection,project_id,dataset_id,'eval_dataset')
        if not store._gov_policy(connection,project_id).permits(actor_id,'export_evaluation','eval_dataset'):
            raise PersistenceError('GOVERNANCE_DENIED','evaluation export is not authorized')
        if (protocol['actor_id']!=actor_id or protocol['dataset_id']!=dataset_id or
                protocol['dataset_digest']!=dataset_digest or canonical_sha256(dataset)!=dataset_digest):
            raise PersistenceError('REFERENCE_MISMATCH','protocol, actor or dataset differs')
    if split=='test':
        if destination.exists(): raise FileExistsError('test package already exists')
        items=open_test_once(store,project_id=project_id,dataset_id=dataset_id,dataset_digest=dataset_digest,
                             protocol_id=protocol_id,actor_id=actor_id,expected_revision=expected_revision)
    else:
        items=read_split(store,project_id=project_id,dataset_id=dataset_id,dataset_digest=dataset_digest,
                         split=split,use='construction' if split=='train' else 'selection',actor_id=actor_id)
    cases=sorted((case.to_dict() for case,_ in items),key=lambda x:x['revision_id'])
    rubrics={rubric.rubric_id:rubric.to_dict() for _,rubric in items}
    files={'eval_cases.jsonl':b''.join(canonical_json_bytes(case)+b'\n' for case in cases),
           'judge_rubrics.jsonl':b''.join(canonical_json_bytes(rubrics[key])+b'\n' for key in sorted(rubrics))}
    manifest={'record_type':'evaluation_export_manifest','schema_version':'1.0','project_id':project_id,
              'release_id':dataset['release_id'],'release_digest':dataset['release_digest'],
              'dataset_id':dataset_id,'dataset_digest':dataset_digest,'protocol_id':protocol_id,
              'protocol_digest':canonical_sha256(protocol),'split':split,'target':'local_evaluation',
              'behavioral_evaluation':'not_run','files':[{'path':key,'sha256':sha256_bytes(value)} for key,value in sorted(files.items())]}
    files['manifest.json']=canonical_json_bytes(manifest)
    if dry_run: return files
    if destination.exists():
        existing={item.name for item in destination.iterdir()}
        if existing!=set(files) or any((destination/name).is_symlink() or not (destination/name).is_file() or (destination/name).read_bytes()!=data for name,data in files.items()):
            raise FileExistsError('existing package differs or is incomplete')
        return destination
    stage=Path(tempfile.mkdtemp(prefix='.evaluation-',dir=base))
    try:
        for name,data in files.items():
            with (stage/name).open('xb') as stream:
                stream.write(data); stream.flush(); os.fsync(stream.fileno())
        _rename_noreplace(stage,destination)
    finally:
        if stage.exists(): shutil.rmtree(stage)
    return destination
