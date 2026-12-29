"""Strict provisional v1 JSONL interchange, independent of any trainer."""
from mason.contracts.canonical import canonical_json_bytes, parse_json_object


def _text(value):
    return type(value) is str and bool(value.strip())


def _messages(value):
    if type(value) is not list or not value:
        raise ValueError('messages must be a nonempty list')
    for message in value:
        if (type(message) is not dict or set(message) != {'role', 'content'} or
                message['role'] not in ('system', 'user', 'assistant') or not _text(message['content'])):
            raise ValueError('invalid message')
    if value[-1]['role'] != 'user':
        raise ValueError('last message must be a user request')


def validate_record(record, kind):
    if type(record) is not dict:
        raise ValueError('record must be an object')
    if kind == 'sft':
        if set(record) != {'messages', 'response'} or not _text(record['response']):
            raise ValueError('invalid SFT record')
        _messages(record['messages'])
    elif kind == 'preferences':
        if (set(record) != {'prompt', 'chosen', 'rejected'} or
                not all(_text(record[key]) for key in ('prompt', 'chosen', 'rejected')) or
                record['chosen'] == record['rejected']):
            raise ValueError('invalid preference record')
    else:
        raise ValueError('unsupported training record kind')
    return record


def write_record(record, *, kind, schema_version='1.0'):
    if schema_version != '1.0':
        raise ValueError('unsupported training schema')
    return canonical_json_bytes(validate_record(record, kind)) + b'\n'


def read_record(line, *, kind, schema_version='1.0'):
    if schema_version != '1.0' or type(line) is not bytes or not line.endswith(b'\n') or line.count(b'\n') != 1:
        raise ValueError('unsupported schema or invalid JSONL framing')
    record = validate_record(parse_json_object(line[:-1]), kind)
    if write_record(record, kind=kind, schema_version=schema_version) != line:
        raise ValueError('noncanonical JSONL record')
    return record
