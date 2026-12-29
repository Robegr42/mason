"""Local atomic training package export and strict v1 interchange reader."""
import os
import re
import ctypes
import secrets
import shutil
import stat
from pathlib import Path

from mason.contracts.canonical import canonical_json_bytes, canonical_sha256, parse_json_object, sha256_bytes
from ..persistence.errors import PersistenceError
from ..persistence.runs import RunCreate, RunOutputRef, RunStatus
from .datasets import validate_dataset
from .format import read_record, write_record
from .repository import validate_candidate
from .review import require_dataset_approved

_NAME=re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z')
_FILES=('sft.jsonl','preferences.jsonl','provenance.jsonl')


def _authorizations(store, connection, project_id, item, actor_id):
    from mason.contracts import PermissionPurpose
    from ..persistence.sqlite import _SPECS_BY_APPEND_ATTR
    from ..evaluation.repository import _load as load_evaluation
    from ..preferences.models import PreferenceAnnotation
    from ..preferences.service import _effective_consent, _load as load_preference
    from ..training_data.consent import require_case_consent
    from ..gcai.permissions import permitted_statement
    spec=_SPECS_BY_APPEND_ATTR['sources']; sources=[]
    for source_id,revision,digest in item['source_refs']:
        row=store._entity_row(connection,spec,project_id,(source_id,revision))
        source=store._load_spec_entity_from_row(spec,row)
        permission=next(p for p in source.permissions if p.purpose is PermissionPurpose.TRAINING)
        sources.append({'source_id':source_id,'source_revision':revision,'source_digest':digest,
                        'license':source.license,'purpose':'training','status':permission.status.value,
                        'permission_digest':canonical_sha256(permission.to_dict())})
    case=load_evaluation(connection,project_id,item['case_revision_id'],'test_case_revision')
    consent=require_case_consent(connection,project_id,item['dataset_id'],item['dataset_digest'],case)
    statement_ids=set(store._gov_revision_statements(connection,project_id,tuple(ref[0] for ref in case.principle_refs)))
    annotation_digest=None
    if item['annotation_id'] is not None:
        annotation=load_preference(connection,project_id,PreferenceAnnotation,item['annotation_id'])
        annotation_digest=_effective_consent(connection,annotation)[3]
        statement_ids.update(ref[0] for ref in annotation.value_refs)
    statements=[]
    for identifier in sorted(statement_ids):
        statement,digest=permitted_statement(store,connection,project_id,identifier,actor_id,'training')
        statements.append({'statement_id':identifier,'statement_digest':statement.digest_sha256,'permission_digest':digest})
    return {'sources':sources,'case_consent_digest':canonical_sha256(consent),
            'annotation_consent_digest':annotation_digest,'statement_permissions':statements}


def _compile(store, connection, project_id, dataset_id, actor_id, *, permission_action='export_training'):
    manifest=validate_dataset(store,connection,project_id,dataset_id)
    data=manifest.to_dict()
    policy=store._gov_policy(connection,project_id)
    if not policy.permits(actor_id,permission_action,'training_dataset'):
        raise PersistenceError('GOVERNANCE_DENIED','training package use is not authorized')
    review=require_dataset_approved(store,connection,project_id,manifest)
    shards={'sft':[],'preferences':[]}; provenance=[]
    for entry in data['entries']:
        candidate=validate_candidate(store,connection,project_id,entry['candidate_id'])
        item=candidate.to_dict(); kind=item['kind']
        authorizations=_authorizations(store,connection,project_id,item,actor_id)
        line=write_record(item.pop('record'),kind=kind)
        index=len(shards[kind]); shards[kind].append(line)
        provenance.append({'kind':kind,'index':index,'row_sha256':sha256_bytes(line),
                           'candidate':item,'candidate_digest':candidate.digest_sha256,'authorizations':authorizations,
                           'review_id':entry['review_id'],'review_digest':entry['review_digest']})
    files={'sft.jsonl':b''.join(shards['sft']), 'preferences.jsonl':b''.join(shards['preferences']),
           'provenance.jsonl':b''.join(canonical_json_bytes(item)+b'\n' for item in provenance)}
    package={'record_type':'training_package','schema_version':'1.0','status':'training_ready',
             'compatible_with_mason':False,'dataset':data,'dataset_digest':manifest.digest_sha256,
             'dataset_review_id':review['review_id'],'dataset_review_digest':canonical_sha256(review),
             'files':[{'path':name,'sha256':sha256_bytes(files[name]),'bytes':len(files[name])} for name in _FILES]}
    files['manifest.json']=canonical_json_bytes(package)
    return files


