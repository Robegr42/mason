"""Extractores documentales locales."""
from .markdown import MarkdownExtractor
from .plaintext import PlaintextExtractor

__all__ = ["MarkdownExtractor", "PlaintextExtractor"]
