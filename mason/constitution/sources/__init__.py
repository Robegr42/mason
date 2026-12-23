"""Puente documental local; no proporciona extracción de formatos complejos."""
from .bridge import Block, CuratedDocument, DocumentReader, Inventory, SourceError, ingest_text, inventory, register, verify_span, commit_span

__all__ = ["Block", "CuratedDocument", "DocumentReader", "Inventory", "SourceError", "ingest_text", "inventory", "register", "verify_span", "commit_span"]
