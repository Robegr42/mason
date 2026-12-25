"""Deterministic local release packages with integrity-checked publication."""
from __future__ import annotations

import ctypes
import errno
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from mason.contracts.canonical import canonical_json_bytes, sha256_bytes
from ..persistence.errors import PersistenceError
from .service import get_release

_SAFE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z')


def compile_release(store, project_id: str, release_id: str, *, target: str = 'local') -> dict[str, bytes]:
    """Render from a persisted verified release; public export needs a policy contract."""
    if target != 'local':
        raise PersistenceError('EXPORT_POLICY_REQUIRED', 'public export requires an explicit export policy')
    release = get_release(store, project_id, release_id)
    snapshot = release.snapshot
    sections = []
    mapping = []
    for section in snapshot['composition']['sections']:
        entries = []
        for entry in section['entries']:
            if entry['basis'] != 'approved_revision':
                continue
            clean = {key: entry[key] for key in ('principle_id','revision_id','revision_digest_sha256','text','label','title',
                     'content_type','modality','language','scope','conditions','exceptions','authority_ref','source_refs')}
            index = len(entries)
            entries.append(clean)
            mapping.append({'principle_id': entry['principle_id'], 'revision_id': entry['revision_id'],
                            'section': section['section'], 'json_pointer': f"/sections/{len(sections)}/entries/{index}"})
        sections.append({'section':section['section'], 'entries':entries})
    constitution = {'record_type':'compiled_constitution','schema_version':'1.0','project_id':project_id,
                    'release_id':release_id,'version':release.version,'content_sha256':release.content_sha256,
                    'behavioral_evaluation':'not_run','sections':sections}
    markdown = [f'# Constitución {release.version}', '', f'Release: {release_id}', '',
                'Evaluación conductual: no ejecutada.', '']
    for section in sections:
        markdown.extend([f"## {section['section']}", ''])
        for entry in section['entries']:
            markdown.extend([f"### {entry['principle_id']} / {entry['revision_id']}", '',
                             json.dumps(entry['text'], ensure_ascii=False), '',
                             f"Modalidad: {entry['modality']}",
                             'Condiciones: ' + json.dumps(entry['conditions'], ensure_ascii=False),
                             'Excepciones: ' + json.dumps(entry['exceptions'], ensure_ascii=False),
                             'Ámbito: ' + json.dumps(entry['scope'], ensure_ascii=False, sort_keys=True),
                             f"Autoridad: {entry['authority_ref'] or 'no especificada'}",
                             'Referencias: ' + json.dumps(entry['source_refs'], ensure_ascii=False, sort_keys=True), ''])
    allowed_ids = {e['revision_id'] for s in sections for e in s['entries']}
    edges = []
    for edge in snapshot['relations']:
        if edge['from_revision_id'] in allowed_ids and edge['to_revision_id'] in allowed_ids:
            edges.append({key:edge[key] for key in ('relation_id','from_revision_id','to_revision_id','kind','status','scope','condition','authority_ref') if key in edge})
    graph = {'record_type':'release_graph','schema_version':'1.0','project_id':project_id,
             'release_id':release_id,'nodes':sorted(allowed_ids),'relations':edges}
    json_bytes = canonical_json_bytes(constitution)
    # JSON is a strict subset of YAML 1.2; preserving it avoids implicit scalar coercion.
    files = {'constitution.json':json_bytes, 'constitution.yaml':json_bytes + b'\n',
             'constitution.md':('\n'.join(markdown) + '\n').encode('utf-8'), 'graph.json':canonical_json_bytes(graph)}
    manifest = {'record_type':'artifact_manifest','schema_version':'1.0','project_id':project_id,
                'release_id':release_id,'release_sha256':release.digest_sha256,'target':target,
                'behavioral_evaluation':'not_run','files':[{'path':path,'sha256':sha256_bytes(data)}
                    for path,data in sorted(files.items())], 'revisions':mapping}
    files['manifest.json'] = canonical_json_bytes(manifest)
    return files


def _rename_noreplace(source: Path, target: Path) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    func = getattr(libc, 'renameat2', None)
    if func is None:
        raise OSError(errno.ENOSYS, 'atomic non-overwriting rename is unavailable')
    func.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    func.restype = ctypes.c_int
    if func(-100, os.fsencode(source), -100, os.fsencode(target), 1) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def export_release(store, project_id: str, release_id: str, *, root: Path | str,
                   package_name: str, target: str = 'local', dry_run: bool = False):
    """Publish an immutable package, or return its prospective bytes in dry-run."""
    if not isinstance(package_name, str) or not _SAFE_NAME.fullmatch(package_name) or package_name in ('.', '..'):
        raise ValueError('package_name must be a safe single relative path component')
    if type(dry_run) is not bool:
        raise ValueError('dry_run must be bool')
    files = compile_release(store, project_id, release_id, target=target)
    if dry_run:
        return files
    base = Path(root).absolute()
    for part in (base, *base.parents):
        if part.is_symlink():
            raise ValueError('export root cannot contain symbolic links')
    if not base.is_dir():
        raise ValueError('export root must be an existing directory')
    target_path = base / package_name
    if target_path.exists() or target_path.is_symlink():
        if target_path.is_symlink() or not target_path.is_dir():
            raise FileExistsError(target_path)
        existing = {path.name for path in target_path.iterdir()}
        if existing != set(files) or any((target_path / name).is_symlink() or not (target_path / name).is_file()
                                        or (target_path / name).read_bytes() != data for name, data in files.items()):
            raise FileExistsError('existing package differs or is incomplete')
        return target_path
    stage = Path(tempfile.mkdtemp(prefix='.release-', dir=base))
    try:
        for name, data in files.items():
            path = stage / name
            with path.open('xb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        _rename_noreplace(stage, target_path)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return target_path
