"""Contratos documentales ligeros, sin extractores de producción."""
from .document import (Block, Diagnostic, Document, ExtractionResult, ExtractionState,
                       Provenance, Severity, Source, derived_digest, stable_block_id)
from .registry import Extractor, ExtractorRegistry, FakeExtractor
from .evidence import resolve_span

__all__ = ["Block", "Diagnostic", "Document", "ExtractionResult", "ExtractionState",
           "Provenance", "Severity", "Source", "derived_digest", "stable_block_id", "Extractor",
           "ExtractorRegistry", "FakeExtractor", "resolve_span"]
