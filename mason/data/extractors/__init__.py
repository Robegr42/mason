"""Extractores documentales locales."""
from .html import HtmlExtractor, XhtmlExtractor
from .epub import EpubExtractor
from .docx import DocxExtractor
from .odt import OdtExtractor
from .pdf import PdfExtractor
from .xml import Fb2Extractor, XmlExtractor
from .records import RecordsExtractor
from .markdown import MarkdownExtractor
from .plaintext import PlaintextExtractor

__all__ = ["DocxExtractor", "EpubExtractor", "Fb2Extractor", "HtmlExtractor",
           "MarkdownExtractor", "OdtExtractor", "PdfExtractor",
           "PlaintextExtractor", "RecordsExtractor", "XhtmlExtractor",
           "XmlExtractor"]
