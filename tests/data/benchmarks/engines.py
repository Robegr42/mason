"""Paired options, shared across formats unless explicitly specified."""
from mason.data import (DocxExtractor, EpubExtractor, HtmlExtractor, MarkdownExtractor,
                        OdtExtractor, PdfExtractor, PlaintextExtractor, RecordsExtractor,
                        XhtmlExtractor, XmlExtractor)

FORMATS = {"txt": PlaintextExtractor, "md": MarkdownExtractor, "html": HtmlExtractor,
           "xhtml": XhtmlExtractor, "epub": EpubExtractor, "docx": DocxExtractor,
           "odt": OdtExtractor}
POLICIES = {
    "layout": {"layout": True},
    "structure": {"layout": True, "structure": True, "elements": True,
                  "character_diagnostics": True, "character_recovery": True},
}


def engine(fmt, policy):
    if fmt == "pdf":
        return PdfExtractor(**POLICIES[policy])
    if fmt == "xml":
        return XmlExtractor(fields=(("body", ("book", "body")),), root="catalog")
    if fmt in ("json", "jsonl", "csv", "tsv"):
        return RecordsExtractor(format=fmt, fields=("body",))
    return FORMATS[fmt]()


def comparisons():
    from mason.data.extractors.pdf_backends import BACKENDS, backend_version
    return {b: {**POLICIES["structure"], "fallback_backends": (b,), "compare_pages": True}
            for b in BACKENDS if backend_version(b)}
