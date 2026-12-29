"""Explicit field-selected JSON/JSONL and CSV/TSV extraction."""
from __future__ import annotations

from dataclasses import dataclass
import csv
import io
import json

from mason.data.document import (Block, Diagnostic, ExtractionResult,
                                 ExtractionState, Provenance, Severity,
                                 stable_block_id)
from .archive import make_document

RECORD_FORMATS = ("json", "jsonl", "csv", "tsv")


def _failure(code: str, message: str, details: dict | None = None) -> ExtractionResult:
    return ExtractionResult(ExtractionState.FAILED, diagnostics=(
        Diagnostic(code, message, Severity.ERROR, "extract", details=details or {}),))


def _reject_constant(value: str):
    raise ValueError(f"non-standard JSON constant: {value}")


def _no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _loads_strict(text: str):
    return json.loads(text, parse_constant=_reject_constant,
                      object_pairs_hook=_no_duplicate_keys)


@dataclass(frozen=True, slots=True)
class RecordsExtractor:
    format: str = "json"
    fields: tuple[str, ...] = ()
    encoding: str = "utf-8"
    null_values: tuple[str, ...] = ("",)
    delimiter: str | None = None
    header: bool = True
    max_records: int = 100_000
    max_output_chars: int = 16 * 1024 * 1024
    max_field_chars: int = 1024 * 1024
    max_bytes: int = 16 * 1024 * 1024
    version = "1.0"

    def __post_init__(self) -> None:
        if self.format not in RECORD_FORMATS:
            raise ValueError("unsupported records format")
        if type(self.fields) is not tuple or not self.fields:
            raise ValueError("records extractor requires explicit fields")
        if self.encoding not in {"utf-8", "utf-8-sig"}:
            raise ValueError("unsupported records encoding")
        if type(self.header) is not bool or self.header is not True:
            raise ValueError("only headered CSV/TSV is supported")
        if self.delimiter is not None and (type(self.delimiter) is not str
                                           or len(self.delimiter) != 1):
            raise ValueError("delimiter must be one character or null")
        for name in ("max_records", "max_output_chars", "max_field_chars",
                     "max_bytes"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be positive")

    @property
    def name(self) -> str:
        return self.format

    @property
    def formats(self) -> tuple[str, ...]:
        return (self.format,)

    def available(self) -> bool:
        return True

    def _resolved_delimiter(self) -> str:
        if self.delimiter is not None:
            return self.delimiter
        return "\t" if self.format == "tsv" else ","

    def configuration(self) -> dict[str, object]:
        return {
            "format": self.format, "version": self.version,
            "profile": "explicit-fields-1",
            "fields": list(self.fields), "encoding": self.encoding,
            "null_values": list(self.null_values),
            "delimiter": (self._resolved_delimiter()
                          if self.format in {"csv", "tsv"} else None),
            "header": self.header,
            "max_records": self.max_records,
            "max_output_chars": self.max_output_chars,
            "max_field_chars": self.max_field_chars,
            "policy": "one-document-per-file-1",
        }

    def extract(self, source):
        record = source.record
        if record.document_id is None:
            return _failure("DOCUMENT_ID_REQUIRED", "Source requires a document ID")
        raw = source.content
        if len(raw) > self.max_bytes:
            return _failure("DOCUMENT_TOO_LARGE",
                            "Structured text exceeds configured byte limit")
        if not raw:
            return _failure("EMPTY_TEXT", "Empty structured text cannot form a document")
        try:
            text = raw.decode(self.encoding, errors="strict")
        except UnicodeDecodeError as exc:
            return _failure("DECODE_ERROR", "Structured text is not valid configured UTF-8",
                            {"offset": exc.start, "codec": self.encoding})
        bad = next(((index, ord(ch)) for index, ch in enumerate(text)
                    if (ord(ch) < 32 and ch not in "\t\n\r\f")
                    or 0x7f <= ord(ch) <= 0x9f), None)
        if bad is not None:
            return _failure("BINARY_CONTROL", "Unexpected control character",
                            {"offset": bad[0], "codepoint": bad[1]})
        diagnostics: list[Diagnostic] = []
        partial = False
        if "\ufffd" in text:
            partial = True
            diagnostics.append(Diagnostic(
                "REPLACEMENT_CHARACTER", "Source contains replacement character",
                Severity.WARNING, "decode",
                details={"offset": text.index("\ufffd")}))
        blocks: list[Block] = []
        output_chars = 0
        record_count = 0

        def add_block(record_index: int, field_index: int, field: str,
                      value: str) -> ExtractionResult | None:
            nonlocal output_chars
            if len(value) > self.max_field_chars:
                return _failure("RESOURCE_LIMIT", "Selected field exceeds character limit",
                                {"limit": "max_field_chars"})
            if not value.strip():
                return None
            output_chars += len(value)
            if output_chars > self.max_output_chars:
                return _failure("RESOURCE_LIMIT", "Structured output exceeds character limit",
                                {"limit": "max_output_chars"})
            locator = f"records:{self.format}/record[{record_index}]/field[{field_index}]"
            provenance = (Provenance(record.source_id, record.source_revision,
                                     locator, extractor=self.name,
                                     extractor_version=self.version),)
            blocks.append(Block(
                stable_block_id(record.document_id, locator), "record_field",
                value, provenance, (), locator=locator,
                attributes={"record_index": record_index, "field": field}))
            return None

        def validate_records(records: list[tuple[int, object]]) -> ExtractionResult | None:
            nonlocal record_count
            if len(records) > self.max_records:
                return _failure("RESOURCE_LIMIT", "Structured text exceeds record limit",
                                {"limit": "max_records"})
            for record_index, item in records:
                record_count += 1
                if type(item) is not dict:
                    return _failure("RECORD_SCHEMA_ERROR",
                                    "Each JSON record must be an object",
                                    {"record": record_index})
                for field_index, field in enumerate(self.fields, 1):
                    if field not in item:
                        return _failure("RECORD_SCHEMA_ERROR",
                                        "Selected field is missing from JSON record",
                                        {"record": record_index, "field": field})
                    value = item[field]
                    if value is None:
                        continue
                    if type(value) is not str:
                        return _failure("RECORD_SCHEMA_ERROR",
                                        "Selected JSON field must be text or null",
                                        {"record": record_index, "field": field})
                    failure = add_block(record_index, field_index, field, value)
                    if failure is not None:
                        return failure
            return None

        if self.format in {"json", "jsonl"}:
            if self.format == "json":
                try:
                    payload = _loads_strict(text)
                except ValueError:
                    return _failure("RECORD_PARSE_ERROR", "JSON text is malformed")
                if type(payload) is dict:
                    items = [(1, payload)]
                elif type(payload) is list:
                    items = [(index, item) for index, item in enumerate(payload, 1)]
                else:
                    return _failure("RECORD_SCHEMA_ERROR",
                                    "JSON top level must be an object or array")
                failure = validate_records(items)
                if failure is not None:
                    return failure
            else:
                items = []
                for line in text.splitlines():
                    if not line.strip():
                        continue
                    if len(items) >= self.max_records:
                        return _failure("RESOURCE_LIMIT",
                                        "Structured text exceeds record limit",
                                        {"limit": "max_records"})
                    try:
                        value = _loads_strict(line)
                    except ValueError:
                        return _failure("RECORD_PARSE_ERROR",
                                        "JSONL line is malformed",
                                        {"record": len(items) + 1})
                    items.append((len(items) + 1, value))
                failure = validate_records(items)
                if failure is not None:
                    return failure
        else:
            delimiter = self._resolved_delimiter()
            stream = io.StringIO(text, newline="")
            reader = csv.reader(stream, delimiter=delimiter, quotechar='"',
                                doublequote=True, strict=True)
            try:
                header = next(reader, None)
                if header is None:
                    return _failure("EMPTY_TEXT",
                                    "Empty structured text cannot form a document")
                if not header:
                    return _failure("RECORD_SCHEMA_ERROR",
                                    "CSV/TSV header row is empty")
                if len(header) != len(set(header)) or any(not item for item in header):
                    return _failure("RECORD_SCHEMA_ERROR",
                                    "CSV/TSV headers must be nonempty and unique")
                positions = {name: index for index, name in enumerate(header)}
                missing = [field for field in self.fields if field not in positions]
                if missing:
                    return _failure("RECORD_SCHEMA_ERROR",
                                    "Selected CSV/TSV field is missing from headers",
                                    {"fields": missing})
                record_index = 0
                for row in reader:
                    if not row:
                        continue
                    record_index += 1
                    if record_index > self.max_records:
                        return _failure("RESOURCE_LIMIT",
                                        "Structured text exceeds record limit",
                                        {"limit": "max_records"})
                    if len(row) != len(header):
                        return _failure("RECORD_SCHEMA_ERROR",
                                        "CSV/TSV row width differs from header",
                                        {"record": record_index,
                                         "expected": len(header),
                                         "actual": len(row)})
                    for field_index, field in enumerate(self.fields, 1):
                        value = row[positions[field]]
                        if value in self.null_values:
                            continue
                        failure = add_block(record_index, field_index, field, value)
                        if failure is not None:
                            return failure
            except csv.Error:
                return _failure("RECORD_PARSE_ERROR", "CSV/TSV text is malformed")
        if record_count == 0 and not blocks:
            return _failure("EMPTY_TEXT", "Structured text has no records")
        return make_document(record, self.name, blocks, diagnostics,
                             self.configuration(), partial=partial)
