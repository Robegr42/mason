"""Registro explícito de capacidades; no carga dependencias opcionales."""
from dataclasses import dataclass
from typing import Protocol
from mason.contracts.validation import require_token
from .document import Diagnostic, ExtractionResult, ExtractionState, Source, fail


class Extractor(Protocol):
    name: str
    version: str
    formats: tuple[str, ...]
    def available(self) -> bool: ...
    def extract(self, source: Source) -> ExtractionResult: ...


@dataclass(frozen=True, slots=True)
class FakeExtractor:
    name: str
    version: str
    formats: tuple[str, ...]
    result: ExtractionResult
    is_available: bool = True
    def available(self) -> bool:
        return self.is_available
    def extract(self, source: Source) -> ExtractionResult:
        return self.result


class ExtractorRegistry:
    def __init__(self):
        self._extractors: dict[str, Extractor] = {}
    def register(self, extractor: Extractor) -> None:
        require_token(extractor.name, "name")
        require_token(extractor.version, "version")
        if type(extractor.formats) is not tuple or not extractor.formats:
            fail("INVALID_EXTRACTOR", "formats must be a nonempty tuple")
        for fmt in extractor.formats:
            require_token(fmt, "format")
        if extractor.name in self._extractors:
            fail("DUPLICATE_EXTRACTOR", "extractor already registered")
        self._extractors[extractor.name] = extractor
    def extract(self, name: str, fmt: str, source: Source) -> ExtractionResult:
        extractor = self._extractors.get(name)
        if extractor is None or fmt not in extractor.formats:
            return ExtractionResult(ExtractionState.FAILED, diagnostics=(Diagnostic("EXTRACTOR_UNAVAILABLE", "No extractor for this format"),))
        if not extractor.available():
            return ExtractionResult(ExtractionState.FAILED, diagnostics=(Diagnostic("DEPENDENCY_MISSING", "Extractor dependency is unavailable"),))
        result = extractor.extract(source)
        if not isinstance(result, ExtractionResult):
            fail("INVALID_RESULT", "extractor returned an invalid result")
        if result.document is not None:
            rev = result.document.revision
            record = source.record
            if (rev.extractor_name, rev.extractor_version) != (extractor.name, extractor.version):
                fail("INVALID_RESULT", "extractor identity differs from revision")
            if (result.document.project_id, rev.source_id, rev.source_revision, rev.document_id, rev.source_sha256) != (record.project_id, record.source_id, record.source_revision, record.document_id, record.source_sha256):
                fail("SOURCE_HASH_MISMATCH", "extractor result does not match source")
        return result
