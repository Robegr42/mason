"""Extracción local de texto, sin detección estadística ni pérdida silenciosa."""
from dataclasses import dataclass
import codecs
import re
from mason.contracts import DocumentRevision, canonical_sha256, exact_text_sha256
from mason.data.text_encoding import structural_unicode_codec
from mason.data.document import (Block, Diagnostic, Document, ExtractionResult,
    ExtractionState, Provenance, Severity, derived_digest, stable_block_id)


@dataclass(frozen=True, slots=True)
class PlaintextExtractor:
    regional_codec: str | None = None
    max_bytes: int = 16 * 1024 * 1024
    repair_mojibake: bool = False
    repair_expected_sha256: str | None = None
    name = "plaintext"
    version = "1.0"
    formats = ("text",)

    def __post_init__(self):
        if self.regional_codec not in (None, "cp1252"):
            raise ValueError("unsupported regional codec")
        if type(self.repair_mojibake) is not bool:
            raise ValueError("repair_mojibake must be boolean")
        if self.repair_expected_sha256 is not None and (not isinstance(self.repair_expected_sha256, str) or len(self.repair_expected_sha256) != 64 or any(c not in "0123456789abcdef" for c in self.repair_expected_sha256)):
            raise ValueError("repair_expected_sha256 must be a lowercase SHA-256")
        if self.repair_mojibake and self.repair_expected_sha256 is None:
            raise ValueError("repair requires the expected repaired text digest")
        if type(self.max_bytes) is not int or self.max_bytes < 1:
            raise ValueError("max_bytes must be positive")

    def available(self):
        return True

    def extract(self, source):
        raw = source.content
        def failure(code, message, details=None):
            d = Diagnostic(code, message, Severity.ERROR, "decode", details=details or {})
            return ExtractionResult(ExtractionState.FAILED, diagnostics=(d,))
        if len(raw) > self.max_bytes:
            return failure("TEXT_SIZE_LIMIT", "Text exceeds configured byte limit")
        if not raw:
            return failure("EMPTY_TEXT", "Empty text cannot form a document block")
        codec = None
        for bom, candidate in ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                               (codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"),
                               (codecs.BOM_UTF16_BE, "utf-16")):
            if raw.startswith(bom):
                codec = candidate
                break
        evidence = "bom" if codec else None
        if codec is None:
            codec = structural_unicode_codec(raw)
            if codec:
                evidence = "structural"
        utf8_failure = None
        try:
            if codec:
                text = raw.decode(codec, errors="strict")
            else:
                try:
                    text = raw.decode("utf-8", errors="strict")
                    codec = "utf-8"
                    evidence = "strict_utf8"
                except UnicodeDecodeError as exc:
                    utf8_failure = exc.start
                    if self.regional_codec is None:
                        raise
                    codec = self.regional_codec
                    # A valid UTF-8 multibyte run alongside invalid UTF-8 bytes can
                    # indicate mixed encodings; do not silently reinterpret it.
                    if re.search(rb"(?:[\xc2-\xdf][\x80-\xbf]|\xe0[\xa0-\xbf][\x80-\xbf]|[\xe1-\xec\xee-\xef][\x80-\xbf]{2}|\xed[\x80-\x9f][\x80-\xbf]|\xf0[\x90-\xbf][\x80-\xbf]{2}|[\xf1-\xf3][\x80-\xbf]{3}|\xf4[\x80-\x8f][\x80-\xbf]{2})", raw):
                        return failure("MIXED_ENCODING_SUSPECTED", "UTF-8 sequences coexist with invalid bytes", {"utf8_error_offset": utf8_failure})
                    evidence = "configured"
                    text = raw.decode(codec, errors="strict")
        except UnicodeDecodeError as exc:
            return failure("DECODE_ERROR", "Invalid or unsupported encoding", {"offset": exc.start, "codec": exc.encoding})
        bad = next(((i, ord(c)) for i, c in enumerate(text) if (ord(c) < 32 and c not in "\n\r\t\f") or 0x7f <= ord(c) <= 0x9f), None)
        if bad:
            return failure("BINARY_CONTROL", "Unexpected control character", {"offset": bad[0], "codepoint": bad[1]})
        if not text:
            return failure("EMPTY_TEXT", "Empty text cannot form a document block")
        diagnostics = [Diagnostic("TEXT_CODEC", "Text decoded strictly", Severity.INFO, "decode", details={"codec": codec, "evidence": evidence})]
        if utf8_failure is not None:
            diagnostics.append(Diagnostic("UTF8_DECODE_FAILED", "UTF-8 failed before configured regional fallback", Severity.WARNING, "decode", details={"offset": utf8_failure}))
        incomplete = "\ufffd" in text
        if incomplete:
            diagnostics.append(Diagnostic("REPLACEMENT_CHARACTER", "Source contains replacement character", Severity.WARNING, "decode", details={"offset": text.index("\ufffd")}))
        if any(marker in text for marker in ("Ã", "Â", "â€")):
            repaired = None
            if self.repair_mojibake:
                try:
                    candidate = text.encode("cp1252", errors="strict").decode("utf-8", errors="strict")
                    if candidate.encode("utf-8").decode("cp1252") == text and exact_text_sha256(candidate) == self.repair_expected_sha256 and "\ufffd" not in candidate and not any((ord(c) < 32 and c not in "\n\r\t\f") or 0x7f <= ord(c) <= 0x9f for c in candidate):
                        repaired = candidate
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            if repaired is not None:
                diagnostics.append(Diagnostic("MOJIBAKE_REPAIRED", "Explicit reversible CP1252/UTF-8 repair", Severity.WARNING, "normalize", details={"before_length": len(text), "after_length": len(repaired), "operations": 1, "block_locator": "text:0", "evidence": "expected_sha256"}))
                text = repaired
            else:
                diagnostics.append(Diagnostic("SUSPECT_ENCODING", "Possible mojibake or mixed encoding; review required", Severity.WARNING, "decode"))
        count = text.count("\r")
        before_length = len(text)
        if count:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            diagnostics.append(Diagnostic("NEWLINES_NORMALIZED", "CRLF and CR normalized to LF", Severity.INFO, "normalize", details={"count": count, "before_length": before_length, "after_length": len(text), "block_locator": "text:0"}))
        record = source.record
        if record.document_id is None:
            return failure("DOCUMENT_ID_REQUIRED", "Source requires a document ID")
        locator = "text:0"
        provenance = Provenance(record.source_id, record.source_revision, locator, extractor=self.name, extractor_version=self.version)
        blocks = (Block(stable_block_id(record.document_id, locator), "text", text, (provenance,), locator=locator),)
        digest = derived_digest(blocks)
        config = canonical_sha256({"regional_codec": self.regional_codec, "max_bytes": self.max_bytes, "repair_mojibake": self.repair_mojibake, "repair_expected_sha256": self.repair_expected_sha256})
        revision_id = "r-" + canonical_sha256({"project": record.project_id, "source_id": record.source_id, "source": record.source_sha256, "source_revision": record.source_revision, "document": record.document_id, "extractor": self.name, "version": self.version, "config": config, "derived": digest})
        revision = DocumentRevision(document_id=record.document_id, revision_id=revision_id, source_id=record.source_id, source_revision=record.source_revision, source_sha256=record.source_sha256, derived_sha256=digest, extractor_name=self.name, extractor_version=self.version, ir_schema_version="1.1", config_sha256=config)
        document = Document(record.project_id, revision, blocks, tuple(diagnostics), partial=incomplete)
        return ExtractionResult(ExtractionState.PARTIAL if incomplete else ExtractionState.COMPLETE, document, tuple(diagnostics))