def _base_and_target(root, package_name):
    if type(package_name) is not str or not _NAME.fullmatch(package_name) or package_name in ('.','..'):
        raise ValueError('package name must be a safe path component')
    base=Path(root).absolute()
    for part in (base,*base.parents):
        if part.is_symlink():
            raise ValueError('export root cannot contain symbolic links')
    if not base.is_dir():
        raise ValueError('export root must exist and be a directory')
    return base,base/package_name


def _open_directory(path):
    """Open each absolute component without following symbolic links."""
    fd=os.open('/',os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in Path(os.path.abspath(path)).parts[1:]:
            child=os.open(part,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd); fd=child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_file(dir_fd, name, *, max_bytes=None):
    fd=os.open(name,os.O_RDONLY | os.O_NOFOLLOW,dir_fd=dir_fd)
    with os.fdopen(fd,'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('package entry must be a regular file')
        if max_bytes is not None:
            if os.fstat(stream.fileno()).st_size > max_bytes:
                raise ValueError('package byte limit exceeded')
            content=stream.read(max_bytes+1)
            if len(content)>max_bytes: raise ValueError('package byte limit exceeded')
            return content
        return stream.read()


def _matches(root_fd, name, files):
    try:
        target_fd=os.open(name,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=root_fd)
    except OSError:
        return False
    try:
        return set(os.listdir(target_fd)) == set(files) and all(_read_file(target_fd,key)==value for key,value in files.items())
    except (OSError, ValueError):
        return False
    finally:
        os.close(target_fd)


def _rename_noreplace(root_fd, source, target):
    libc=ctypes.CDLL(None,use_errno=True)
    func=getattr(libc,'renameat2',None)
    if func is None: raise OSError('atomic non-overwriting rename unavailable')
    func.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    func.restype=ctypes.c_int
    if func(root_fd,os.fsencode(source),root_fd,os.fsencode(target),1):
        code=ctypes.get_errno()
        raise OSError(code,os.strerror(code))


def export_dataset(store, *, project_id, dataset_id, actor_id, root, package_name, run_id,
                   expected_revision, expected_digest=None):
    """Export only a currently reviewed dataset; no network or trainer is used."""
    base,target=_base_and_target(root,package_name)
    state=store.get_state(project_id)
    if state.revision != expected_revision or (expected_digest is not None and state.digest_sha256 != expected_digest):
        raise PersistenceError('STALE_REVISION','project changed')
    with store._read_transaction() as connection:
        policy=store._gov_policy(connection,project_id)
        files=_compile(store,connection,project_id,dataset_id,actor_id)
    manifest_digest=sha256_bytes(files['manifest.json'])
    input_digest=canonical_sha256({'dataset_id':dataset_id,'package_manifest':manifest_digest})
    config_digest=canonical_sha256({'format':'1.0','target':'local'})
    try:
        existing=store.get_run(project_id,run_id)
    except PersistenceError as exc:
        if exc.code != 'RUN_NOT_FOUND': raise
        existing=None
    if existing is not None:
        root_fd=_open_directory(base)
        try:
            matches=_matches(root_fd,package_name,files)
        finally:
            os.close(root_fd)
        if (existing.status is RunStatus.COMPLETED and existing.kind=='training-export' and
                existing.input_sha256==input_digest and existing.config_sha256==config_digest and
                existing.policy_sha256==policy.digest_sha256 and len(existing.outputs)==1 and
                existing.outputs[0].digest_sha256==manifest_digest and matches):
            return target
        raise PersistenceError('RUN_INPUT_MISMATCH','export run differs or is incomplete')
    run=store.create_run(RunCreate(project_id=project_id,run_id=run_id,kind='training-export',
        input_sha256=input_digest,config_sha256=config_digest,policy_sha256=policy.digest_sha256))
    run=store.update_run(project_id,run_id,expected_version=run.version,status=RunStatus.RUNNING)
    stage=None; published=False; root_fd=None
    try:
        root_fd=_open_directory(base)
        with store._transaction() as connection:
            row=store._require_project_row(connection,project_id)
            store._validate_expected(connection,row,expected_revision,expected_digest)
            current=_compile(store,connection,project_id,dataset_id,actor_id)
            if current != files:
                raise PersistenceError('STALE_REVISION','training package inputs changed')
            if package_name in os.listdir(root_fd):
                if not _matches(root_fd,package_name,files): raise FileExistsError('existing package differs or is incomplete')
            else:
                stage='.training-'+secrets.token_hex(16)
                os.mkdir(stage,0o700,dir_fd=root_fd)
                stage_fd=os.open(stage,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=root_fd)
                try:
                    stage_stat=os.fstat(stage_fd)
                    for name, content in files.items():
                        file_fd=os.open(name,os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,0o600,dir_fd=stage_fd)
                        with os.fdopen(file_fd,'wb') as stream:
                            stream.write(content); stream.flush(); os.fsync(stream.fileno())
                    os.fsync(stage_fd)
                finally: os.close(stage_fd)
                _rename_noreplace(root_fd,stage,package_name); stage=None; published=True
                published_fd=os.open(package_name,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=root_fd)
                try:
                    current_stat=os.fstat(published_fd)
                    if (current_stat.st_dev,current_stat.st_ino)!=(stage_stat.st_dev,stage_stat.st_ino):
                        raise OSError('export directory changed during publication')
                finally: os.close(published_fd)
                os.fsync(root_fd)
    except BaseException:
        if published and root_fd is not None: shutil.rmtree(package_name,dir_fd=root_fd)
        store.update_run(project_id,run_id,expected_version=run.version,status=RunStatus.FAILED)
        raise
    finally:
        if stage is not None and root_fd is not None:
            try: shutil.rmtree(stage,dir_fd=root_fd)
            except FileNotFoundError: pass
        if root_fd is not None: os.close(root_fd)
    store.update_run(project_id,run_id,expected_version=run.version,status=RunStatus.COMPLETED,
        outputs=(RunOutputRef(artifact_type='training-package',artifact_id=dataset_id,digest_sha256=manifest_digest),))
    return target


def read_package(path, *, expected_manifest_digest, max_total_bytes=None, max_lines=None):
    """Verify and read a package using an externally trusted manifest digest."""
    if max_total_bytes is not None and (type(max_total_bytes) is not int or max_total_bytes < 1):
        raise ValueError('max_total_bytes must be positive')
    if max_lines is not None and (type(max_lines) is not int or max_lines < 1):
        raise ValueError('max_lines must be positive')
    try:
        root_fd=_open_directory(path)
        try:
            if set(os.listdir(root_fd)) != {*_FILES,'manifest.json'}:
                raise ValueError('package has missing or unknown files')
            package_files={name:_read_file(root_fd,name,max_bytes=max_total_bytes) for name in (*_FILES,'manifest.json')}
        finally:
            os.close(root_fd)
    except OSError as exc:
        raise ValueError('package must contain only regular files without symbolic links') from exc
    if max_total_bytes is not None and sum(map(len,package_files.values()))>max_total_bytes:
        raise ValueError('package byte limit exceeded')
    if max_lines is not None and sum(package_files[name].count(b'\n') for name in _FILES)>max_lines:
        raise ValueError('package line limit exceeded')
    raw=package_files['manifest.json']
    if sha256_bytes(raw) != expected_manifest_digest:
        raise ValueError('manifest digest mismatch')
    manifest=parse_json_object(raw)
    keys={'record_type','schema_version','status','compatible_with_mason','dataset','dataset_digest',
          'dataset_review_id','dataset_review_digest','files'}
    if (set(manifest)!=keys or canonical_json_bytes(manifest)!=raw or manifest['record_type']!='training_package' or
            manifest['schema_version']!='1.0' or manifest['status']!='training_ready' or manifest['compatible_with_mason'] is not False):
        raise ValueError('invalid package manifest')
    from .models import TrainingDatasetManifest, TrainingExampleCandidate
    dataset=TrainingDatasetManifest.from_dict(manifest['dataset'])
    if dataset.digest_sha256 != manifest['dataset_digest']:
        raise ValueError('dataset digest mismatch')
    from ..core.fields import require_hash, require_id
    require_id(manifest['dataset_review_id'],'dataset_review_id')
    require_hash(manifest['dataset_review_digest'],'dataset_review_digest')
    expected_files=manifest['files']
    if (type(expected_files) is not list or len(expected_files)!=len(_FILES) or
            any(type(item) is not dict for item in expected_files) or [item.get('path') for item in expected_files]!=list(_FILES)):
        raise ValueError('invalid package file list')
    contents={}
    for entry in expected_files:
        if set(entry)!={'path','sha256','bytes'}: raise ValueError('invalid file descriptor')
        content=package_files[entry['path']]
        if sha256_bytes(content)!=entry['sha256'] or len(content)!=entry['bytes']:
            raise ValueError('file digest mismatch')
        contents[entry['path']]=content
    rows={kind:[read_record(line,kind=kind) for line in contents[kind+'.jsonl'].splitlines(keepends=True)]
          for kind in ('sft','preferences')}
    provenance=[]
    for line in contents['provenance.jsonl'].splitlines(keepends=True):
        if not line.endswith(b'\n'): raise ValueError('invalid provenance framing')
        item=parse_json_object(line[:-1])
        if canonical_json_bytes(item)+b'\n' != line or set(item)!={'kind','index','row_sha256','candidate','candidate_digest','authorizations','review_id','review_digest'}:
            raise ValueError('invalid provenance record')
        kind=item['kind']; index=item['index']
        if kind not in rows or type(index) is not int or not 0<=index<len(rows[kind]): raise ValueError('invalid provenance index')
        if (type(item['candidate']) is not dict or sha256_bytes(write_record(rows[kind][index],kind=kind))!=item['row_sha256'] or
                item['candidate'].get('split')!='train'):
            raise ValueError('provenance or split mismatch')
        candidate=TrainingExampleCandidate.from_dict({**item['candidate'],'record':rows[kind][index]})
        if candidate.digest_sha256 != item['candidate_digest'] or item['candidate']['kind'] != kind:
            raise ValueError('candidate provenance digest mismatch')
        entries=[entry for entry in dataset.to_dict()['entries'] if entry['candidate_id']==item['candidate']['candidate_id']]
        if (len(entries)!=1 or entries[0]['candidate_digest']!=item['candidate_digest'] or
                entries[0]['review_id']!=item['review_id'] or entries[0]['review_digest']!=item['review_digest']):
            raise ValueError('candidate review is not in manifest')
        auth=item['authorizations']
        if (type(auth) is not dict or set(auth)!={'sources','case_consent_digest','annotation_consent_digest','statement_permissions'} or
                type(auth['sources']) is not list or type(auth['statement_permissions']) is not list):
            raise ValueError('invalid authorization evidence')
        require_hash(auth['case_consent_digest'],'case_consent_digest')
        if item['candidate']['annotation_id'] is None:
            if auth['annotation_consent_digest'] is not None: raise ValueError('unexpected annotation consent')
        else:
            require_hash(auth['annotation_consent_digest'],'annotation_consent_digest')
        refs=[]
        for source in auth['sources']:
            if (type(source) is not dict or set(source)!={'source_id','source_revision','source_digest','license','purpose','status','permission_digest'} or
                    source['purpose']!='training' or source['status']!='allowed' or not source['license']):
                raise ValueError('invalid source authorization')
            require_hash(source['permission_digest'],'permission_digest')
            refs.append([source['source_id'],source['source_revision'],source['source_digest']])
        if refs != item['candidate']['source_refs']: raise ValueError('authorization sources differ from lineage')
        for statement in auth['statement_permissions']:
            if type(statement) is not dict or set(statement)!={'statement_id','statement_digest','permission_digest'}:
                raise ValueError('invalid statement authorization')
            require_id(statement['statement_id'],'statement_id'); require_hash(statement['statement_digest'],'statement_digest')
            require_hash(statement['permission_digest'],'permission_digest')
        provenance.append(item)
    if (len(provenance)!=sum(map(len,rows.values())) or len(provenance)!=len(dataset.to_dict()['entries']) or
            len({(x['kind'],x['index']) for x in provenance})!=len(provenance) or
            len({x['candidate']['candidate_id'] for x in provenance})!=len(provenance)):
        raise ValueError('provenance is incomplete or duplicated')
    return manifest,rows,provenance
