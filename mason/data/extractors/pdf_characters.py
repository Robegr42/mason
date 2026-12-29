"""Bounded PDF font/CMap diagnostics without rewriting text.

The module inspects the original PDF objects already parsed by ``pypdf`` and
correlates them with the text candidate selected by the extractor.  It never
repairs characters, renders pages, invokes OCR, uses the network or guesses a
Unicode value.  ``pypdf`` is imported lazily so importing this module (and
``mason.data``) remains light.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import json
from types import MappingProxyType
from typing import Any

SCHEMA_VERSION = "1.0"
POLICY_VERSION = "pdf-character-diagnostics-1"
INSPECTION_VERSION = "1.0"

MAX_CODE_BYTES = 4
MAX_FONTS_PER_PAGE = 16
MAX_DOCUMENT_FONTS = 512
MAX_CONTENT_OPERATIONS = 200_000
MAX_CODE_OCCURRENCES_PER_PAGE = 200_000
MAX_CMAP_BYTES = 256 * 1024
MAX_CMAP_TOKENS = 50_000
MAX_CMAP_TOKEN_BYTES = 1024
MAX_CMAP_ENTRIES = 8_192
MAX_CMAP_RANGES = 1_024
MAX_CMAP_CODESPACE_RANGES = 64
MAX_CMAP_RANGE_ARRAY = 4_096
MAX_DIFFERENCES = 1_024
MAX_OBSERVED_CODES_PER_FONT = 64
MAX_MARKED_DEPTH = 64
MAX_GRAPHICS_STACK = 64
MAX_OBJECT_DEPTH = 16
MAX_FONT_FINGERPRINT_STREAM_BYTES = 256 * 1024
MAX_FINGERPRINT_STREAMS = 8
MAX_PAGE_DECODE_CHARS = 1_000_000
MAX_ACTUAL_TEXT_CHARS = 1_000_000

_STANDARD_FONT_NAMES = frozenset({
    "Helvetica", "Helvetica-Bold", "Helvetica-Oblique",
    "Helvetica-BoldOblique", "Times-Roman", "Times-Bold", "Times-Italic",
    "Times-BoldItalic", "Courier", "Courier-Bold", "Courier-Oblique",
    "Courier-BoldOblique", "Symbol", "ZapfDingbats",
})
_FIXED_UTF16_CMAPS = frozenset({
    "/Identity-H", "/Identity-V", "/UniCNS-UTF16-H", "/UniCNS-UTF16-V",
    "/UniGB-UTF16-H", "/UniGB-UTF16-V", "/UniJIS-UTF16-H",
    "/UniJIS-UTF16-V", "/UniKS-UTF16-H", "/UniKS-UTF16-V",
})
_IDENTITY_CMAPS = frozenset({"/Identity-H", "/Identity-V"})
_DELIMITERS = frozenset(b"()<>[]{}/%")
_WHITESPACE = frozenset(b"\x00\t\n\x0c\r ")
_TEXT_OPS = frozenset({b"Tj", b"TJ", b"'", b'"'})


class InspectionLimit(Exception):
    """Internal deterministic budget reached."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class RecoveryCode:
    """One original source code observed in page content, kept in memory."""

    length: int
    code: int


@dataclass(frozen=True, slots=True)
class RecoveryChunk:
    """Ordered text-showing operand or ActualText event for the resolver."""

    sequence: int
    kind: str
    text: str | None
    span_id: int | None
    resource: str | None
    font_fingerprint: str | None
    codes: tuple[RecoveryCode, ...]
    unresolved_bytes: int


