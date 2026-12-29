"""Deterministic, bounded PDF character recovery from local evidence.

The resolver only replaces text when every source code in the page has an
unambiguous Unicode mapping backed by an inspected map: a valid ``ToUnicode``
CMap, an explicit simple-font encoding/``Differences`` table, a bounded
``ActualText`` span, or a local TrueType ``cmap`` reached through a verified
``Encoding`` CMap, ``CIDToGIDMap`` and embedded ``FontFile2`` stream.

It never guesses Unicode, invents layout, uses OCR, renders pages, contacts the
network or invokes external processes.  ``pypdf`` is never imported here; the
page evidence arrives as immutable in-memory objects from
``pdf_characters``.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
import re
import unicodedata
from types import MappingProxyType

from mason.contracts import canonical_sha256

from .pdf_characters import (FontRecoveryEvidence, PageRecoveryEvidence,
                             RecoveryChunk, RecoveryCode,
                             _signal_correlation, read_recovery_stream)

SCHEMA_VERSION = "1.0"
POLICY_VERSION = "pdf-recovery-1"
RESOLVER_VERSION = "1.0"
ENGINE = "pdf-character-recovery"
EMBEDDED_PARSER_VERSION = "local-truetype-cmap-1.0"
SUPPORTED_MAPS = ("actual_text", "embedded_truetype_cmap", "encoding",
                  "to_unicode")

MAX_CODE_BYTES = 4
MAX_FONT_STREAM_BYTES = 256 * 1024
MAX_CID_MAP_BYTES = 256 * 1024
MAX_CID_ENTRIES = 65_536
MAX_FONT_TABLE_COUNT = 128
MAX_CMAP_SUBTABLES = 64
MAX_CMAP_SEGMENTS = 8_192
MAX_CMAP_GROUPS = 8_192
MAX_CMAP_ENTRIES = 65_536
MAX_PAGE_CODES = 200_000
MAX_PAGE_CHARS = 1_000_000
MAX_PAGE_LENGTH = 4
MAX_FONT_CACHE_ENTRIES = 64
MAX_FONT_CACHE_BYTES = 16 * 1024 * 1024

_CID_PATTERN = re.compile(r"\(cid:\d+\)", re.IGNORECASE)
_BLOCKING_PAGE_ISSUES = frozenset({
    "ambiguous_code_length",
    "code_outside_codespace",
    "codespace_unresolved",
    "no_font_selected",
    "font_resource_missing",
    "font_resource_limit",
    "document_font_limit",
    "content_operation_limit",
    "content_unavailable",
    "content_operations_unavailable",
    "resources_unavailable",
    "font_resources_unavailable",
    "observed_code_limit",
    "code_occurrence_limit",
    "actual_text_invalid",
    "actual_text_limit",
    "inspection_failed",
    "text_operand_unresolved",
    "invalid_TJ_operand",
    "form_xobject_not_inspected",
    "xobject_unresolved",
    "page_text_not_reached",
    "graphics_stack_limit",
    "marked_content_depth",
    "inspection_limit",
    "page_unavailable",
})


def limits() -> dict[str, int]:
    """Versioned deterministic recovery budgets included in revision digests."""
    return {
        "max_code_bytes": MAX_CODE_BYTES,
        "max_font_stream_bytes": MAX_FONT_STREAM_BYTES,
        "max_cid_map_bytes": MAX_CID_MAP_BYTES,
        "max_cid_entries": MAX_CID_ENTRIES,
        "max_font_table_count": MAX_FONT_TABLE_COUNT,
        "max_cmap_subtables": MAX_CMAP_SUBTABLES,
        "max_cmap_segments": MAX_CMAP_SEGMENTS,
        "max_cmap_groups": MAX_CMAP_GROUPS,
        "max_cmap_entries": MAX_CMAP_ENTRIES,
        "max_page_codes": MAX_PAGE_CODES,
        "max_page_chars": MAX_PAGE_CHARS,
        "max_font_cache_entries": MAX_FONT_CACHE_ENTRIES,
        "max_font_cache_bytes": MAX_FONT_CACHE_BYTES,
    }


class _RecoverySyntax(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


@dataclass(frozen=True, slots=True)
class RecoverySourceCode:
    """Original code with exact resource/fingerprint lineage."""

    resource: str | None
    font_fingerprint: str | None
    length: int
    code: int


@dataclass(frozen=True, slots=True)
class RecoveryUnit:
    sequence: int
    kind: str
    text: str
    codes: tuple[RecoverySourceCode, ...]
    evidence: str
    map_digest: str


@dataclass(frozen=True, slots=True)
class RecoveryFontUse:
    resource: str
    fingerprint: str
    maps: tuple[str, ...]
    codes: int
    reasons: tuple[str, ...]
    map_digests: tuple[tuple[str, str], ...]

    def report(self) -> dict[str, object]:
        return {
            "resource": self.resource,
            "fingerprint": self.fingerprint,
            "maps": list(self.maps),
            "codes": self.codes,
            "reasons": list(self.reasons),
            "map_digests": [
                {"map": name, "digest": digest}
                for name, digest in self.map_digests
            ],
        }


@dataclass(frozen=True, slots=True)
class RecoveryCandidate:
    """Immutable decision for one page; text is never copied to reports."""

    page: int
    status: str
    reason: str | None
    text: str | None = field(repr=False)
    evidence_sha256: str
    maps: tuple[str, ...]
    fonts: tuple[RecoveryFontUse, ...]
    units: tuple[RecoveryUnit, ...] = field(repr=False)
    comparison: str = "not_compared"
    source_codes: int = 0
    decoded_chars: int = 0
    limit_reached: bool = False
    signals: Mapping[str, object] | None = None

    def report(self) -> dict[str, object]:
        report: dict[str, object] = {
            "page": self.page,
            "status": self.status,
            "reason": self.reason,
            "comparison": self.comparison,
            "evidence_sha256": self.evidence_sha256,
            "maps": list(self.maps),
            "source_codes": self.source_codes,
            "decoded_chars": self.decoded_chars,
            "limit_reached": self.limit_reached,
            "fonts": [item.report() for item in self.fonts],
        }
        if self.signals is not None:
            report["signals"] = {
                "source": dict(self.signals.get("source", {})),
                "extracted": dict(self.signals.get("extracted", {})),
                "correlations": [dict(item) for item in
                                 self.signals.get("correlations", [])],
            }
        return report


def _u16(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 2 > len(data):
        raise _RecoverySyntax("embedded_cmap_truncated")
    return int.from_bytes(data[offset:offset + 2], "big")


def _u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise _RecoverySyntax("embedded_cmap_truncated")
    return int.from_bytes(data[offset:offset + 4], "big")


def _validate_unicode_scalar(value: int) -> None:
    if value < 0 or value > 0x10FFFF:
        raise _RecoverySyntax("embedded_cmap_codepoint_invalid")
    if 0xD800 <= value <= 0xDFFF:
        raise _RecoverySyntax("embedded_cmap_codepoint_invalid")


def _merge_cmap_mapping(target: dict[int, int], code: int, gid: int) -> None:
    if not 0 <= gid <= 0xFFFF:
        raise _RecoverySyntax("embedded_cmap_glyph_invalid")
    _validate_unicode_scalar(code)
    if gid == 0:
        return
    previous = target.get(code)
    if previous is not None and previous != gid:
        raise _RecoverySyntax("embedded_cmap_conflict")
    target[code] = gid


def _parse_format_4(sub: bytes, out: dict[int, int],
                    budget: list[int]) -> None:
    length = _u16(sub, 2)
    if length < 16 or length > len(sub):
        raise _RecoverySyntax("embedded_cmap_invalid")
    sub = sub[:length]
    seg_x2 = _u16(sub, 6)
    if seg_x2 == 0 or seg_x2 % 2:
        raise _RecoverySyntax("embedded_cmap_invalid")
    segments = seg_x2 // 2
    if segments > MAX_CMAP_SEGMENTS:
        raise _RecoverySyntax("embedded_cmap_limit")
    if length < 16 + 8 * segments:
        raise _RecoverySyntax("embedded_cmap_invalid")
    end_base = 14
    start_base = 16 + 2 * segments
    delta_base = 16 + 4 * segments
    range_offset_base = 16 + 6 * segments
    for index in range(segments):
        end_code = _u16(sub, end_base + 2 * index)
        start_code = _u16(sub, start_base + 2 * index)
        delta = _u16(sub, delta_base + 2 * index)
        range_offset = _u16(sub, range_offset_base + 2 * index)
        if start_code > end_code:
            raise _RecoverySyntax("embedded_cmap_invalid")
        for code in range(start_code, end_code + 1):
            if code == 0xFFFF:
                continue
            if range_offset == 0:
                gid = (code + delta) & 0xFFFF
            else:
                position = (range_offset_base + 2 * index + range_offset
                            + 2 * (code - start_code))
                if position + 2 > length:
                    raise _RecoverySyntax("embedded_cmap_invalid")
                gid = _u16(sub, position)
            budget[0] += 1
            if budget[0] > MAX_CMAP_ENTRIES:
                raise _RecoverySyntax("embedded_cmap_limit")
            if gid == 0:
                continue
            _merge_cmap_mapping(out, code, gid)


def _parse_format_6(sub: bytes, out: dict[int, int],
                    budget: list[int]) -> None:
    length = _u16(sub, 2)
    first_code = _u16(sub, 6)
    entry_count = _u16(sub, 8)
    if length < 10 + 2 * entry_count or length > len(sub):
        raise _RecoverySyntax("embedded_cmap_invalid")
    if entry_count > MAX_CMAP_ENTRIES:
        raise _RecoverySyntax("embedded_cmap_limit")
    for index in range(entry_count):
        gid = _u16(sub, 10 + 2 * index)
        if gid == 0:
            continue
        budget[0] += 1
        if budget[0] > MAX_CMAP_ENTRIES:
            raise _RecoverySyntax("embedded_cmap_limit")
        _merge_cmap_mapping(out, first_code + index, gid)


def _parse_format_12(sub: bytes, out: dict[int, int],
                     budget: list[int]) -> None:
    length = _u32(sub, 4)
    group_count = _u32(sub, 12)
    if length < 16 + 12 * group_count or length > len(sub):
        raise _RecoverySyntax("embedded_cmap_invalid")
    if group_count > MAX_CMAP_GROUPS:
        raise _RecoverySyntax("embedded_cmap_limit")
    sub = sub[:length]
    for index in range(group_count):
        base = 16 + 12 * index
        start = _u32(sub, base)
        end = _u32(sub, base + 4)
        start_gid = _u32(sub, base + 8)
        if start > end or end > 0x10FFFF:
            raise _RecoverySyntax("embedded_cmap_invalid")
        count = end - start + 1
        if budget[0] + count > MAX_CMAP_ENTRIES:
            raise _RecoverySyntax("embedded_cmap_limit")
        for code in range(start, end + 1):
            gid = start_gid + (code - start)
            budget[0] += 1
            _merge_cmap_mapping(out, code, gid)


def _parse_format_0(sub: bytes, out: dict[int, int],
                    budget: list[int]) -> None:
    length = _u16(sub, 2)
    if length < 262 or length > len(sub):
        raise _RecoverySyntax("embedded_cmap_invalid")
    for code in range(256):
        gid = sub[6 + code]
        if gid == 0:
            continue
        budget[0] += 1
        if budget[0] > MAX_CMAP_ENTRIES:
            raise _RecoverySyntax("embedded_cmap_limit")
        _merge_cmap_mapping(out, code, gid)


def _parse_true_type_cmap(data: bytes) -> tuple[
        Mapping[int, int | None], int, str | None]:
    """Return a conservative inverse GID -> Unicode map or a stable reason."""
    try:
        if len(data) < 12:
            raise _RecoverySyntax("embedded_font_invalid")
        version = _u32(data, 0)
        if version not in (0x00010000, 0x74727565):
            raise _RecoverySyntax("embedded_font_format_unsupported")
        table_count = _u16(data, 4)
        if table_count < 1 or table_count > MAX_FONT_TABLE_COUNT:
            raise _RecoverySyntax("embedded_font_invalid")
        if 12 + 16 * table_count > len(data):
            raise _RecoverySyntax("embedded_font_invalid")
        cmap_offset = None
        cmap_length = None
        for index in range(table_count):
            base = 12 + 16 * index
            tag = data[base:base + 4]
            offset = _u32(data, base + 8)
            length = _u32(data, base + 12)
            if offset < 0 or length < 0 or offset + length > len(data):
                raise _RecoverySyntax("embedded_font_invalid")
            if tag == b"cmap":
                if cmap_offset is not None:
                    raise _RecoverySyntax("embedded_font_invalid")
                cmap_offset = offset
                cmap_length = length
        if cmap_offset is None or cmap_length is None:
            raise _RecoverySyntax("embedded_cmap_missing")
        cmap = data[cmap_offset:cmap_offset + cmap_length]
        if len(cmap) < 4:
            raise _RecoverySyntax("embedded_cmap_invalid")
        if _u16(cmap, 0) != 0:
            raise _RecoverySyntax("embedded_cmap_invalid")
        table_count = _u16(cmap, 2)
        if table_count < 1 or table_count > MAX_CMAP_SUBTABLES:
            raise _RecoverySyntax("embedded_cmap_invalid")
        if 4 + 8 * table_count > len(cmap):
            raise _RecoverySyntax("embedded_cmap_invalid")
        unicode_offsets: list[int] = []
        for index in range(table_count):
            base = 4 + 8 * index
            platform = _u16(cmap, base)
            encoding = _u16(cmap, base + 2)
            offset = _u32(cmap, base + 4)
            if offset >= len(cmap):
                raise _RecoverySyntax("embedded_cmap_invalid")
            supported = (platform == 0
                         or (platform == 3 and encoding in (1, 10)))
            if supported and offset not in unicode_offsets:
                unicode_offsets.append(offset)
        if not unicode_offsets:
            raise _RecoverySyntax("embedded_cmap_unicode_missing")
        mapping: dict[int, int] = {}
        budget = [0]
        for offset in unicode_offsets:
            sub = cmap[offset:]
            fmt = _u16(sub, 0)
            if fmt == 4:
                _parse_format_4(sub, mapping, budget)
            elif fmt == 6:
                _parse_format_6(sub, mapping, budget)
            elif fmt == 12:
                _parse_format_12(sub, mapping, budget)
            elif fmt == 0:
                _parse_format_0(sub, mapping, budget)
            else:
                raise _RecoverySyntax("embedded_cmap_format_unsupported")
        inverse: dict[int, int | None] = {}
        for code, gid in mapping.items():
            if gid in inverse:
                if inverse[gid] != code:
                    inverse[gid] = None
            else:
                inverse[gid] = code
        return MappingProxyType(inverse), len(mapping), None
    except _RecoverySyntax as exc:
        return MappingProxyType({}), 0, exc.reason


@dataclass(frozen=True, slots=True)
class _EmbeddedFontData:
    map_digest: str
    inverse: Mapping[int, int | None]
    cid_bytes: bytes | None
    entries: int
    issue: str | None


def _collapse_whitespace(text: str) -> str:
    return "".join(text.split())


def _candidate_signals(text: str) -> dict[str, int]:
    return {
        "replacement": text.count("\ufffd"),
        "pua": sum(unicodedata.category(char) == "Co" for char in text),
        "controls": sum(unicodedata.category(char) == "Cc"
                        and char not in "\n\r\t" for char in text),
        "cid": len(_CID_PATTERN.findall(text)),
    }


def _validate_recovered_text(text: str) -> tuple[str | None, str | None]:
    stripped = text.strip()
    if not stripped:
        return None, "recovered_text_empty"
    for char in stripped:
        if char == "\ufffd":
            return None, "recovered_text_replacement"
        if char in "\n\r\t":
            continue
        category = unicodedata.category(char)
        if category in {"Cc", "Cs"}:
            return None, "recovered_text_invalid"
    if _CID_PATTERN.search(stripped):
        return None, "recovered_text_cid_artifact"
    return stripped, None


class PDFCharacterResolver:
    """Stateful per-document deterministic resolver with bounded caching."""

    def __init__(self, *, max_stream_bytes: int = 16 * 1024 * 1024,
                 max_output_chars: int = 16 * 1024 * 1024) -> None:
        if type(max_stream_bytes) is not int or max_stream_bytes < 1:
            raise ValueError("max_stream_bytes must be a positive integer")
        if type(max_output_chars) is not int or max_output_chars < 1:
            raise ValueError("max_output_chars must be a positive integer")
        self.max_stream_bytes = max_stream_bytes
        self.max_output_chars = max_output_chars
        self._embedded_cache: dict[tuple[str, str, str], _EmbeddedFontData] = {}
        self._embedded_cache_bytes = 0

    def _map_digest(self, font: FontRecoveryEvidence, kind: str) -> str:
        return canonical_sha256({
            "policy": POLICY_VERSION,
            "resolver_version": RESOLVER_VERSION,
            "font_fingerprint": font.fingerprint,
            "map": kind,
        })

    def _embedded_data(self, font: FontRecoveryEvidence) -> _EmbeddedFontData:
        key = (font.fingerprint, POLICY_VERSION, RESOLVER_VERSION)
        cached = self._embedded_cache.get(key)
        if cached is not None:
            return cached
        map_digest = self._map_digest(font, "embedded_truetype_cmap")
        issue = None
        inverse: Mapping[int, int | None] = MappingProxyType({})
        cid_bytes = None
        entries = 0
        font_bytes = None
        consumed = 0
        if font.descendant_subtype != "/CIDFontType2":
            issue = "embedded_font_subtype_unsupported"
        elif font.font_file_key != "/FontFile2" or font.font_file_stream is None:
            issue = "embedded_font_unavailable"
        elif font.cid_to_gid_map not in ("identity", "absent", "stream"):
            issue = "cid_to_gid_unavailable"
        elif (len(self._embedded_cache) >= MAX_FONT_CACHE_ENTRIES
              or self._embedded_cache_bytes >= MAX_FONT_CACHE_BYTES):
            issue = "recovery_cache_limit"
        else:
            font_bytes, stream_issue = read_recovery_stream(
                font.font_file_stream,
                min(self.max_stream_bytes, MAX_FONT_STREAM_BYTES),
            )
            if font_bytes is None:
                issue = ("embedded_font_limit" if stream_issue == "limit"
                         else "embedded_font_unavailable")
            else:
                consumed += len(font_bytes)
                if font.cid_to_gid_map == "stream":
                    if font.cid_to_gid_stream is None:
                        issue = "cid_to_gid_unavailable"
                    else:
                        cid_bytes, cid_issue = read_recovery_stream(
                            font.cid_to_gid_stream,
                            min(self.max_stream_bytes, MAX_CID_MAP_BYTES),
                        )
                        if cid_bytes is None:
                            issue = ("cid_to_gid_limit"
                                     if cid_issue == "limit"
                                     else "cid_to_gid_unavailable")
                        elif len(cid_bytes) > MAX_CID_ENTRIES * 2:
                            issue = "cid_to_gid_limit"
                        else:
                            consumed += len(cid_bytes)
                if issue is None and font_bytes is not None:
                    inverse, entries, parse_issue = _parse_true_type_cmap(
                        font_bytes)
                    issue = parse_issue
                if (issue is None
                        and self._embedded_cache_bytes + consumed
                        > MAX_FONT_CACHE_BYTES):
                    issue = "recovery_cache_limit"
        data = _EmbeddedFontData(
            map_digest=map_digest,
            inverse=inverse,
            cid_bytes=cid_bytes,
            entries=entries,
            issue=issue,
        )
        if (issue != "recovery_cache_limit"
                and self._embedded_cache_bytes + consumed
                <= MAX_FONT_CACHE_BYTES
                and len(self._embedded_cache) < MAX_FONT_CACHE_ENTRIES):
            self._embedded_cache[key] = data
            self._embedded_cache_bytes += consumed
        return data

    def _resolve_code(self, font: FontRecoveryEvidence, length: int,
                      code: int) -> tuple[str | None, str | None, str | None,
                                        str | None]:
        """Return (unicode, evidence, map_digest, issue)."""
        if font.subtype in ("missing", "unknown") or font.fingerprint == "":
            return None, None, None, "font_unavailable"
        if not font.is_type0 and font.simple_encoding_state == "invalid":
            return None, None, None, "encoding_invalid"
        if font.is_type0 and font.type0_encoding_state == "invalid":
            return None, None, None, "encoding_cmap_invalid"
        if font.is_type0 and font.type0_encoding_state == "ambiguous":
            return None, None, None, "encoding_cmap_ambiguous"
        if font.to_unicode_present:
            state = font.to_unicode_state
            if state == "invalid":
                return None, None, None, "to_unicode_invalid"
            if state == "ambiguous":
                return None, None, None, "to_unicode_ambiguous"
            if state == "unknown":
                if font.to_unicode_has_usecmap:
                    return None, None, None, "to_unicode_usecmap_unresolved"
                reason = font.to_unicode_reason or "to_unicode_unresolved"
                return None, None, None, reason
            if state == "valid":
                value, lookup_issue = font.to_unicode_lookup.get(
                    (length, code), (None, "missing"))
                if value is not None:
                    return (value, "to_unicode",
                            self._map_digest(font, "to_unicode"), None)
                if lookup_issue == "conflict":
                    return None, None, None, "to_unicode_ambiguous"
                if lookup_issue == "invalid":
                    return None, None, None, "to_unicode_invalid"
            else:
                return None, None, None, "to_unicode_unresolved"
        if not font.is_type0:
            state = font.simple_encoding_state
            if state == "invalid":
                return None, None, None, "encoding_invalid"
            if state != "valid":
                reason = font.simple_encoding_reason or "encoding_unresolved"
                if reason == "encoding_missing":
                    reason = "encoding_missing"
                return None, None, None, reason
            value, lookup_issue = font.simple_lookup.get(
                code, (None, "encoding_unresolved"))
            if value is not None:
                return (value, "encoding",
                        self._map_digest(font, "encoding"), None)
            return (None, None, None,
                    lookup_issue or "code_not_in_encoding")
        state = font.type0_encoding_state
        if state == "invalid":
            return None, None, None, "encoding_cmap_invalid"
        if state == "ambiguous":
            return None, None, None, "encoding_cmap_ambiguous"
        if state is None:
            return None, None, None, "encoding_cmap_missing"
        if state == "unknown":
            if font.type0_has_usecmap:
                return None, None, None, "encoding_cmap_usecmap_unresolved"
            return (None, None, None,
                    font.type0_encoding_reason or "encoding_cmap_unresolved")
        cid, issue = font.cid_lookup.get(
            (length, code), (None, "encoding_cmap_unresolved"))
        if cid is None:
            return None, None, None, issue or "encoding_cmap_unresolved"
        data = self._embedded_data(font)
        if data.issue is not None:
            return None, None, None, data.issue
        if font.cid_to_gid_map in ("identity", "absent"):
            if not 0 <= cid <= 0xFFFF:
                return None, None, None, "cid_to_gid_missing"
            gid = cid
        elif font.cid_to_gid_map == "stream":
            if data.cid_bytes is None:
                return None, None, None, "cid_to_gid_unavailable"
            if cid < 0 or cid >= MAX_CID_ENTRIES or cid * 2 + 2 > len(
                    data.cid_bytes):
                return None, None, None, "cid_to_gid_missing"
            gid = int.from_bytes(data.cid_bytes[cid * 2:cid * 2 + 2], "big")
        else:
            return None, None, None, "cid_to_gid_unavailable"
        if gid == 0:
            return None, None, None, "embedded_cmap_missing_glyph"
        if gid not in data.inverse:
            return None, None, None, "embedded_cmap_missing_glyph"
        value = data.inverse[gid]
        if value is None:
            return None, None, None, "embedded_cmap_ambiguous_glyph"
        return chr(value), "embedded_truetype_cmap", data.map_digest, None

    @staticmethod
    def _evidence_digest(page: int, status: str, reason: str | None,
                         comparison: str, maps: tuple[str, ...],
                         fonts: tuple[RecoveryFontUse, ...],
                         units: tuple[RecoveryUnit, ...]) -> str:
        return canonical_sha256({
            "policy": POLICY_VERSION,
            "resolver_version": RESOLVER_VERSION,
            "page": page,
            "status": status,
            "reason": reason,
            "comparison": comparison,
            "maps": list(maps),
            "fonts": [item.report() for item in fonts],
            "units": [
                {
                    "sequence": unit.sequence,
                    "kind": unit.kind,
                    "evidence": unit.evidence,
                    "map_digest": unit.map_digest,
                    "codes": [
                        [code.resource, code.font_fingerprint,
                         code.length, code.code]
                        for code in unit.codes
                    ],
                    "text_sha256": _sha256_text(unit.text),
                }
                for unit in units
            ],
        })

    def recover_page(self, evidence: PageRecoveryEvidence | None,
                     page_report: dict[str, object] | None = None, *,
                     candidate_text: str = "",
                     competing_clean_texts: tuple[str, ...] = (),
                     candidate_engine: str | None = None,
                     candidate_version: str | None = None
                     ) -> RecoveryCandidate:
        page = evidence.page if evidence is not None else 0
        used_maps: set[str] = set()
        font_uses: dict[str, dict[str, object]] = {}
        units: list[RecoveryUnit] = []

        def font_builder(resource: str,
                         fingerprint: str) -> dict[str, object]:
            builder = font_uses.get(resource)
            if builder is None:
                builder = {
                    "resource": resource,
                    "fingerprint": fingerprint,
                    "maps": set(),
                    "codes": 0,
                    "reasons": [],
                    "digests": {},
                }
                font_uses[resource] = builder
            if builder["fingerprint"] != fingerprint:
                # Same resource with a different font fingerprint cannot be
                # merged silently.
                builder["reasons"].append("font_fingerprint_conflict")
            return builder

        def note_font(resource: str, fingerprint: str, map_name: str,
                      digest: str, reason: str | None = None) -> None:
            builder = font_builder(resource, fingerprint)
            builder["codes"] = int(builder["codes"]) + 1
            if reason is None:
                maps = builder["maps"]
                assert isinstance(maps, set)
                maps.add(map_name)
                digests = builder["digests"]
                assert isinstance(digests, dict)
                digests[map_name] = digest
            else:
                reasons = builder["reasons"]
                assert isinstance(reasons, list)
                if reason not in reasons and len(reasons) < 16:
                    reasons.append(reason)

        def frozen_fonts() -> tuple[RecoveryFontUse, ...]:
            result: list[RecoveryFontUse] = []
            for resource in sorted(font_uses):
                item = font_uses[resource]
                maps = item["maps"]
                reasons = item["reasons"]
                digests = item["digests"]
                assert isinstance(maps, set)
                assert isinstance(reasons, list)
                assert isinstance(digests, dict)
                result.append(RecoveryFontUse(
                    resource=resource,
                    fingerprint=str(item["fingerprint"]),
                    maps=tuple(sorted(maps)),
                    codes=int(item["codes"]),
                    reasons=tuple(reasons),
                    map_digests=tuple(sorted(digests.items())),
                ))
            return tuple(result)

        def build(status: str, reason: str | None, text: str | None,
                  comparison: str, limit_reached: bool = False,
                  source_codes: int = 0, decoded_chars: int = 0,
                  source_signals_text: str | None = None
                  ) -> RecoveryCandidate:
            font_tuple = frozen_fonts()
            map_tuple = tuple(sorted(used_maps))
            unit_tuple = tuple(units)
            digest = self._evidence_digest(
                page, status, reason, comparison, map_tuple, font_tuple,
                unit_tuple,
            )
            signals = None
            if status == "recovered" and text is not None:
                source_side = (source_signals_text
                               if source_signals_text is not None else text)
                raw_signals, _ = _signal_correlation(
                    source_side, text, True)
                signals = MappingProxyType({
                    "source": MappingProxyType(
                        dict(raw_signals["source"])),
                    "extracted": MappingProxyType(
                        dict(raw_signals["extracted"])),
                    "correlations": tuple(
                        MappingProxyType(dict(item))
                        for item in raw_signals["correlations"]),
                })
            return RecoveryCandidate(
                page=page, status=status, reason=reason, text=text,
                evidence_sha256=digest, maps=map_tuple, fonts=font_tuple,
                units=unit_tuple, comparison=comparison,
                source_codes=source_codes, decoded_chars=decoded_chars,
                limit_reached=limit_reached, signals=signals,
            )

        def abstain(reason: str, comparison: str = "abstained",
                    limit_reached: bool = False, source_codes: int = 0,
                    decoded_chars: int = 0) -> RecoveryCandidate:
            return build("abstained", reason, None, comparison,
                         limit_reached, source_codes, decoded_chars)

        if evidence is None:
            return abstain("inspection_evidence_unavailable")
        if not evidence.inspection_complete or evidence.limit_reached:
            return abstain("inspection_incomplete", limit_reached=True)
        for issue in evidence.page_issues:
            if issue in _BLOCKING_PAGE_ISSUES:
                return abstain("page_evidence_" + issue)

        chunks: tuple[RecoveryChunk, ...] = evidence.chunks
        actual_events = [chunk for chunk in chunks
                         if chunk.kind == "actual_text"]
        text_chunks = [chunk for chunk in chunks if chunk.kind == "text"]
        if len(actual_events) != sum(
                1 for chunk in chunks if chunk.kind == "actual_text"):
            return abstain("invalid_chunk_evidence")
        if any(chunk.kind not in ("text", "actual_text") for chunk in chunks):
            return abstain("invalid_chunk_evidence")
        span_ids = [event.span_id for event in actual_events]
        if any(span is None for span in span_ids):
            return abstain("invalid_actual_text_span")
        if len(span_ids) != len(set(span_ids)):
            return abstain("invalid_actual_text_span")
        span_set = {span for span in span_ids if span is not None}
        span_codes: dict[int, list[tuple[str, str, RecoveryCode]]] = {
            span: [] for span in span_set
        }
        for chunk in text_chunks:
            if chunk.span_id is not None:
                if chunk.span_id not in span_set:
                    return abstain("invalid_actual_text_span")
                if chunk.unresolved_bytes:
                    return abstain("actual_text_unresolved_codes")
                if (chunk.resource is None
                        or chunk.font_fingerprint is None):
                    return abstain("actual_text_font_unavailable")
                for code in chunk.codes:
                    span_codes[chunk.span_id].append(
                        (chunk.resource, chunk.font_fingerprint, code))
        for event in actual_events:
            assert event.span_id is not None
            if not span_codes.get(event.span_id):
                return abstain("actual_text_without_codes")
            if not event.text:
                return abstain("actual_text_invalid")

        decoded_chars = 0
        source_codes_total = 0

        def account_chars(text: str) -> bool:
            nonlocal decoded_chars
            decoded_chars += len(text)
            return (decoded_chars <= min(MAX_PAGE_CHARS,
                                         self.max_output_chars))

        for chunk in chunks:
            if chunk.kind == "actual_text":
                assert chunk.span_id is not None
                inner = span_codes[chunk.span_id]
                text = chunk.text or ""
                if len(inner) > MAX_PAGE_CODES:
                    return abstain("recovery_limit_codes", limit_reached=True)
                source_codes_total += len(inner)
                if source_codes_total > MAX_PAGE_CODES:
                    return abstain("recovery_limit_codes", limit_reached=True)
                if not account_chars(text):
                    return abstain("recovery_limit_chars", limit_reached=True)
                unit_digest = canonical_sha256({
                    "policy": POLICY_VERSION,
                    "resolver_version": RESOLVER_VERSION,
                    "page": page,
                    "span_id": chunk.span_id,
                    "text_sha256": _sha256_text(text),
                })
                source_list: list[RecoverySourceCode] = []
                for resource, fingerprint, code in inner:
                    used_maps.add("actual_text")
                    note_font(resource, fingerprint, "actual_text",
                              canonical_sha256({
                                  "policy": POLICY_VERSION,
                                  "resolver_version": RESOLVER_VERSION,
                                  "font_fingerprint": fingerprint,
                                  "map": "actual_text",
                              }))
                    source_list.append(RecoverySourceCode(
                        resource, fingerprint, code.length, code.code))
                units.append(RecoveryUnit(
                    sequence=chunk.sequence,
                    kind="actual_text",
                    text=text,
                    codes=tuple(source_list),
                    evidence="actual_text",
                    map_digest=unit_digest,
                ))
                continue
            if chunk.span_id is not None:
                continue
            if chunk.unresolved_bytes:
                return abstain("unresolved_code_bytes",
                               source_codes=source_codes_total,
                               decoded_chars=decoded_chars)
            if not chunk.codes:
                continue
            if chunk.resource is None or chunk.font_fingerprint is None:
                return abstain("font_unavailable",
                               source_codes=source_codes_total,
                               decoded_chars=decoded_chars)
            font = evidence.fonts.get(chunk.resource)
            if font is None or font.fingerprint != chunk.font_fingerprint:
                note_font(chunk.resource, chunk.font_fingerprint,
                          "none", "", "font_evidence_mismatch")
                return abstain("font_evidence_mismatch",
                               source_codes=source_codes_total,
                               decoded_chars=decoded_chars)
            for code in chunk.codes:
                if code.length < 1 or code.length > MAX_CODE_BYTES:
                    return abstain("invalid_code_length",
                                   source_codes=source_codes_total,
                                   decoded_chars=decoded_chars)
                source_codes_total += 1
                if source_codes_total > MAX_PAGE_CODES:
                    return abstain("recovery_limit_codes",
                                   limit_reached=True,
                                   source_codes=source_codes_total,
                                   decoded_chars=decoded_chars)
                value, evidence_kind, map_digest, issue = self._resolve_code(
                    font, code.length, code.code)
                if issue is not None or value is None:
                    reason = issue or "unmapped_code"
                    note_font(chunk.resource, font.fingerprint, "none", "",
                              reason)
                    return abstain(reason,
                                   source_codes=source_codes_total,
                                   decoded_chars=decoded_chars)
                assert evidence_kind is not None and map_digest is not None
                if not account_chars(value):
                    return abstain("recovery_limit_chars",
                                   limit_reached=True,
                                   source_codes=source_codes_total,
                                   decoded_chars=decoded_chars)
                used_maps.add(evidence_kind)
                note_font(chunk.resource, font.fingerprint, evidence_kind,
                          map_digest)
                units.append(RecoveryUnit(
                    sequence=chunk.sequence,
                    kind=evidence_kind,
                    text=value,
                    codes=(RecoverySourceCode(
                        chunk.resource, font.fingerprint,
                        code.length, code.code),),
                    evidence=evidence_kind,
                    map_digest=map_digest,
                ))
        if not units:
            return abstain("no_recoverable_codes")

        reconstructed = "".join(unit.text for unit in units)
        validated, validation_issue = _validate_recovered_text(reconstructed)
        if validated is None:
            return abstain(validation_issue or "recovered_text_invalid",
                           source_codes=source_codes_total,
                           decoded_chars=decoded_chars)

        recovered_collapse = _collapse_whitespace(validated)
        comparison = "no_candidate"
        output_text = validated
        candidate_stripped = candidate_text.strip() if candidate_text else ""
        if candidate_stripped:
            candidate_collapse = _collapse_whitespace(candidate_stripped)
            if candidate_collapse == recovered_collapse:
                comparison = "candidate_aligned_ignoring_whitespace"
                candidate_valid, _ = _validate_recovered_text(
                    candidate_stripped)
                if candidate_valid is not None:
                    output_text = candidate_valid
            else:
                signals = _candidate_signals(candidate_stripped)
                if any(signals.values()):
                    comparison = "candidate_artifact_replaced"
                    output_text = validated
                else:
                    return abstain(
                        "candidate_divergence_unexplained",
                        comparison="divergent_clean_candidate",
                        source_codes=source_codes_total,
                        decoded_chars=decoded_chars,
                    )
        for competing in competing_clean_texts:
            competing_stripped = competing.strip() if competing else ""
            if not competing_stripped:
                continue
            if _collapse_whitespace(competing_stripped) != recovered_collapse:
                return abstain(
                    "competing_candidate_divergence",
                    comparison="competing_candidate_divergence",
                    source_codes=source_codes_total,
                    decoded_chars=decoded_chars,
                )
        return build("recovered", None, output_text, comparison,
                     source_codes=source_codes_total,
                     decoded_chars=decoded_chars,
                     source_signals_text=validated)

    # Convenient aliases for callers that name the operation by resolution.
    resolve_page = recover_page
    resolve = recover_page


def build_recovery_report(
    page_reports: list[dict[str, object]],
    *,
    limit_reached: bool = False,
) -> dict[str, object]:
    recovered = sum(1 for item in page_reports
                    if item.get("status") == "recovered")
    abstained = sum(1 for item in page_reports
                    if item.get("status") == "abstained")
    maps: set[str] = set()
    for item in page_reports:
        for name in item.get("maps", []):
            if isinstance(name, str):
                maps.add(name)
    summary = {
        "pages_attempted": len(page_reports),
        "pages_recovered": recovered,
        "pages_abstained": abstained,
        "maps": sorted(maps),
        "limit_reached": bool(limit_reached or any(
            item.get("limit_reached") for item in page_reports)),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "resolver_version": RESOLVER_VERSION,
        "engine": ENGINE,
        "engine_version": RESOLVER_VERSION,
        "embedded_parser_version": EMBEDDED_PARSER_VERSION,
        "supported_maps": list(SUPPORTED_MAPS),
        "dependencies": {"fonttools": None},
        "limits": limits(),
        "summary": summary,
        "pages": list(page_reports),
    }
