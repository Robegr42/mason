"""Strict, bounded UTF-8 JSONL preference import."""
from pathlib import Path
from mason.contracts.canonical import parse_json_object
from .models import PreferencePair, PreferenceAnnotation, ConsentEvent
from .service import register_batch

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_LINE_BYTES = 256 * 1024


def import_jsonl(store, project_id, path, *, expected_revision=None, expected_digest=None):
    path=Path(path)
    with path.open('rb') as source:
        raw=source.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES: raise ValueError('preference JSONL exceeds size limit')
    records={PreferencePair:[],PreferenceAnnotation:[],ConsentEvent:[]}
    kinds={cls.RECORD_TYPE:cls for cls in records}
    lines=raw.split(b'\n')
    if lines and lines[-1] == b'': lines.pop()
    for index,line in enumerate(lines,1):
        if line.endswith(b'\r'): line=line[:-1]
        if not line.strip(): raise ValueError(f'blank JSONL line {index}')
        if len(line) > MAX_LINE_BYTES: raise ValueError(f'JSONL line {index} exceeds size limit')
        data=parse_json_object(line)
        cls=kinds.get(data.get('record_type'))
        if cls is None: raise ValueError(f'unsupported record on JSONL line {index}')
        try: record=cls.from_dict(data)
        except (TypeError,ValueError,KeyError) as exc: raise ValueError(f'invalid record on JSONL line {index}') from exc
        if record.project_id != project_id: raise ValueError(f'cross-project record on JSONL line {index}')
        records[cls].append(record)
    return register_batch(store,project_id,tuple(records[PreferencePair]),tuple(records[PreferenceAnnotation]),
                          consent_events=tuple(records[ConsentEvent]),expected_revision=expected_revision,expected_digest=expected_digest)
