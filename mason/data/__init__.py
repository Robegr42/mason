"""Contratos documentales y extracción TXT local ligeros."""
from .document import (Block, Diagnostic, Document, ExtractionResult, ExtractionState,
                       Provenance, Severity, Source, derived_digest, stable_block_id)
from .registry import Extractor, ExtractorRegistry, FakeExtractor
from .evidence import resolve_span

__all__ = ["Block", "Diagnostic", "Document", "ExtractionResult", "ExtractionState",
           "Provenance", "Severity", "Source", "derived_digest", "stable_block_id", "Extractor",
           "ExtractorRegistry", "FakeExtractor", "resolve_span"]

from .ingestion import InventoryRequest, InventoryEntry, DispatchResult, inventory, dispatch

__all__ += ["InventoryRequest", "InventoryEntry", "DispatchResult", "inventory", "dispatch"]

from .extractors import PlaintextExtractor
__all__.append("PlaintextExtractor")