@dataclass(frozen=True, slots=True)
class FontRecoveryEvidence:
    """Immutable per-page snapshot of the evidence for one font resource."""

    resource: str
    fingerprint: str
    subtype: str
    is_type0: bool
    descendant_subtype: str | None
    to_unicode_present: bool
    to_unicode_state: str
    to_unicode_reason: str | None
    to_unicode_has_usecmap: bool
    simple_encoding_state: str | None
    simple_encoding_reason: str | None
    type0_encoding_state: str | None
    type0_encoding_reason: str | None
    type0_encoding_name: str | None
    type0_identity: bool
    type0_has_usecmap: bool
    cid_to_gid_map: str | None
    embedded_font_keys: tuple[str, ...]
    to_unicode_lookup: Mapping[tuple[int, int], tuple[str | None, str | None]]
    simple_lookup: Mapping[int, tuple[str | None, str | None]]
    cid_lookup: Mapping[tuple[int, int], tuple[int | None, str | None]]
    font_file_key: str | None = field(compare=False, repr=False)
    font_file_stream: object | None = field(compare=False, repr=False)
    cid_to_gid_stream: object | None = field(compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class PageRecoveryEvidence:
    """Internal ordered page evidence; never part of the public report."""

    page: int
    chunks: tuple[RecoveryChunk, ...]
    fonts: Mapping[str, FontRecoveryEvidence]
    source_text: str
    source_complete: bool
    limit_reached: bool
    inspection_complete: bool
    page_issues: tuple[str, ...]
    text_operators: int
    decoded_chars: int


class _AmbiguousCodes(Exception):
    """Codespace ranges overlap with different byte lengths."""


def limits() -> dict[str, int]:
    """Return the versioned inspection budgets included in revision digests."""
    return {
        "max_code_bytes": MAX_CODE_BYTES,
        "max_fonts_per_page": MAX_FONTS_PER_PAGE,
        "max_document_fonts": MAX_DOCUMENT_FONTS,
        "max_content_operations": MAX_CONTENT_OPERATIONS,
        "max_code_occurrences_per_page": MAX_CODE_OCCURRENCES_PER_PAGE,
        "max_cmap_bytes": MAX_CMAP_BYTES,
        "max_cmap_tokens": MAX_CMAP_TOKENS,
        "max_cmap_token_bytes": MAX_CMAP_TOKEN_BYTES,
        "max_cmap_entries": MAX_CMAP_ENTRIES,
        "max_cmap_ranges": MAX_CMAP_RANGES,
        "max_cmap_codespace_ranges": MAX_CMAP_CODESPACE_RANGES,
        "max_cmap_range_array": MAX_CMAP_RANGE_ARRAY,
        "max_differences": MAX_DIFFERENCES,
        "max_observed_codes_per_font": MAX_OBSERVED_CODES_PER_FONT,
        "max_marked_depth": MAX_MARKED_DEPTH,
        "max_graphics_stack": MAX_GRAPHICS_STACK,
        "max_object_depth": MAX_OBJECT_DEPTH,
        "max_font_fingerprint_stream_bytes": MAX_FONT_FINGERPRINT_STREAM_BYTES,
        "max_fingerprint_streams": MAX_FINGERPRINT_STREAMS,
        "max_page_decode_chars": MAX_PAGE_DECODE_CHARS,
        "max_actual_text_chars": MAX_ACTUAL_TEXT_CHARS,
    }


def read_recovery_stream(value: Any, max_bytes: int) -> tuple[bytes | None, str | None]:
    """Bounded stream read for the recovery resolver (never exposes bytes)."""
    return _stream_bytes(value, max_bytes)


@lru_cache(maxsize=1)
def _classes() -> dict[str, type]:
    from pypdf.generic import (ArrayObject, DictionaryObject, IndirectObject,
                               NameObject, NullObject, StreamObject,
                               TextStringObject)
    return {
        "ArrayObject": ArrayObject,
        "DictionaryObject": DictionaryObject,
        "IndirectObject": IndirectObject,
        "NameObject": NameObject,
        "NullObject": NullObject,
        "StreamObject": StreamObject,
        "TextStringObject": TextStringObject,
    }


def _resolve(obj: Any, depth: int = 0) -> Any:
    classes = _classes()
    if obj is None or isinstance(obj, classes["NullObject"]):
        return None
    if isinstance(obj, classes["IndirectObject"]):
        if depth >= MAX_OBJECT_DEPTH:
            raise InspectionLimit("object_depth")
        return _resolve(obj.get_object(), depth + 1)
    return obj


def _name(value: Any) -> str | None:
    return str(value) if isinstance(value, str) else None


def _bounded_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    return None


def _stream_bytes(obj: Any, max_bytes: int) -> tuple[bytes | None, str | None]:
    """Read a decoded stream under a byte budget, without exposing bytes."""
    classes = _classes()
    try:
        obj = _resolve(obj)
    except InspectionLimit:
        return None, "limit"
    except Exception:
        return None, "invalid"
    if obj is None:
        return None, "missing"
    if not isinstance(obj, classes["StreamObject"]):
        return None, "not_stream"
    try:
        declared = _resolve(obj.get("/Length"))
    except Exception:
        declared = None
    if isinstance(declared, int) and not isinstance(declared, bool):
        if declared < 0:
            return None, "invalid"
        if declared > max_bytes:
            return None, "limit"
    try:
        data = obj.get_data()
    except Exception as exc:  # bounded parser boundary
        if type(exc).__name__ in {"LimitReachedError", "InspectionLimit"}:
            return None, "limit"
        return None, "invalid"
    if isinstance(data, str):
        try:
            data = data.encode("latin-1")
        except UnicodeEncodeError:
            return None, "invalid"
    if not isinstance(data, (bytes, bytearray)):
        return None, "invalid"
    data = bytes(data)
    if len(data) > max_bytes:
        return None, "limit"
    return data, None


# ---------------------------------------------------------------------------
# Bounded CMap lexer and parser


class _CMapLexer:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.count = 0
        self._pushback: list[tuple[str, Any]] | None = None

    def push(self, token: tuple[str, Any] | None) -> None:
        if token is not None:
            self._pushback = [token]

    def next(self) -> tuple[str, Any] | None:
        if self._pushback:
            token = self._pushback.pop()
            return token
        data = self.data
        length = len(data)
        while self.pos < length:
            byte = data[self.pos]
            if byte in _WHITESPACE:
                self.pos += 1
                continue
            if byte == 37:  # %
                end = self.pos
                while end < length and data[end] not in (10, 13):
                    end += 1
                self.pos = end
                continue
            break
        if self.pos >= length:
            return None
        self.count += 1
        if self.count > MAX_CMAP_TOKENS:
            raise InspectionLimit("cmap_tokens")
        byte = data[self.pos]
        if byte == 60:  # <
            if self.pos + 1 < length and data[self.pos + 1] == 60:
                self.pos += 2
                return ("dict_open", None)
            end = data.find(b">", self.pos + 1)
            if end < 0:
                raise _CMapSyntax("unterminated_hex")
            raw = data[self.pos + 1:end]
            self.pos = end + 1
            compact = bytearray()
            for item in raw:
                if item in _WHITESPACE:
                    continue
                if item not in b"0123456789abcdefABCDEF":
                    raise _CMapSyntax("invalid_hex")
                compact.append(item)
            if len(compact) > MAX_CMAP_TOKEN_BYTES * 2:
                raise InspectionLimit("cmap_token_bytes")
            if len(compact) % 2:
                compact.append(48)  # PDF pads odd hex strings with trailing 0
            try:
                value = bytes.fromhex(compact.decode("ascii"))
            except ValueError as exc:
                raise _CMapSyntax("invalid_hex") from exc
            return ("hex", value)
        if byte == 62:  # >
            if self.pos + 1 < length and data[self.pos + 1] == 62:
                self.pos += 2
                return ("dict_close", None)
            raise _CMapSyntax("unexpected_angle")
        if byte == 91:
            self.pos += 1
            return ("array_open", None)
        if byte == 93:
            self.pos += 1
            return ("array_close", None)
        if byte == 40:  # (
            start = self.pos
            self.pos += 1
            depth = 1
            output = bytearray()
            while self.pos < length and depth:
                item = data[self.pos]
                self.pos += 1
                if item == 92:  # backslash
                    if self.pos >= length:
                        raise _CMapSyntax("unterminated_literal")
                    escaped = data[self.pos]
                    self.pos += 1
                    mapping = {110: 10, 114: 13, 116: 9, 98: 8, 102: 12}
                    if escaped in mapping:
                        output.append(mapping[escaped])
                    elif escaped in (40, 41, 92):
                        output.append(escaped)
                    elif 48 <= escaped <= 55:
                        digits = bytearray([escaped])
                        while (len(digits) < 3 and self.pos < length
                               and 48 <= data[self.pos] <= 55):
                            digits.append(data[self.pos])
                            self.pos += 1
                        output.append(int(digits, 8) & 0xFF)
                    elif escaped in (10, 13):
                        if (escaped == 13 and self.pos < length
                                and data[self.pos] == 10):
                            self.pos += 1
                    else:
                        output.append(escaped)
                elif item == 40:
                    depth += 1
                    output.append(item)
                elif item == 41:
                    depth -= 1
                    if depth:
                        output.append(item)
                else:
                    output.append(item)
                if len(output) > MAX_CMAP_TOKEN_BYTES:
                    raise InspectionLimit("cmap_token_bytes")
            if depth:
                raise _CMapSyntax("unterminated_literal")
            return ("literal", bytes(output))
        if byte == 47:  # /
            self.pos += 1
            start = self.pos
            while self.pos < length:
                item = data[self.pos]
                if item in _WHITESPACE or item in _DELIMITERS:
                    break
                self.pos += 1
            if self.pos == start:
                raise _CMapSyntax("empty_name")
            if self.pos - start > MAX_CMAP_TOKEN_BYTES:
                raise InspectionLimit("cmap_token_bytes")
            return ("name", "/" + data[start:self.pos].decode("latin-1"))
        if 48 <= byte <= 57 or byte in (43, 45, 46):
            start = self.pos
            self.pos += 1
            while self.pos < length and 48 <= data[self.pos] <= 57:
                self.pos += 1
            raw = data[start:self.pos]
            if len(raw) > 64:
                raise InspectionLimit("cmap_token_bytes")
            if b"." in raw or raw in (b"+", b"-"):
                return ("other", raw.decode("ascii", "replace"))
            return ("int", int(raw))
        if byte in b"{}":
            self.pos += 1
            return ("keyword", chr(byte))
        start = self.pos
        while self.pos < length:
            item = data[self.pos]
            if item in _WHITESPACE or item in _DELIMITERS:
                break
            self.pos += 1
        if self.pos == start:
            raise _CMapSyntax("unexpected_character")
        if self.pos - start > MAX_CMAP_TOKEN_BYTES:
            raise InspectionLimit("cmap_token_bytes")
        try:
            keyword = data[start:self.pos].decode("ascii")
        except UnicodeDecodeError as exc:
            raise _CMapSyntax("invalid_keyword") from exc
        return ("keyword", keyword)


class _CMapSyntax(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _decode_utf16be(data: bytes) -> str:
    if not data or len(data) % 2:
        raise _CMapSyntax("invalid_unicode_string")
    try:
        return data.decode("utf-16-be")
    except UnicodeDecodeError as exc:
        raise _CMapSyntax("invalid_unicode_string") from exc


@dataclass
class _CMapRange:
    length: int
    low: int
    high: int
    destination: bytes | None = None
    array: dict[int, bytes] | None = None

    def lookup(self, code: int) -> tuple[str | None, str | None]:
        if not (self.low <= code <= self.high):
            return None, None
        if self.array is not None:
            raw = self.array.get(code)
            if raw is None:
                return None, "missing"
        else:
            assert self.destination is not None
            delta = code - self.low
            base = bytearray(self.destination)
            if len(base) < 2:
                return None, "invalid"
            last = int.from_bytes(base[-2:], "big") + delta
            if last > 0xFFFF:
                return None, "invalid"
            base[-2:] = last.to_bytes(2, "big")
            raw = bytes(base)
        try:
            return _decode_utf16be(raw), None
        except _CMapSyntax:
            return None, "invalid"


@dataclass
class _CMap:
    purpose: str
    state: str = "valid"
    reason: str | None = None
    codespaces: list[tuple[int, int, int]] = field(default_factory=list)
    chars: dict[tuple[int, int], str] = field(default_factory=dict)
    ranges: list[tuple[int, _CMapRange]] = field(default_factory=list)
    has_usecmap: bool = False
    conflicts: bool = False
    entry_count: int = 0
    codespace_count: int = 0
    cid_entries: int = 0
    cid_chars: dict[tuple[int, int], int] = field(default_factory=dict)
    cid_ranges: list[tuple[int, int, int, int]] = field(default_factory=list)
    cid_conflicts: bool = False
    cid_invalid: bool = False
    multi_character: int = 0
    limit_reached: bool = False
    syntax_errors: list[str] = field(default_factory=list)

    def fail(self, reason: str) -> None:
        if self.state == "valid":
            self.state = "invalid"
            self.reason = reason
        if len(self.syntax_errors) < 8:
            self.syntax_errors.append(reason)

    def limit(self, reason: str) -> None:
        self.limit_reached = True
        self.state = "unknown"
        self.reason = reason

    def lookup(self, length: int, code: int) -> tuple[str | None, str | None]:
        matches: list[str] = []
        key = (length, code)
        if key in self.chars:
            matches.append(self.chars[key])
        for range_length, item in self.ranges:
            if range_length != length or not (item.low <= code <= item.high):
                continue
            value, issue = item.lookup(code)
            if issue == "invalid":
                return None, "invalid"
            if issue == "missing":
                return None, "missing"
            if value is not None:
                matches.append(value)
        if not matches:
            return None, "missing"
        unique = set(matches)
        if len(unique) > 1:
            return None, "conflict"
        return matches[0], None

    def lookup_cid(self, length: int, code: int) -> tuple[int | None, str | None]:
        if self.cid_invalid:
            return None, "invalid"
        matches: list[int] = []
        key = (length, code)
        if key in self.cid_chars:
            matches.append(self.cid_chars[key])
        for range_length, low, high, cid in self.cid_ranges:
            if range_length == length and low <= code <= high:
                value = cid + (code - low)
                if value < 0 or value > 0xFFFFFFFF:
                    return None, "invalid"
                matches.append(value)
        if not matches:
            return None, "missing"
        if len(set(matches)) > 1 or self.cid_conflicts:
            return None, "conflict"
        return matches[0], None


def _skip_balanced(lexer: _CMapLexer, opening: str) -> bool:
    closing = "dict_close" if opening == "dict_open" else "array_close"
    depth = 1
    while depth:
        token = lexer.next()
        if token is None:
            return False
        kind = token[0]
        if kind == opening:
            depth += 1
            if depth > 32:
                raise InspectionLimit("cmap_depth")
        elif kind == closing:
            depth -= 1
    return True


def _parse_codespace_block(cmap: _CMap, count: int,
                            lexer: _CMapLexer) -> None:
    pairs = []
    while True:
        token = lexer.next()
        if token is None:
            cmap.fail("unterminated_codespace")
            return
        kind, value = token
        if kind == "keyword" and value == "endcodespacerange":
            break
        if kind != "hex":
            cmap.fail("invalid_codespace")
            return
        lo_token = lexer.next()
        if lo_token is None or lo_token[0] != "hex":
            cmap.fail("invalid_codespace")
            return
        pairs.append((value, lo_token[1]))
        if len(pairs) > MAX_CMAP_CODESPACE_RANGES:
            cmap.limit("codespace_range_limit")
            return
    if len(pairs) != count:
        cmap.fail("codespace_count_mismatch")
    for raw_lo, raw_hi in pairs:
        if not 1 <= len(raw_lo) <= MAX_CODE_BYTES or len(raw_lo) != len(raw_hi):
            cmap.fail("invalid_codespace_length")
            continue
        lo = int.from_bytes(raw_lo, "big")
        hi = int.from_bytes(raw_hi, "big")
        if lo > hi:
            cmap.fail("invalid_codespace_order")
            continue
        cmap.codespaces.append((len(raw_lo), lo, hi))
        cmap.codespace_count += 1


def _parse_bfchar_block(cmap: _CMap, count: int, lexer: _CMapLexer) -> None:
    entries = 0
    while True:
        token = lexer.next()
        if token is None:
            cmap.fail("unterminated_bfchar")
            return
        kind, value = token
        if kind == "keyword" and value == "endbfchar":
            break
        if kind != "hex":
            cmap.fail("invalid_bfchar")
            return
        dst_token = lexer.next()
        if dst_token is None or dst_token[0] != "hex":
            cmap.fail("invalid_bfchar")
            return
        entries += 1
        cmap.entry_count += 1
        if cmap.entry_count > MAX_CMAP_ENTRIES:
            cmap.limit("cmap_entry_limit")
            return
        if not 1 <= len(value) <= MAX_CODE_BYTES:
            cmap.fail("invalid_bfchar_source_length")
            continue
        try:
            mapped = _decode_utf16be(dst_token[1])
        except _CMapSyntax as exc:
            cmap.fail(exc.reason)
            continue
        key = (len(value), int.from_bytes(value, "big"))
        if key in cmap.chars and cmap.chars[key] != mapped:
            cmap.conflicts = True
        cmap.chars[key] = mapped
        if len(mapped) > 1:
            cmap.multi_character += 1
    if entries != count:
        cmap.fail("bfchar_count_mismatch")


def _parse_bfrange_block(cmap: _CMap, count: int, lexer: _CMapLexer) -> None:
    entries = 0
    while True:
        token = lexer.next()
        if token is None:
            cmap.fail("unterminated_bfrange")
            return
        kind, value = token
        if kind == "keyword" and value == "endbfrange":
            break
        if kind != "hex":
            cmap.fail("invalid_bfrange")
            return
        hi_token = lexer.next()
        if hi_token is None or hi_token[0] != "hex":
            cmap.fail("invalid_bfrange")
            return
        dst_token = lexer.next()
        if dst_token is None:
            cmap.fail("unterminated_bfrange")
            return
        entries += 1
        cmap.entry_count += 1
        if cmap.entry_count > MAX_CMAP_ENTRIES:
            cmap.limit("cmap_entry_limit")
            return
        if len(cmap.ranges) >= MAX_CMAP_RANGES:
            cmap.limit("cmap_range_limit")
            return
        if not 1 <= len(value) <= MAX_CODE_BYTES:
            cmap.fail("invalid_bfrange_source_length")
            if dst_token[0] == "array_open":
                _skip_balanced(lexer, "array_open")
            continue
        if len(hi_token[1]) != len(value):
            cmap.fail("invalid_bfrange_length")
            if dst_token[0] == "array_open":
                _skip_balanced(lexer, "array_open")
            continue
        lo = int.from_bytes(value, "big")
        hi = int.from_bytes(hi_token[1], "big")
        if lo > hi:
            cmap.fail("invalid_bfrange_order")
            if dst_token[0] == "array_open":
                _skip_balanced(lexer, "array_open")
            continue
        length = len(value)
        if dst_token[0] == "hex":
            try:
                _decode_utf16be(dst_token[1])
            except _CMapSyntax as exc:
                cmap.fail(exc.reason)
                continue
            if len(dst_token[1]) > MAX_CMAP_TOKEN_BYTES:
                cmap.limit("cmap_token_bytes")
                return
            cmap.ranges.append((length, _CMapRange(
                length, lo, hi, destination=dst_token[1],
            )))
            continue
        if dst_token[0] != "array_open":
            cmap.fail("invalid_bfrange_destination")
            continue
        destinations: list[bytes] = []
        while True:
            item = lexer.next()
            if item is None:
                cmap.fail("unterminated_bfrange_array")
                return
            if item[0] == "array_close":
                break
            if item[0] != "hex":
                cmap.fail("invalid_bfrange_array")
                _skip_balanced(lexer, "array_open")
                destinations = []
                break
            destinations.append(item[1])
            if len(destinations) > MAX_CMAP_RANGE_ARRAY:
                cmap.limit("cmap_range_array_limit")
                return
        if not destinations:
            if lo != hi:
                cmap.fail("invalid_bfrange_array")
            continue
        if len(destinations) != hi - lo + 1:
            cmap.fail("bfrange_array_count_mismatch")
            continue
        cmap.entry_count += len(destinations) - 1
        if cmap.entry_count > MAX_CMAP_ENTRIES:
            cmap.limit("cmap_entry_limit")
            return
        try:
            for raw in destinations:
                _decode_utf16be(raw)
        except _CMapSyntax as exc:
            cmap.fail(exc.reason)
            continue
        array = {lo + offset: raw for offset, raw in enumerate(destinations)}
        cmap.ranges.append((length, _CMapRange(length, lo, hi, array=array)))
    if entries != count:
        cmap.fail("bfrange_count_mismatch")


def _parse_cid_block(cmap: _CMap, block: str, count: int,
                     lexer: _CMapLexer) -> None:
    end = "end" + block[5:]
    entries = 0
    while True:
        token = lexer.next()
        if token is None:
            cmap.fail("unterminated_" + block)
            return
        kind, value = token
        if kind == "keyword" and value == end:
            break
        if kind == "hex":
            source = value
            if block == "begincidchar":
                second = lexer.next()
                if second is None or second[0] not in ("int", "hex"):
                    cmap.fail("invalid_cidchar")
                    return
                if not 1 <= len(source) <= MAX_CODE_BYTES:
                    cmap.cid_invalid = True
                    continue
                if second[0] == "hex":
                    cid = int.from_bytes(second[1], "big")
                else:
                    cid = int(second[1])
                if cid < 0:
                    cmap.cid_invalid = True
                    continue
                key = (len(source), int.from_bytes(source, "big"))
                previous = cmap.cid_chars.get(key)
                if previous is not None and previous != cid:
                    cmap.cid_conflicts = True
                cmap.cid_chars[key] = cid
            else:
                second = lexer.next()
                if second is None or second[0] != "hex":
                    cmap.fail("invalid_cidrange")
                    return
                third = lexer.next()
                if third is None or third[0] not in ("int", "hex"):
                    cmap.fail("invalid_cidrange")
                    return
                high = second[1]
                if (not 1 <= len(source) <= MAX_CODE_BYTES
                        or len(high) != len(source)):
                    cmap.cid_invalid = True
                    continue
                low_code = int.from_bytes(source, "big")
                high_code = int.from_bytes(high, "big")
                if low_code > high_code:
                    cmap.cid_invalid = True
                    continue
                if third[0] == "hex":
                    cid = int.from_bytes(third[1], "big")
                else:
                    cid = int(third[1])
                if cid < 0:
                    cmap.cid_invalid = True
                    continue
                if len(cmap.cid_ranges) >= MAX_CMAP_RANGES:
                    cmap.cid_invalid = True
                    continue
                cmap.cid_ranges.append(
                    (len(source), low_code, high_code, cid))
            entries += 1
            cmap.entry_count += 1
            cmap.cid_entries += 1
            if cmap.entry_count > MAX_CMAP_ENTRIES:
                cmap.limit("cmap_entry_limit")
                return
        else:
            cmap.fail("invalid_" + block[5:])
            return
    if entries != count:
        cmap.fail(block + "_count_mismatch")

def _skip_unknown_block(lexer: _CMapLexer, block: str) -> None:
    end = "end" + block[5:]
    while True:
        token = lexer.next()
        if token is None:
            return
        if token[0] == "keyword" and token[1] == end:
            return


def _parse_cmap(data: bytes, purpose: str) -> _CMap:
    cmap = _CMap(purpose)
    lexer = _CMapLexer(data)
    try:
        while True:
            token = lexer.next()
            if token is None:
                break
            kind, value = token
            if kind == "int":
                next_token = lexer.next()
                if next_token is None:
                    cmap.fail("trailing_integer")
                    break
                if next_token[0] != "keyword":
                    lexer.push(next_token)
                    continue
                block = next_token[1]
                if block == "begincodespacerange":
                    _parse_codespace_block(cmap, value, lexer)
                elif block == "beginbfchar":
                    if purpose != "to_unicode":
                        cmap.fail("unexpected_bfchar")
                        _skip_unknown_block(lexer, block)
                    else:
                        _parse_bfchar_block(cmap, value, lexer)
                elif block == "beginbfrange":
                    if purpose != "to_unicode":
                        cmap.fail("unexpected_bfrange")
                        _skip_unknown_block(lexer, block)
                    else:
                        _parse_bfrange_block(cmap, value, lexer)
                elif block in ("begincidchar", "begincidrange"):
                    _parse_cid_block(cmap, block, value, lexer)
                elif block.startswith("begin"):
                    _skip_unknown_block(lexer, block)
                continue
            if kind == "keyword":
                if value == "usecmap":
                    cmap.has_usecmap = True
                elif value == "endcmap":
                    continue
                elif value in ("endcodespacerange", "endbfchar",
                               "endbfrange", "endcidchar", "endcidrange"):
                    cmap.fail("unexpected_" + value)
                continue
            if kind in ("dict_open", "array_open"):
                if not _skip_balanced(lexer, kind):
                    cmap.fail("unterminated_container")
                    break
                continue
            if kind in ("name", "literal", "other", "dict_close", "array_close"):
                continue
    except _CMapSyntax as exc:
        cmap.fail(exc.reason)
    except InspectionLimit as exc:
        cmap.limit(exc.reason)
    if cmap.state == "valid":
        if not cmap.codespaces:
            cmap.fail("codespace_missing")
        elif cmap.conflicts:
            cmap.state = "ambiguous"
            cmap.reason = "mapping_conflict"
        elif cmap.has_usecmap:
            cmap.state = "unknown"
            cmap.reason = "usecmap_unresolved"
    return cmap


# ---------------------------------------------------------------------------
# Encoding and font inspection


@lru_cache(maxsize=8)
def _named_encoding_table(name: str) -> tuple[str, ...] | None:
    try:
        from pypdf._codecs import charset_encoding
    except Exception:
        return None
    table = charset_encoding.get(name)
    if table is None:
        return None
    return tuple(table)


@lru_cache(maxsize=1)
def _glyph_table() -> dict[str, str]:
    try:
        from pypdf._codecs import adobe_glyphs
    except Exception:
        return {}
    return adobe_glyphs


def _glyph_name_unicode(name: str) -> str | None:
    if not name.startswith("/"):
        name = "/" + name
    value = _glyph_table().get(name)
    return value if isinstance(value, str) and value else None


@dataclass
class _SimpleEncoding:
    state: str = "unknown"
    reason: str | None = None
    name: str | None = None
    mapping: dict[int, str | None] = field(default_factory=dict)
    base_known: bool = False
    differences: int = 0
    unresolved_differences: int = 0
    limit_reached: bool = False

    def decode(self, code: int) -> tuple[str | None, str | None]:
        if code in self.mapping:
            value = self.mapping[code]
            return (value, None) if value is not None else (None, "unmapped_difference")
        if self.base_known:
            value = self.mapping.get(code)
            return (value, None) if value is not None else (None, "code_not_in_encoding")
        return None, "encoding_unresolved"


@dataclass
class _Type0Encoding:
    state: str = "unknown"
    reason: str | None = None
    name: str | None = None
    codespaces: list[tuple[int, int, int]] | None = None
    has_usecmap: bool = False
    cid_entries: int = 0
    limit_reached: bool = False
    identity: bool = False
    cmap: _CMap | None = None


@dataclass
class _FontInfo:
    resource: str
    fingerprint: str
    subtype: str
    base_font: str | None
    descendant_subtype: str | None
    is_type0: bool
    encoding_report: dict[str, object]
    to_unicode_report: dict[str, object]
    cid_system_info: dict[str, object] | None
    cid_to_gid_map: str | None
    font_descriptor: dict[str, object]
    available_maps: list[str]
    simple_encoding: _SimpleEncoding | None = None
    type0_encoding: _Type0Encoding | None = None
    cmap: _CMap | None = None
    to_unicode_missing: bool = False
    to_unicode_present: bool = False
    structural_map_state: str = "unknown"
    structural_reason: str | None = None
    limit_reason: str | None = None
    observed: dict[tuple[int, int], dict[str, object]] = field(default_factory=dict)
    observed_total: int = 0
    observed_codes_truncated: bool = False
    unresolved_bytes: int = 0
    limit_reached: bool = False
    codes_ambiguous: bool = False
    reasons: list[str] = field(default_factory=list)
    resolve_cache: dict[tuple[int, int, bool], tuple[str | None, str, str | None]] = field(default_factory=dict)
    font_file_key: str | None = field(default=None, repr=False, compare=False)
    font_file_stream: object | None = field(default=None, repr=False, compare=False)
    cid_to_gid_stream: object | None = field(default=None, repr=False, compare=False)

    def add_reason(self, reason: str) -> None:
        if reason not in self.reasons and len(self.reasons) < 16:
            self.reasons.append(reason)

    def resolve(self, length: int, code: int,
                actual_text_active: bool) -> tuple[str | None, str, str | None]:
        """Resolve one source code. Returns (text, evidence, issue)."""
        key = (length, code, actual_text_active)
        cached = self.resolve_cache.get(key)
        if cached is not None:
            return cached
        result = self._resolve_uncached(length, code, actual_text_active)
        if len(self.resolve_cache) < MAX_OBSERVED_CODES_PER_FONT * 4:
            self.resolve_cache[key] = result
        return result

    def _resolve_uncached(self, length: int, code: int,
                          actual_text_active: bool) -> tuple[str | None, str, str | None]:
        if self.limit_reached:
            return None, "none", "inspection_limit"
        tu_mapped = False
        tu_issue = None
        if self.cmap is not None:
            if self.cmap.state == "invalid":
                return None, "none", "to_unicode_invalid"
            if self.cmap.state == "ambiguous":
                return None, "none", "to_unicode_ambiguous"
            value, issue = self.cmap.lookup(length, code)
            if value is not None:
                tu_mapped = True
                if actual_text_active:
                    return value, "actual_text+to_unicode", None
                return value, "to_unicode", None
            tu_issue = issue
            if issue == "conflict":
                return None, "none", "to_unicode_ambiguous"
            if issue == "invalid":
                return None, "none", "to_unicode_invalid"
        if self.is_type0:
            if actual_text_active:
                return None, "actual_text", None
            if self.cmap is None:
                return None, "none", "cid_without_unicode_map"
            if self.cmap.state == "unknown":
                return None, "none", self.cmap.reason or "to_unicode_unresolved"
            if tu_mapped:
                return None, "none", "to_unicode_missing"
            return None, "none", "code_not_in_to_unicode"
        if actual_text_active:
            return None, "actual_text", None
        if self.cmap is not None and tu_issue == "missing":
            # Simple fonts may still have a named encoding for codes absent
            # from a partial ToUnicode map.
            if self.simple_encoding is not None:
                value, issue = self.simple_encoding.decode(code)
                if value is not None:
                    return value, "encoding", None
                if issue in ("unmapped_difference", "code_not_in_encoding",
                             "encoding_unresolved"):
                    return None, "none", issue
        if self.cmap is None:
            if self.simple_encoding is not None:
                value, issue = self.simple_encoding.decode(code)
                if value is not None:
                    return value, "encoding", None
                return None, "none", issue or "encoding_unresolved"
            return None, "none", "encoding_missing"
        if self.cmap.state in ("unknown",) and tu_issue == "missing":
            return None, "none", self.cmap.reason or "to_unicode_unresolved"
        return None, "none", "code_not_in_to_unicode"


def _parse_simple_encoding(encoding_obj: Any, *,
                           recovery: bool = False) -> _SimpleEncoding:
    classes = _classes()
    result = _SimpleEncoding()
    try:
        encoding = _resolve(encoding_obj)
    except InspectionLimit as exc:
        result.limit_reached = True
        result.state = "unknown"
        result.reason = exc.reason
        return result
    except Exception:
        result.state = "invalid"
        result.reason = "encoding_invalid"
        return result
    if encoding is None:
        result.state = "unknown"
        result.reason = "encoding_missing"
        return result
    if isinstance(encoding, str):
        encoding_name = str(encoding)
        table = _named_encoding_table(encoding_name)
        if table is None:
            result.state = "unknown"
            result.reason = "encoding_name_unresolved"
            return result
        result.state = "valid"
        result.name = encoding_name
        result.mapping = {index: item for index, item in enumerate(table)}
        result.base_known = True
        return result
    if not isinstance(encoding, classes["DictionaryObject"]):
        result.state = "invalid"
        result.reason = "encoding_invalid"
        return result
    base_name = "/StandardEncoding"
    try:
        raw_base = _resolve(encoding.get("/BaseEncoding"))
        if raw_base is not None:
            if not isinstance(raw_base, str):
                result.state = "invalid"
                result.reason = "base_encoding_invalid"
                return result
            base_name = str(raw_base)
    except Exception:
        result.state = "invalid"
        result.reason = "base_encoding_invalid"
        return result
    result.name = base_name
    table = _named_encoding_table(base_name)
    if table is None:
        result.state = "unknown"
        result.reason = "encoding_name_unresolved"
    else:
        result.state = "valid"
        result.mapping = {index: item for index, item in enumerate(table)}
        result.base_known = True
    try:
        raw_differences = _resolve(encoding.get("/Differences"))
    except Exception:
        result.state = "invalid"
        result.reason = "differences_invalid"
        return result
    if raw_differences is None:
        return result
    if not isinstance(raw_differences, classes["ArrayObject"]):
        result.state = "invalid"
        result.reason = "differences_invalid"
        return result
    current = None
    count = 0
    for item in raw_differences:
        count += 1
        if count > MAX_DIFFERENCES:
            result.limit_reached = True
            result.state = "unknown"
            result.reason = "differences_limit"
            return result
        value = _resolve(item)
        is_code = (isinstance(value, int) and not isinstance(value, bool)
                   if recovery else type(value) is int)
        if is_code:
            if not 0 <= value <= 255:
                result.state = "invalid"
                result.reason = "differences_code_invalid"
                return result
            current = value
            continue
        if isinstance(value, str):
            if current is None or current > 255:
                result.state = "invalid"
                result.reason = "differences_name_without_code"
                return result
            glyph = _glyph_name_unicode(value)
            result.mapping[current] = glyph
            result.differences += 1
            if glyph is None:
                result.unresolved_differences += 1
            current += 1
            continue
        result.state = "invalid"
        result.reason = "differences_invalid"
        return result
    if result.state == "valid":
        result.mapping = dict(result.mapping)
    return result


def _parse_type0_encoding(encoding_obj: Any,
                          max_stream_bytes: int) -> _Type0Encoding:
    classes = _classes()
    result = _Type0Encoding()
    try:
        encoding = _resolve(encoding_obj)
    except InspectionLimit as exc:
        result.limit_reached = True
        result.state = "unknown"
        result.reason = exc.reason
        return result
    except Exception:
        result.state = "invalid"
        result.reason = "encoding_invalid"
        return result
    if encoding is None:
        result.state = "unknown"
        result.reason = "encoding_missing"
        return result
    if isinstance(encoding, str):
        encoding_name = str(encoding)
        result.name = encoding_name
        if encoding_name in _FIXED_UTF16_CMAPS:
            result.state = "valid"
            result.codespaces = [(2, 0x0000, 0xFFFF)]
            result.identity = encoding_name in _IDENTITY_CMAPS
        else:
            result.state = "unknown"
            result.reason = "predefined_cmap_unresolved"
        return result
    if isinstance(encoding, classes["StreamObject"]):
        data, issue = _stream_bytes(encoding,
                                    min(max_stream_bytes, MAX_CMAP_BYTES))
        if data is None:
            if issue == "limit":
                result.limit_reached = True
                result.state = "unknown"
                result.reason = "encoding_cmap_limit"
            else:
                result.state = "invalid"
                result.reason = "encoding_cmap_unreadable"
            return result
        cmap = _parse_cmap(data, "encoding")
        result.name = None
        result.has_usecmap = cmap.has_usecmap
        result.cid_entries = cmap.cid_entries
        result.limit_reached = cmap.limit_reached
        if not cmap.limit_reached and cmap.state in ("valid", "unknown"):
            result.cmap = cmap
        if cmap.limit_reached:
            result.state = "unknown"
            result.reason = cmap.reason or "encoding_cmap_limit"
            return result
        if cmap.state in ("invalid", "ambiguous"):
            result.state = cmap.state
            result.reason = cmap.reason
            return result
        if cmap.codespaces:
            result.codespaces = list(cmap.codespaces)
        result.state = "valid" if cmap.state == "valid" else "unknown"
        result.reason = cmap.reason
        return result
    result.state = "invalid"
    result.reason = "encoding_invalid"
    return result


def _fingerprint_metadata(font_obj: Any, font_dict: Any,
                          max_stream_bytes: int) -> tuple[str, str, str | None]:
    classes = _classes()
    subtype = _name(_resolve(font_dict.get("/Subtype"))) or "unknown"
    base_font = _name(_resolve(font_dict.get("/BaseFont")))
    metadata: dict[str, object] = {
        "subtype": subtype,
        "base_font": base_font,
    }

    stream_calls = 0

    def stream_digest(value: Any, key_name: str) -> dict[str, object]:
        nonlocal stream_calls
        if stream_calls >= MAX_FINGERPRINT_STREAMS:
            return {"stream": key_name, "status": "limit"}
        stream_calls += 1
        data, issue = _stream_bytes(
            value, min(max_stream_bytes, MAX_FONT_FINGERPRINT_STREAM_BYTES)
        )
        if data is None:
            return {"stream": key_name, "status": issue}
        return {
            "stream": key_name, "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    try:
        encoding = _resolve(font_dict.get("/Encoding"))
        if isinstance(encoding, str):
            metadata["encoding"] = encoding
        elif isinstance(encoding, classes["StreamObject"]):
            metadata["encoding_cmap"] = stream_digest(encoding, "Encoding")
        elif isinstance(encoding, classes["DictionaryObject"]):
            metadata["encoding"] = {
                "base": _name(_resolve(encoding.get("/BaseEncoding"))),
                "differences": [
                    _resolve(item) if isinstance(_resolve(item), int)
                    else _name(_resolve(item))
                    for item in list(_resolve(encoding.get("/Differences")) or [])[:256]
                ],
            }
        elif encoding is not None:
            metadata["encoding"] = "invalid"
    except Exception:
        metadata["encoding"] = "unresolved"
    try:
        to_unicode = _resolve(font_dict.get("/ToUnicode"))
        if to_unicode is not None:
            metadata["to_unicode"] = stream_digest(to_unicode, "ToUnicode")
    except Exception:
        metadata["to_unicode"] = "unresolved"
    try:
        descendants = _resolve(font_dict.get("/DescendantFonts"))
        if isinstance(descendants, classes["ArrayObject"]):
            child_meta = []
            for item in list(descendants)[:8]:
                child = _resolve(item)
                if not isinstance(child, classes["DictionaryObject"]):
                    child_meta.append("invalid")
                    continue
                entry: dict[str, object] = {
                    "subtype": _name(_resolve(child.get("/Subtype"))),
                    "base_font": _name(_resolve(child.get("/BaseFont"))),
                }
                system = _resolve(child.get("/CIDSystemInfo"))
                if isinstance(system, classes["DictionaryObject"]):
                    entry["cid_system_info"] = {
                        "registry": str(_resolve(system.get("/Registry")))[:64],
                        "ordering": str(_resolve(system.get("/Ordering")))[:64],
                        "supplement": _bounded_int(_resolve(system.get("/Supplement"))),
                    }
                cid_to_gid = _resolve(child.get("/CIDToGIDMap"))
                if isinstance(cid_to_gid, classes["StreamObject"]):
                    entry["cid_to_gid"] = stream_digest(cid_to_gid, "CIDToGIDMap")
                elif cid_to_gid is not None:
                    entry["cid_to_gid"] = _name(cid_to_gid) or "invalid"
                descriptor = _resolve(child.get("/FontDescriptor"))
                if isinstance(descriptor, classes["DictionaryObject"]):
                    desc_entry: dict[str, object] = {
                        "font_name": _name(_resolve(descriptor.get("/FontName"))),
                        "flags": _bounded_int(_resolve(descriptor.get("/Flags"))),
                        "embedded": [],
                    }
                    embedded = desc_entry["embedded"]
                    assert isinstance(embedded, list)
                    for key in ("/FontFile", "/FontFile2", "/FontFile3"):
                        value = descriptor.get(key)
                        if value is not None:
                            embedded.append(stream_digest(value, key))
                    entry["descriptor"] = desc_entry
                child_meta.append(entry)
            metadata["descendants"] = child_meta
    except Exception:
        metadata["descendants"] = "unresolved"
    canonical = json.dumps(metadata, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=True)
    fingerprint = hashlib.sha256(canonical.encode("ascii")).hexdigest()
    return fingerprint, subtype, base_font


def _descendant_subtype(font_dict: Any) -> str | None:
    classes = _classes()
    try:
        descendants = _resolve(font_dict.get("/DescendantFonts"))
        if isinstance(descendants, classes["ArrayObject"]) and descendants:
            child = _resolve(descendants[0])
            if isinstance(child, classes["DictionaryObject"]):
                return _name(_resolve(child.get("/Subtype")))
    except Exception:
        return None
    return None


def _descriptor_report(font_dict: Any) -> dict[str, object]:
    classes = _classes()
    descriptor = None
    try:
        raw = font_dict.get("/FontDescriptor")
        resolved = _resolve(raw)
        if isinstance(resolved, classes["DictionaryObject"]):
            descriptor = resolved
        elif _resolve(font_dict.get("/Subtype")) == "/Type0":
            descendants = _resolve(font_dict.get("/DescendantFonts"))
            if isinstance(descendants, classes["ArrayObject"]) and descendants:
                child = _resolve(descendants[0])
                if isinstance(child, classes["DictionaryObject"]):
                    value = _resolve(child.get("/FontDescriptor"))
                    if isinstance(value, classes["DictionaryObject"]):
                        descriptor = value
    except Exception:
        descriptor = None
    if descriptor is None:
        return {"present": False, "embedded": []}
    embedded = []
    for key in ("/FontFile", "/FontFile2", "/FontFile3"):
        try:
            if descriptor.get(key) is not None:
                embedded.append(key.lstrip("/"))
        except Exception:
            continue
    return {
        "present": True,
        "font_name": _name(_resolve(descriptor.get("/FontName"))),
        "embedded": embedded,
    }


def _cid_metadata(font_dict: Any) -> tuple[dict[str, object] | None, str | None]:
    classes = _classes()
    try:
        descendants = _resolve(font_dict.get("/DescendantFonts"))
        if not isinstance(descendants, classes["ArrayObject"]) or not descendants:
            return None, None
        child = _resolve(descendants[0])
        if not isinstance(child, classes["DictionaryObject"]):
            return None, None
        system = _resolve(child.get("/CIDSystemInfo"))
        system_info = None
        if isinstance(system, classes["DictionaryObject"]):
            registry = _resolve(system.get("/Registry"))
            ordering = _resolve(system.get("/Ordering"))
            supplement = _resolve(system.get("/Supplement"))
            system_info = {
                "registry": str(registry)[:64] if registry is not None else None,
                "ordering": str(ordering)[:64] if ordering is not None else None,
                "supplement": _bounded_int(supplement),
            }
        raw_map = _resolve(child.get("/CIDToGIDMap"))
        if raw_map is None:
            cid_map = "absent"
        elif isinstance(raw_map, classes["StreamObject"]):
            cid_map = "stream"
        elif raw_map == "/Identity":
            cid_map = "identity"
        else:
            cid_map = "invalid"
        return system_info, cid_map
    except Exception:
        return None, None


def _capture_recovery_sources(font_dict: Any) -> tuple[
        str | None, object | None, object | None]:
    """Keep bounded pypdf object references for lazy recovery only."""
    classes = _classes()
    descendant = None
    descriptor = None
    try:
        subtype = _name(_resolve(font_dict.get("/Subtype")))
        if subtype == "/Type0":
            descendants = _resolve(font_dict.get("/DescendantFonts"))
            if isinstance(descendants, classes["ArrayObject"]) and descendants:
                child = _resolve(descendants[0])
                if isinstance(child, classes["DictionaryObject"]):
                    descendant = child
        raw_descriptor = _resolve(font_dict.get("/FontDescriptor"))
        if isinstance(raw_descriptor, classes["DictionaryObject"]):
            descriptor = raw_descriptor
        elif descendant is not None:
            raw_descriptor = _resolve(descendant.get("/FontDescriptor"))
            if isinstance(raw_descriptor, classes["DictionaryObject"]):
                descriptor = raw_descriptor
    except Exception:
        return None, None, None
    cid_stream = None
    if descendant is not None:
        try:
            raw_map = _resolve(descendant.get("/CIDToGIDMap"))
            if isinstance(raw_map, classes["StreamObject"]):
                cid_stream = raw_map
        except Exception:
            cid_stream = None
    font_file_key = None
    font_file_stream = None
    if descriptor is not None:
        for key in ("/FontFile2", "/FontFile", "/FontFile3"):
            try:
                value = descriptor.get(key)
                if value is None:
                    continue
                resolved = _resolve(value)
                if isinstance(resolved, classes["StreamObject"]):
                    font_file_key = key
                    font_file_stream = resolved
                    break
            except Exception:
                continue
    return font_file_key, font_file_stream, cid_stream


def _inspect_font(resource: str, font_dict: Any,
                  max_stream_bytes: int, *, recovery: bool = False) -> _FontInfo:
    classes = _classes()
    fingerprint, subtype, base_font = _fingerprint_metadata(
        None, font_dict, max_stream_bytes
    )
    is_type0 = subtype == "/Type0"
    simple_encoding = None
    type0_encoding = None
    cmap = None
    to_unicode_missing = False
    to_unicode_present = False
    to_unicode_report: dict[str, object]

    raw_tu = None
    try:
        raw_tu = font_dict.get("/ToUnicode")
    except Exception:
        raw_tu = None
    tu_resolved = None
    try:
        tu_resolved = _resolve(raw_tu)
    except Exception:
        tu_resolved = "invalid"
    if raw_tu is not None and tu_resolved is not None and tu_resolved != "invalid":
        to_unicode_present = True
        data, issue = _stream_bytes(raw_tu,
                                    min(max_stream_bytes, MAX_CMAP_BYTES))
        if data is None:
            if issue == "limit":
                cmap = _CMap("to_unicode", state="unknown",
                             reason="to_unicode_limit", limit_reached=True)
            else:
                cmap = _CMap("to_unicode", state="invalid",
                             reason="to_unicode_unreadable")
            to_unicode_report = {
                "present": True, "state": cmap.state,
                "reason": cmap.reason, "entries": 0,
                "codespace_ranges": 0, "mapped_observed": 0,
                "unmapped_observed": 0, "multi_character_mappings": 0,
                "limit_reached": cmap.limit_reached,
                "has_usecmap": False,
            }
        else:
            cmap = _parse_cmap(data, "to_unicode")
            to_unicode_report = {
                "present": True, "state": cmap.state,
                "reason": cmap.reason,
                "entries": cmap.entry_count,
                "codespace_ranges": cmap.codespace_count,
                "mapped_observed": 0, "unmapped_observed": 0,
                "multi_character_mappings": cmap.multi_character,
                "limit_reached": cmap.limit_reached,
                "has_usecmap": cmap.has_usecmap,
            }
    elif raw_tu is not None and tu_resolved == "invalid":
        to_unicode_present = True
        cmap = _CMap("to_unicode", state="invalid",
                     reason="to_unicode_unreadable")
        to_unicode_report = {
            "present": True, "state": "invalid",
            "reason": "to_unicode_unreadable", "entries": 0,
            "codespace_ranges": 0, "mapped_observed": 0,
            "unmapped_observed": 0, "multi_character_mappings": 0,
            "limit_reached": False, "has_usecmap": False,
        }
    else:
        to_unicode_missing = True
        to_unicode_report = {
            "present": False, "state": "missing", "reason": None,
            "entries": 0, "codespace_ranges": 0, "mapped_observed": 0,
            "unmapped_observed": 0, "multi_character_mappings": 0,
            "limit_reached": False, "has_usecmap": False,
        }

    encoding_report: dict[str, object]
    if is_type0:
        raw_encoding = font_dict.get("/Encoding") if hasattr(font_dict, "get") else None
        type0_encoding = _parse_type0_encoding(raw_encoding, max_stream_bytes)
        encoding_report = {
            "kind": ("stream" if isinstance(_resolve(raw_encoding),
                                            classes["StreamObject"])
                     else "name" if isinstance(_resolve(raw_encoding), str)
                     else "missing" if _resolve(raw_encoding) is None
                     else "invalid"),
            "name": type0_encoding.name,
            "state": type0_encoding.state,
            "reason": type0_encoding.reason,
            "codespace_ranges": (len(type0_encoding.codespaces)
                                 if type0_encoding.codespaces else 0),
            "cid_entries": type0_encoding.cid_entries,
            "has_usecmap": type0_encoding.has_usecmap,
            "limit_reached": type0_encoding.limit_reached,
        }
    else:
        raw_encoding = font_dict.get("/Encoding") if hasattr(font_dict, "get") else None
        simple_encoding = _parse_simple_encoding(raw_encoding,
                                                  recovery=recovery)
        if (raw_encoding is None and subtype in ("/Type1", "/MMType1",
                                                 "/TrueType")):
            base_name = (base_font or "").lstrip("/")
            if base_name in _STANDARD_FONT_NAMES:
                default_name = ("/Symbol" if base_name == "Symbol" else
                                "/ZapfDingbats" if base_name == "ZapfDingbats"
                                else "/StandardEncoding")
                table = _named_encoding_table(default_name)
                if table is not None:
                    simple_encoding = _SimpleEncoding(
                        state="valid", name=default_name,
                        mapping={index: item for index, item in enumerate(table)},
                        base_known=True,
                    )
        encoding_report = {
            "kind": ("name" if isinstance(_resolve(raw_encoding), str)
                     else "dictionary"
                     if isinstance(_resolve(raw_encoding),
                                   classes["DictionaryObject"])
                     else "missing" if _resolve(raw_encoding) is None
                     else "invalid"),
            "name": simple_encoding.name if simple_encoding else None,
            "state": simple_encoding.state if simple_encoding else "unknown",
            "reason": simple_encoding.reason if simple_encoding else "encoding_missing",
            "differences": (simple_encoding.differences
                            if simple_encoding else 0),
            "unresolved_differences": (
                simple_encoding.unresolved_differences
                if simple_encoding else 0),
            "limit_reached": (simple_encoding.limit_reached
                              if simple_encoding else False),
        }

    cid_system_info, cid_to_gid_map = (_cid_metadata(font_dict)
                                       if is_type0 else (None, None))
    descriptor = _descriptor_report(font_dict)
    available_maps: list[str] = []
    if to_unicode_present and cmap is not None and cmap.state not in (
            "invalid", "unknown"):
        available_maps.append("to_unicode")
    if simple_encoding is not None and simple_encoding.state == "valid":
        available_maps.append("encoding")
    if type0_encoding is not None and type0_encoding.state == "valid":
        available_maps.append("encoding_cmap")
    if cid_to_gid_map in ("identity", "stream"):
        available_maps.append("cid_to_gid")
    if descriptor.get("embedded"):
        available_maps.append("embedded_font")

    info = _FontInfo(
        resource=resource, fingerprint=fingerprint, subtype=subtype,
        base_font=base_font,
        descendant_subtype=(_descendant_subtype(font_dict)
                            if is_type0 else None),
        is_type0=is_type0,
        encoding_report=encoding_report,
        to_unicode_report=to_unicode_report,
        cid_system_info=cid_system_info, cid_to_gid_map=cid_to_gid_map,
        font_descriptor=descriptor, available_maps=available_maps,
        simple_encoding=simple_encoding, type0_encoding=type0_encoding,
        cmap=cmap, to_unicode_missing=to_unicode_missing,
        to_unicode_present=to_unicode_present,
    )
    (info.font_file_key, info.font_file_stream,
     info.cid_to_gid_stream) = _capture_recovery_sources(font_dict)
    # Structural mapping state before observed-code coverage.
    if cmap is not None and cmap.limit_reached:
        info.structural_map_state = "unknown"
        info.structural_reason = cmap.reason or "to_unicode_limit"
        info.limit_reached = True
    elif cmap is not None and cmap.state == "invalid":
        info.structural_map_state = "invalid"
        info.structural_reason = cmap.reason or "to_unicode_invalid"
    elif cmap is not None and cmap.state == "ambiguous":
        info.structural_map_state = "ambiguous"
        info.structural_reason = cmap.reason or "mapping_conflict"
    elif is_type0:
        if type0_encoding is not None and type0_encoding.limit_reached:
            info.structural_map_state = "unknown"
            info.structural_reason = (type0_encoding.reason
                                      or "encoding_cmap_limit")
            info.limit_reached = True
        elif type0_encoding is not None and type0_encoding.state == "invalid":
            info.structural_map_state = "invalid"
            info.structural_reason = (type0_encoding.reason
                                      or "encoding_invalid")
        elif to_unicode_missing:
            info.structural_map_state = "unknown"
            info.structural_reason = "cid_without_unicode_map"
        elif cmap is not None and cmap.state == "unknown":
            info.structural_map_state = "unknown"
            info.structural_reason = cmap.reason or "to_unicode_unresolved"
        elif (type0_encoding is not None
              and type0_encoding.state == "unknown"
              and not (cmap and cmap.codespaces)):
            info.structural_map_state = "unknown"
            info.structural_reason = (type0_encoding.reason
                                      or "encoding_cmap_unresolved")
        else:
            info.structural_map_state = "mapped"
    else:
        if simple_encoding is not None and simple_encoding.limit_reached:
            info.structural_map_state = "unknown"
            info.structural_reason = (simple_encoding.reason
                                      or "encoding_limit")
            info.limit_reached = True
        elif simple_encoding is not None and simple_encoding.state == "invalid":
            info.structural_map_state = "invalid"
            info.structural_reason = (simple_encoding.reason
                                      or "encoding_invalid")
        elif cmap is not None and cmap.state == "unknown":
            info.structural_map_state = "unknown"
            info.structural_reason = cmap.reason or "to_unicode_unresolved"
        elif to_unicode_missing and (simple_encoding is None
                                     or simple_encoding.state != "valid"):
            info.structural_map_state = "unknown"
            info.structural_reason = (simple_encoding.reason
                                      if simple_encoding else "encoding_missing")
        elif simple_encoding is not None and simple_encoding.state == "unknown":
            info.structural_map_state = "unknown"
            info.structural_reason = simple_encoding.reason or "encoding_unresolved"
        elif (simple_encoding is None or simple_encoding.state != "valid") and (
                cmap is None or cmap.state == "invalid"):
            info.structural_map_state = "unknown"
            info.structural_reason = "encoding_missing"
        else:
            info.structural_map_state = "mapped"
    if info.structural_reason:
        info.add_reason(info.structural_reason)
    return info


# ---------------------------------------------------------------------------
# Page inspection


def _sig(text: str) -> dict[str, int]:
    import unicodedata
    import re
    cid = re.compile(r"\(cid:\d+\)", re.IGNORECASE)
    return {
        "replacement": text.count("\ufffd"),
        "pua": sum(unicodedata.category(char) == "Co" for char in text),
        "controls": sum(unicodedata.category(char) == "Cc"
                        and char not in "\n\r\t" for char in text),
        "cid": len(cid.findall(text)),
    }


def _split_codes(data: bytes,
                 codespaces: list[tuple[int, int, int]]) -> tuple[
                     list[tuple[int, int]], int]:
    """Split bytes using declared codespace ranges.

    Returns (segmented codes, unresolved byte count).  Overlapping ranges with
    different lengths are ambiguous and stop segmentation conservatively.
    """
    codes: list[tuple[int, int]] = []
    pos = 0
    length = len(data)
    while pos < length:
        matches: list[tuple[int, int]] = []
        for size, low, high in codespaces:
            if size < 1 or size > MAX_CODE_BYTES or pos + size > length:
                continue
            value = int.from_bytes(data[pos:pos + size], "big")
            if low <= value <= high:
                matches.append((size, value))
        if not matches:
            return codes, length - pos
        sizes = {item[0] for item in matches}
        if len(sizes) > 1:
            raise _AmbiguousCodes()
        size, value = matches[0]
        codes.append((size, value))
        pos += size
    return codes, 0


@dataclass
class _PageWork:
    page_number: int
    page: Any
    text: str
    candidate: dict[str, object] | None
    fonts: dict[str, _FontInfo] = field(default_factory=dict)
    font_order: list[str] = field(default_factory=list)
    current_font: str | None = None
    graphics_stack: list[str | None] = field(default_factory=list)
    marked_stack: list[tuple[str | None, int | None]] = field(default_factory=list)
    actual_text_spans: int = 0
    actual_text_chars: int = 0
    actual_text_span_counter: int = 0
    collect_recovery: bool = False
    recovery_sequence: int = 0
    recovery_chunks: list[RecoveryChunk] = field(default_factory=list)
    text_operators: int = 0
    content_operations: int = 0
    decoded_chars: list[str] = field(default_factory=list)
    decoded_length: int = 0
    decoded_complete: bool = True
    unresolved_bytes: int = 0
    source_bytes: int = 0
    code_occurrences: int = 0
    form_xobjects: int = 0
    xobject_unresolved: int = 0
    limit_reached: bool = False
    limit_reason: str | None = None
    page_issues: list[str] = field(default_factory=list)

    def add_issue(self, issue: str) -> None:
        if issue not in self.page_issues and len(self.page_issues) < 16:
            self.page_issues.append(issue)

    def append_decoded(self, text: str) -> None:
        if not text:
            return
        if self.decoded_length + len(text) > MAX_PAGE_DECODE_CHARS:
            self.decoded_complete = False
            return
        self.decoded_chars.append(text)
        self.decoded_length += len(text)

    def current_actual_text(self) -> str | None:
        for value, _span in reversed(self.marked_stack):
            if value:
                return value
        return None

    def current_actual_span(self) -> int | None:
        for value, span in reversed(self.marked_stack):
            if value:
                return span
        return None

    def next_recovery_sequence(self) -> int:
        sequence = self.recovery_sequence
        self.recovery_sequence += 1
        return sequence

    def add_recovery_chunk(self, *, kind: str, text: str | None = None,
                           span_id: int | None = None,
                           resource: str | None = None,
                           font_fingerprint: str | None = None,
                           codes: tuple[RecoveryCode, ...] = (),
                           unresolved_bytes: int = 0) -> None:
        if not self.collect_recovery:
            return
        self.recovery_chunks.append(RecoveryChunk(
            self.next_recovery_sequence(), kind, text, span_id,
            resource, font_fingerprint, codes, unresolved_bytes,
        ))


def _resolve_font(work: _PageWork, fonts_dict: Any, resource: str,
                  max_stream_bytes: int) -> _FontInfo | None:
    if resource in work.fonts:
        return work.fonts[resource]
    if len(work.fonts) >= MAX_FONTS_PER_PAGE:
        work.limit_reached = True
        work.limit_reason = "font_resource_limit"
        work.add_issue("font_resource_limit")
        return None
    classes = _classes()
    font_dict = None
    try:
        if isinstance(fonts_dict, classes["DictionaryObject"]):
            font_dict = _resolve(fonts_dict.get(resource))
    except Exception:
        font_dict = None
    if not isinstance(font_dict, classes["DictionaryObject"]):
        fingerprint = hashlib.sha256(
            ("missing:" + resource).encode("utf-8")
        ).hexdigest()
        info = _FontInfo(
            resource=resource, fingerprint=fingerprint, subtype="missing",
            base_font=None, descendant_subtype=None, is_type0=False,
            encoding_report={"kind": "missing", "name": None,
                             "state": "unknown", "reason": "font_resource_missing",
                             "differences": 0, "unresolved_differences": 0,
                             "limit_reached": False},
            to_unicode_report={"present": False, "state": "missing",
                               "reason": None, "entries": 0,
                               "codespace_ranges": 0, "mapped_observed": 0,
                               "unmapped_observed": 0,
                               "multi_character_mappings": 0,
                               "limit_reached": False, "has_usecmap": False},
            cid_system_info=None, cid_to_gid_map=None,
            font_descriptor={"present": False, "embedded": []},
            available_maps=[], structural_map_state="unknown",
            structural_reason="font_resource_missing",
        )
        info.add_reason("font_resource_missing")
        work.fonts[resource] = info
        work.font_order.append(resource)
        return info
    info = _inspect_font(resource, font_dict, max_stream_bytes,
                         recovery=work.collect_recovery)
    work.fonts[resource] = info
    work.font_order.append(resource)
    return info


def _record_text_chunk(work: _PageWork, resource: str | None,
                       info: _FontInfo | None,
                       codes: tuple[RecoveryCode, ...],
                       unresolved_bytes: int,
                       span_id: int | None) -> None:
    if not work.collect_recovery:
        return
    work.add_recovery_chunk(
        kind="text",
        span_id=span_id,
        resource=resource,
        font_fingerprint=(info.fingerprint if info is not None else None),
        codes=codes,
        unresolved_bytes=unresolved_bytes,
    )


def _process_string(work: _PageWork, obj: Any,
                    max_output_chars: int) -> None:
    classes = _classes()
    if isinstance(obj, bytes):
        raw = obj
    elif isinstance(obj, bytearray):
        raw = bytes(obj)
    else:
        raw = getattr(obj, "original_bytes", None)
        if raw is None and isinstance(obj, str):
            raw = str(obj).encode("latin-1", "replace")
    active_span = (work.current_actual_span()
                   if work.collect_recovery else None)
    if not isinstance(raw, (bytes, bytearray)):
        work.add_issue("text_operand_unresolved")
        work.unresolved_bytes += 1
        work.decoded_complete = False
        resource = work.current_font
        info = work.fonts.get(resource) if resource is not None else None
        _record_text_chunk(work, resource, info, (), 1, active_span)
        return
    raw = bytes(raw)
    if not raw:
        return
    work.source_bytes += len(raw)
    active_actual = work.current_actual_text()
    resource = work.current_font
    if resource is None:
        key = "<none>"
        if key not in work.fonts:
            if len(work.fonts) >= MAX_FONTS_PER_PAGE:
                work.limit_reached = True
                work.limit_reason = "font_resource_limit"
                work.add_issue("font_resource_limit")
                _record_text_chunk(work, key, None, (), len(raw), active_span)
                return
            info = _FontInfo(
                resource=key,
                fingerprint=hashlib.sha256(b"no_font_selected").hexdigest(),
                subtype="missing", base_font=None,
                descendant_subtype=None, is_type0=False,
                encoding_report={"kind": "missing", "name": None,
                                 "state": "unknown",
                                 "reason": "no_font_selected",
                                 "differences": 0,
                                 "unresolved_differences": 0,
                                 "limit_reached": False},
                to_unicode_report={"present": False, "state": "missing",
                                   "reason": None, "entries": 0,
                                   "codespace_ranges": 0, "mapped_observed": 0,
                                   "unmapped_observed": 0,
                                   "multi_character_mappings": 0,
                                   "limit_reached": False,
                                   "has_usecmap": False},
                cid_system_info=None, cid_to_gid_map=None,
                font_descriptor={"present": False, "embedded": []},
                available_maps=[], structural_map_state="unknown",
                structural_reason="no_font_selected",
            )
            info.add_reason("no_font_selected")
            work.fonts[key] = info
            work.font_order.append(key)
        work.fonts[key].unresolved_bytes += len(raw)
        work.unresolved_bytes += len(raw)
        work.decoded_complete = False
        work.add_issue("no_font_selected")
        _record_text_chunk(work, key, work.fonts[key], (), len(raw),
                           active_span)
        return
    info = work.fonts.get(resource)
    if info is None:
        work.limit_reached = True
        work.limit_reason = "font_resource_limit"
        work.add_issue("font_resource_limit")
        _record_text_chunk(work, resource, None, (), len(raw), active_span)
        return
    if info.limit_reached:
        info.unresolved_bytes += len(raw)
        work.unresolved_bytes += len(raw)
        work.decoded_complete = False
        work.limit_reached = True
        work.limit_reason = info.limit_reason or "inspection_limit"
        _record_text_chunk(work, resource, info, (), len(raw), active_span)
        return
    remaining_occurrences = MAX_CODE_OCCURRENCES_PER_PAGE - work.code_occurrences
    if remaining_occurrences < 1 or len(raw) > remaining_occurrences:
        info.limit_reached = True
        info.limit_reason = "code_occurrence_limit"
        info.add_reason("code_occurrence_limit")
        info.unresolved_bytes += len(raw)
        work.unresolved_bytes += len(raw)
        work.decoded_complete = False
        work.limit_reached = True
        work.limit_reason = "code_occurrence_limit"
        work.add_issue("code_occurrence_limit")
        _record_text_chunk(work, resource, info, (), len(raw), active_span)
        return
    try:
        if info.is_type0:
            codespaces = None
            if info.type0_encoding is not None:
                codespaces = info.type0_encoding.codespaces
            if not codespaces and info.cmap is not None:
                codespaces = info.cmap.codespaces
            if not codespaces:
                info.unresolved_bytes += len(raw)
                work.unresolved_bytes += len(raw)
                work.decoded_complete = False
                info.add_reason("codespace_unresolved")
                work.add_issue("codespace_unresolved")
                _record_text_chunk(work, resource, info, (), len(raw),
                                   active_span)
                return
            codes, unresolved = _split_codes(raw, codespaces)
        else:
            codes = [(1, byte) for byte in raw]
            unresolved = 0
    except _AmbiguousCodes:
        info.codes_ambiguous = True
        info.add_reason("ambiguous_code_length")
        info.unresolved_bytes += len(raw)
        work.unresolved_bytes += len(raw)
        work.decoded_complete = False
        work.add_issue("ambiguous_code_length")
        _record_text_chunk(work, resource, info, (), len(raw), active_span)
        return
    except InspectionLimit as exc:
        info.limit_reached = True
        info.limit_reason = exc.reason
        info.unresolved_bytes += len(raw)
        work.unresolved_bytes += len(raw)
        work.decoded_complete = False
        work.limit_reached = True
        work.limit_reason = exc.reason
        work.add_issue(exc.reason)
        _record_text_chunk(work, resource, info, (), len(raw), active_span)
        return
    recovery_codes = tuple(
        RecoveryCode(length, value) for length, value in codes
    )
    _record_text_chunk(work, resource, info, recovery_codes,
                       unresolved, active_span)
    if unresolved:
        info.unresolved_bytes += unresolved
        work.unresolved_bytes += unresolved
        work.decoded_complete = False
        info.add_reason("code_outside_codespace")
        work.add_issue("code_outside_codespace")
    work.code_occurrences += len(codes)
    for code_length, code_value in codes:
        key = (code_length, code_value)
        entry = info.observed.get(key)
        if entry is None:
            if len(info.observed) >= MAX_OBSERVED_CODES_PER_FONT:
                info.limit_reached = True
                info.limit_reason = "observed_code_limit"
                info.observed_codes_truncated = True
                info.add_reason("observed_code_limit")
                work.limit_reached = True
                work.limit_reason = "observed_code_limit"
                work.add_issue("observed_code_limit")
                info.unresolved_bytes += len(raw)
                work.unresolved_bytes += len(raw)
                work.decoded_complete = False
                return
            entry = {
                "length": code_length, "code": code_value,
                "count": 0, "mapped": 0, "actual_text": 0,
                "unmapped": 0, "evidence": {},
            }
            info.observed[key] = entry
        entry["count"] = int(entry["count"]) + 1
        info.observed_total += 1
        active_actual = work.current_actual_text()
        mapped_text, evidence, issue = info.resolve(
            code_length, code_value, bool(active_actual)
        )
        if issue is not None:
            entry["unmapped"] = int(entry["unmapped"]) + 1
            info.add_reason(issue)
            work.decoded_complete = False
        elif active_actual:
            entry["actual_text"] = int(entry["actual_text"]) + 1
            evidence_map = entry["evidence"]
            assert isinstance(evidence_map, dict)
            for item in evidence.split("+"):
                evidence_map[item] = int(evidence_map.get(item, 0)) + 1
            if mapped_text is not None:
                work.append_decoded(mapped_text)
        else:
            entry["mapped"] = int(entry["mapped"]) + 1
            evidence_map = entry["evidence"]
            assert isinstance(evidence_map, dict)
            for item in evidence.split("+"):
                evidence_map[item] = int(evidence_map.get(item, 0)) + 1
            if mapped_text is not None:
                work.append_decoded(mapped_text)

def _finalize_font(info: _FontInfo) -> tuple[dict[str, object], bool]:
    observed_codes: list[dict[str, object]] = []
    mapped_occ = 0
    actual_occ = 0
    unmapped_occ = 0
    tu_mapped_occ = 0
    for (length, code), entry in list(info.observed.items())[:MAX_OBSERVED_CODES_PER_FONT]:
        count = int(entry["count"])
        mapped = int(entry["mapped"])
        actual = int(entry["actual_text"])
        unmapped = int(entry["unmapped"])
        mapped_occ += mapped
        actual_occ += actual
        unmapped_occ += unmapped
        if mapped or actual:
            state = "unmapped" if unmapped else (
                "actual_text" if actual and not mapped else "mapped"
            )
        else:
            state = "unmapped"
        evidence = entry["evidence"]
        if info.cmap is not None and info.cmap.state not in ("invalid", "unknown"):
            value, issue = info.cmap.lookup(length, code)
            if value is not None:
                tu_mapped_occ += count
        observed_codes.append({
            "length": length,
            "code": code,
            "count": count,
            "state": state,
            "mapped_count": mapped,
            "actual_text_count": actual,
            "unmapped_count": unmapped,
            "evidence": (sorted(evidence) if isinstance(evidence, dict)
                         and evidence else []),
        })
    observed_codes.sort(key=lambda item: (int(item["length"]),
                                          int(item["code"])))
    observed_total = info.observed_total
    state = info.structural_map_state
    reasons: list[str] = list(info.reasons)
    if info.limit_reached:
        state = "unknown"
        reasons.insert(0, info.limit_reason or "inspection_limit")
    elif state == "invalid":
        state = "invalid"
    elif state == "ambiguous" or info.codes_ambiguous:
        state = "ambiguous"
    elif observed_total:
        if unmapped_occ == 0 and info.unresolved_bytes == 0:
            state = "mapped"
        elif mapped_occ + actual_occ > 0:
            state = "partial"
            if "unmapped_code" not in reasons:
                reasons.append("unmapped_code")
        else:
            if info.is_type0:
                state = "unknown"
                if info.to_unicode_missing:
                    reasons.append("cid_without_unicode_map")
            elif info.to_unicode_missing:
                state = "missing"
            else:
                state = "unknown"
    elif info.unresolved_bytes:
        state = "unknown"
        reasons.append("code_outside_codespace")
    else:
        if state not in ("mapped", "partial", "missing", "invalid",
                         "ambiguous", "unknown"):
            state = "unknown"
    material = bool(
        info.unresolved_bytes
        or (observed_total and unmapped_occ > 0)
        or (observed_total and state in ("invalid", "ambiguous",
                                         "unknown", "missing"))
        or (info.limit_reached and (observed_total or info.unresolved_bytes))
    )
    # A font with no observed codes never loses text on this page unless the
    # bounded inspection itself could not attribute bytes it encountered.
    if observed_total == 0 and info.unresolved_bytes == 0 and not info.limit_reached:
        material = False

    to_unicode = dict(info.to_unicode_report)
    if to_unicode.get("present") and info.cmap is not None:
        structural = to_unicode.get("state")
        if structural == "valid":
            if observed_total:
                to_unicode["mapped_observed"] = tu_mapped_occ
                to_unicode["unmapped_observed"] = observed_total - tu_mapped_occ
                if tu_mapped_occ < observed_total:
                    to_unicode["state"] = "partial"
                    to_unicode["reason"] = "observed_codes_not_covered"
            else:
                to_unicode["mapped_observed"] = 0
                to_unicode["unmapped_observed"] = 0
        elif structural == "unknown":
            to_unicode["mapped_observed"] = tu_mapped_occ
            to_unicode["unmapped_observed"] = (
                observed_total - tu_mapped_occ if observed_total else 0
            )
    report: dict[str, object] = {
        "resource": info.resource,
        "fingerprint": info.fingerprint,
        "subtype": info.subtype,
        "base_font": info.base_font,
        "descendant_subtype": info.descendant_subtype,
        "encoding": info.encoding_report,
        "to_unicode": to_unicode,
        "cid_system_info": info.cid_system_info,
        "cid_to_gid_map": info.cid_to_gid_map,
        "font_descriptor": info.font_descriptor,
        "available_maps": list(info.available_maps),
        "state": state,
        "reasons": sorted(set(reasons)),
        "material_loss": bool(material),
        "observed_codes": observed_codes,
        "observed_codes_truncated": info.observed_codes_truncated,
        "unresolved_bytes": info.unresolved_bytes,
        "limit_reached": info.limit_reached,
    }
    return report, bool(material)


def _cid_lookup_for(info: _FontInfo, length: int,
                    code: int) -> tuple[int | None, str | None]:
    encoding = info.type0_encoding
    if encoding is None:
        return None, "cid_encoding_missing"
    if encoding.identity:
        if length != 2:
            return None, "cid_encoding_length"
        return code, None
    if encoding.limit_reached:
        return None, encoding.reason or "encoding_cmap_limit"
    if encoding.state in ("invalid", "ambiguous"):
        return None, encoding.reason or "encoding_cmap_invalid"
    if encoding.cmap is not None and encoding.state == "valid":
        cid, issue = encoding.cmap.lookup_cid(length, code)
        if cid is not None:
            return cid, None
        if issue == "conflict":
            return None, "encoding_cmap_ambiguous"
        if issue == "invalid":
            return None, "encoding_cmap_invalid"
        return None, "code_not_in_encoding_cmap"
    return None, encoding.reason or "encoding_cmap_unresolved"


def _font_recovery_evidence(info: _FontInfo) -> FontRecoveryEvidence:
    observed = sorted(info.observed.keys())
    to_unicode_lookup: dict[tuple[int, int], tuple[str | None, str | None]] = {}
    simple_lookup: dict[int, tuple[str | None, str | None]] = {}
    cid_lookup: dict[tuple[int, int], tuple[int | None, str | None]] = {}
    for length, code in observed:
        if info.cmap is not None:
            to_unicode_lookup[(length, code)] = info.cmap.lookup(length, code)
        if not info.is_type0 and info.simple_encoding is not None and length == 1:
            simple_lookup[code] = info.simple_encoding.decode(code)
        if info.is_type0:
            cid_lookup[(length, code)] = _cid_lookup_for(info, length, code)
    type0_encoding = info.type0_encoding
    simple_encoding = info.simple_encoding
    return FontRecoveryEvidence(
        resource=info.resource,
        fingerprint=info.fingerprint,
        subtype=info.subtype,
        is_type0=info.is_type0,
        descendant_subtype=info.descendant_subtype,
        to_unicode_present=info.to_unicode_present,
        to_unicode_state=(info.cmap.state if info.cmap is not None else "missing"),
        to_unicode_reason=(info.cmap.reason if info.cmap is not None else None),
        to_unicode_has_usecmap=bool(info.cmap and info.cmap.has_usecmap),
        simple_encoding_state=(simple_encoding.state
                               if simple_encoding is not None else None),
        simple_encoding_reason=(simple_encoding.reason
                                if simple_encoding is not None else None),
        type0_encoding_state=(type0_encoding.state
                              if type0_encoding is not None else None),
        type0_encoding_reason=(type0_encoding.reason
                               if type0_encoding is not None else None),
        type0_encoding_name=(type0_encoding.name
                             if type0_encoding is not None else None),
        type0_identity=bool(type0_encoding and type0_encoding.identity),
        type0_has_usecmap=bool(type0_encoding and type0_encoding.has_usecmap),
        cid_to_gid_map=info.cid_to_gid_map,
        embedded_font_keys=tuple(name for name in
                                 info.font_descriptor.get("embedded", [])
                                 if isinstance(name, str)),
        to_unicode_lookup=MappingProxyType(to_unicode_lookup),
        simple_lookup=MappingProxyType(simple_lookup),
        cid_lookup=MappingProxyType(cid_lookup),
        font_file_key=info.font_file_key,
        font_file_stream=info.font_file_stream,
        cid_to_gid_stream=info.cid_to_gid_stream,
    )


def _signal_correlation(source_text: str, extracted_text: str,
                        source_complete: bool) -> tuple[
                            dict[str, object], bool]:
    source_signals = _sig(source_text)
    extracted_signals = _sig(extracted_text)
    correlations: list[dict[str, object]] = []
    material = False
    for name in ("cid", "replacement", "pua", "controls"):
        source_count = source_signals[name]
        extracted_count = extracted_signals[name]
        if source_count == 0 and extracted_count == 0:
            continue
        origin = "literal_source"
        unexplained = 0
        if source_count >= extracted_count and source_count > 0:
            origin = "literal_source"
        elif source_count > 0:
            origin = ("artifact_suspected" if source_complete
                      else "unknown")
            unexplained = extracted_count - source_count
        else:
            if source_complete:
                origin = "artifact_suspected"
                unexplained = extracted_count
            else:
                origin = "unknown"
        if origin == "artifact_suspected":
            material = True
        correlations.append({
            "signal": name,
            "source_count": source_count,
            "extracted_count": extracted_count,
            "origin": origin,
            "unexplained_count": unexplained if origin == "artifact_suspected" else 0,
        })
    return {
        "source": source_signals,
        "extracted": extracted_signals,
        "correlations": correlations,
    }, material


class CharacterInspector:
    """Stateful per-document inspector invoked by ``PdfExtractor``."""

    def __init__(self, *, max_stream_bytes: int, max_output_chars: int,
                 collect_recovery: bool = False) -> None:
        self.max_stream_bytes = max_stream_bytes
        self.max_output_chars = max_output_chars
        self.collect_recovery = collect_recovery
        self.pages: list[dict[str, object]] = []
        self.font_entries = 0
        self.truncated = False
        self.limit_reached = False
        self.state_counts: dict[str, int] = {}
        self._recovery_evidence: dict[int, PageRecoveryEvidence] = {}

    def page_evidence(self, page_number: int) -> PageRecoveryEvidence | None:
        return self._recovery_evidence.get(page_number)

    def pop_page_evidence(self, page_number: int) -> PageRecoveryEvidence | None:
        return self._recovery_evidence.pop(page_number, None)

    def _limit_page(self, page_number: int, reason: str,
                    candidate: dict[str, object] | None,
                    text: str) -> dict[str, object]:
        report: dict[str, object] = {
            "page": page_number,
            "state": "unknown",
            "reason": reason,
            "material_loss": True,
            "inspection_complete": False,
            "limit_reached": True,
            "candidate": candidate,
            "fonts": [],
            "text_operators": 0,
            "content_operations": 0,
            "actual_text": {"spans": 0, "characters": 0,
                            "invalid_spans": 0},
            "signals": {
                "source": _sig(""), "extracted": _sig(text),
                "correlations": [],
            },
            "page_issues": [reason],
        }
        self.limit_reached = True
        return report

    def inspect_page(self, page: Any, page_number: int, *,
                     text: str,
                     candidate: dict[str, object] | None) -> dict[str, object]:
        if page is None:
            report: dict[str, object] = {
                "page": page_number,
                "state": "unknown",
                "reason": "page_unavailable",
                "material_loss": bool(text.strip()),
                "inspection_complete": False,
                "limit_reached": False,
                "candidate": candidate,
                "fonts": [],
                "text_operators": 0,
                "content_operations": 0,
                "actual_text": {"spans": 0, "characters": 0,
                                "invalid_spans": 0},
                "signals": {
                    "source": _sig(""), "extracted": _sig(text),
                    "correlations": [],
                },
                "page_issues": ["page_unavailable"],
            }
            self.pages.append(report)
            self.state_counts["unknown"] = self.state_counts.get("unknown", 0) + 1
            return report
        classes = _classes()
        work = _PageWork(page_number, page, text, candidate,
                         collect_recovery=self.collect_recovery)
        try:
            resources = None
            try:
                resources = page.get_inherited("/Resources", None)
                resources = _resolve(resources)
            except Exception:
                resources = None
                work.add_issue("resources_unavailable")
            fonts_dict = None
            if isinstance(resources, classes["DictionaryObject"]):
                try:
                    fonts_dict = _resolve(resources.get("/Font"))
                except Exception:
                    fonts_dict = None
                    work.add_issue("font_resources_unavailable")
            elif resources is not None:
                work.add_issue("resources_unavailable")
            try:
                contents = page.get_contents()
            except Exception:
                contents = None
                work.add_issue("content_unavailable")
            operations = []
            if contents is not None:
                try:
                    operations = contents.operations
                except Exception:
                    operations = []
                    work.add_issue("content_operations_unavailable")
            if len(operations) > MAX_CONTENT_OPERATIONS:
                work.limit_reached = True
                work.limit_reason = "content_operation_limit"
                work.add_issue("content_operation_limit")
                raise InspectionLimit("content_operation_limit")
            properties_dict = None
            xobjects_dict = None
            if isinstance(resources, classes["DictionaryObject"]):
                try:
                    properties_dict = _resolve(resources.get("/Properties"))
                except Exception:
                    properties_dict = None
                try:
                    xobjects_dict = _resolve(resources.get("/XObject"))
                except Exception:
                    xobjects_dict = None
            for operands, operator in operations:
                work.content_operations += 1
                if operator == b"q":
                    if len(work.graphics_stack) >= MAX_GRAPHICS_STACK:
                        work.limit_reached = True
                        work.limit_reason = "graphics_stack_limit"
                        work.add_issue("graphics_stack_limit")
                        raise InspectionLimit("graphics_stack_limit")
                    work.graphics_stack.append(work.current_font)
                elif operator == b"Q":
                    if work.graphics_stack:
                        work.current_font = work.graphics_stack.pop()
                elif operator == b"Tf":
                    if len(operands) >= 1 and isinstance(operands[0], str):
                        resource = str(operands[0])
                        work.current_font = resource
                        if len(work.fonts) >= MAX_FONTS_PER_PAGE and resource not in work.fonts:
                            work.limit_reached = True
                            work.limit_reason = "font_resource_limit"
                            work.add_issue("font_resource_limit")
                            raise InspectionLimit("font_resource_limit")
                        _resolve_font(work, fonts_dict, resource,
                                      self.max_stream_bytes)
                    else:
                        work.add_issue("invalid_font_operator")
                elif operator == b"Do":
                    if (len(operands) != 1 or not isinstance(operands[0], str)
                            or not isinstance(xobjects_dict,
                                              classes["DictionaryObject"])):
                        work.xobject_unresolved += 1
                    else:
                        try:
                            reference = xobjects_dict.get(str(operands[0]))
                            item = (_resolve(reference)
                                    if reference is not None else None)
                        except Exception:
                            item = None
                        if not isinstance(item, classes["DictionaryObject"]):
                            work.xobject_unresolved += 1
                        elif _name(_resolve(item.get("/Subtype"))) == "/Form":
                            work.form_xobjects += 1
                        elif _name(_resolve(item.get("/Subtype"))) != "/Image":
                            work.xobject_unresolved += 1
                elif operator == b"BMC":
                    if len(work.marked_stack) >= MAX_MARKED_DEPTH:
                        work.limit_reached = True
                        work.limit_reason = "marked_content_depth"
                        work.add_issue("marked_content_depth")
                        raise InspectionLimit("marked_content_depth")
                    work.marked_stack.append((None, None))
                elif operator == b"BDC":
                    if len(work.marked_stack) >= MAX_MARKED_DEPTH:
                        work.limit_reached = True
                        work.limit_reason = "marked_content_depth"
                        work.add_issue("marked_content_depth")
                        raise InspectionLimit("marked_content_depth")
                    actual_text = None
                    span_id = None
                    invalid = False
                    if len(operands) >= 2:
                        props = operands[1]
                        if isinstance(props, classes["DictionaryObject"]):
                            prop_dict = props
                        elif isinstance(props, str) and isinstance(
                                properties_dict, classes["DictionaryObject"]):
                            try:
                                prop_dict = _resolve(properties_dict.get(str(props)))
                            except Exception:
                                prop_dict = None
                        else:
                            prop_dict = None
                        if isinstance(prop_dict, classes["DictionaryObject"]):
                            try:
                                value = _resolve(prop_dict.get("/ActualText"))
                            except Exception:
                                value = None
                            if value is not None:
                                if isinstance(value, str):
                                    value = str(value)
                                    if value:
                                        if len(value) > MAX_ACTUAL_TEXT_CHARS:
                                            work.limit_reached = True
                                            work.limit_reason = "actual_text_limit"
                                            work.add_issue("actual_text_limit")
                                            raise InspectionLimit("actual_text_limit")
                                        actual_text = value
                                        work.actual_text_spans += 1
                                        work.actual_text_chars += len(value)
                                        work.actual_text_span_counter += 1
                                        span_id = work.actual_text_span_counter
                                        work.add_recovery_chunk(
                                            kind="actual_text",
                                            text=value,
                                            span_id=span_id,
                                        )
                                        work.append_decoded(value)
                                    else:
                                        invalid = True
                                else:
                                    invalid = True
                    if invalid:
                        work.add_issue("actual_text_invalid")
                    work.marked_stack.append((actual_text, span_id))
                elif operator == b"EMC":
                    if work.marked_stack:
                        work.marked_stack.pop()
                elif operator in (b"Tj", b"'"):
                    if operands:
                        work.text_operators += 1
                        _process_string(work, operands[-1],
                                        self.max_output_chars)
                elif operator == b'"':
                    if operands:
                        work.text_operators += 1
                        _process_string(work, operands[-1],
                                        self.max_output_chars)
                elif operator == b"TJ":
                    if operands:
                        work.text_operators += 1
                        values = operands[0]
                        if isinstance(values, (list, tuple)) or (
                                hasattr(values, "__iter__")
                                and not isinstance(values, str)):
                            for item in values:
                                if isinstance(item, str) or isinstance(
                                        item, (bytes, bytearray)):
                                    _process_string(work, item,
                                                    self.max_output_chars)
                        else:
                            work.add_issue("invalid_TJ_operand")
                elif operator == b"INLINE IMAGE":
                    # Inline images are not text and never rendered.
                    continue
        except InspectionLimit as exc:
            self.limit_reached = True
            report = self._limit_page(
                page_number, exc.reason, candidate, text
            )
            self.pages.append(report)
            self.state_counts["unknown"] = self.state_counts.get("unknown", 0) + 1
            return report
        except Exception:
            report = self._limit_page(
                page_number, "inspection_failed", candidate, text
            )
            self.pages.append(report)
            self.state_counts["unknown"] = self.state_counts.get("unknown", 0) + 1
            return report

        font_reports: list[dict[str, object]] = []
        page_material = False
        worst_state = "mapped"
        severity = {"invalid": 5, "ambiguous": 4, "unknown": 3,
                    "partial": 2, "missing": 2, "mapped": 0}
        page_reasons: list[str] = []
        for resource in work.font_order:
            remaining = MAX_DOCUMENT_FONTS - self.font_entries
            if remaining <= 0:
                self.truncated = True
                self.limit_reached = True
                work.limit_reached = True
                work.limit_reason = "document_font_limit"
                work.add_issue("document_font_limit")
                page_material = True
                page_reasons.append("document_font_limit")
                break
            info = work.fonts[resource]
            font_report, material = _finalize_font(info)
            self.font_entries += 1
            if material:
                page_material = True
            active = bool(font_report["observed_codes"]) or material
            if active:
                font_reports.append(font_report)
                state = str(font_report["state"])
                if severity.get(state, 3) > severity.get(worst_state, 0):
                    worst_state = state
                for reason in font_report["reasons"]:
                    if reason not in page_reasons and len(page_reasons) < 16:
                        page_reasons.append(str(reason))
        if work.limit_reached:
            self.limit_reached = True
            page_material = True
            worst_state = "unknown"
            if work.limit_reason and work.limit_reason not in page_reasons:
                page_reasons.append(work.limit_reason)
        if work.unresolved_bytes:
            page_material = True
        if (text.strip() and work.source_bytes == 0
                and work.actual_text_spans == 0):
            # Text from Form XObjects or another unvisited source cannot be
            # attributed to inspected codes; abstain instead of claiming
            # a clean mapping.
            page_material = True
            worst_state = "unknown"
            if "page_text_not_reached" not in page_reasons:
                page_reasons.append("page_text_not_reached")
        if text.strip() and (work.form_xobjects or work.xobject_unresolved):
            page_material = True
            worst_state = "unknown"
            reason_code = ("form_xobject_not_inspected"
                           if work.form_xobjects else "xobject_unresolved")
            if reason_code not in page_reasons:
                page_reasons.append(reason_code)
            if reason_code not in work.page_issues:
                work.page_issues.append(reason_code)
        source_text = "".join(work.decoded_chars)
        if not work.decoded_complete:
            source_complete = False
        else:
            source_complete = (
                work.unresolved_bytes == 0
                and all(int(font_report.get("unresolved_bytes", 0)) == 0
                        for font_report in font_reports)
                and all(not any(
                    code["state"] == "unmapped"
                    for code in font_report["observed_codes"]
                ) for font_report in font_reports)
            )
        signals_report, artifact_material = _signal_correlation(
            source_text, text, source_complete
        )
        if artifact_material:
            page_material = True
            if worst_state == "mapped":
                worst_state = "unknown"
            page_reasons.append("extractor_signal_unexplained")
        if page_material and worst_state == "mapped":
            worst_state = "unknown"
        reason = page_reasons[0] if page_reasons else None
        report = {
            "page": page_number,
            "state": worst_state if page_material or work.text_operators else "mapped",
            "reason": reason,
            "material_loss": bool(page_material),
            "inspection_complete": not work.limit_reached,
            "limit_reached": bool(work.limit_reached),
            "candidate": candidate,
            "fonts": font_reports,
            "text_operators": work.text_operators,
            "content_operations": work.content_operations,
            "actual_text": {
                "spans": work.actual_text_spans,
                "characters": work.actual_text_chars,
                "invalid_spans": int("actual_text_invalid" in work.page_issues),
            },
            "signals": signals_report,
            "page_issues": sorted(set(work.page_issues + page_reasons))[:16],
        }
        if self.collect_recovery:
            evidence_fonts = {
                resource: _font_recovery_evidence(work.fonts[resource])
                for resource in work.font_order if resource in work.fonts
            }
            self._recovery_evidence[page_number] = PageRecoveryEvidence(
                page=page_number,
                chunks=tuple(work.recovery_chunks),
                fonts=MappingProxyType(evidence_fonts),
                source_text=source_text,
                source_complete=source_complete,
                limit_reached=bool(work.limit_reached or self.limit_reached),
                inspection_complete=not work.limit_reached,
                page_issues=tuple(report["page_issues"]),
                text_operators=work.text_operators,
                decoded_chars=work.decoded_length,
            )
        self.pages.append(report)
        state = str(report["state"])
        self.state_counts[state] = self.state_counts.get(state, 0) + 1
        return report

    def report(self) -> dict[str, object]:
        material_pages = sum(
            1 for page in self.pages if page.get("material_loss")
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "policy_version": POLICY_VERSION,
            "inspection_version": INSPECTION_VERSION,
            "limits": limits(),
            "summary": {
                "pages_inspected": len(self.pages),
                "pages_with_material_loss": material_pages,
                "fonts_inspected": self.font_entries,
                "states": dict(sorted(self.state_counts.items())),
                "truncated": self.truncated,
                "limit_reached": self.limit_reached,
            },
            "pages": list(self.pages),
        }
