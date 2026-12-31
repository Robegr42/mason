"""Configuración acotada y YAML seguro para el recorrido TXT local.

La configuración declara rutas, límites y vistas; nunca concede permisos que
no estén en ``SourceRecord``. Rechaza claves duplicadas, anclas/alias YAML,
tags arbitrarios, campos desconocidos, red, OCR y rutas fuera de la raíz
autorizada.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import re
from typing import Mapping

from mason.contracts import ContractError, canonical_sha256
from mason.contracts.validation import (
    require_hash,
    require_id,
    require_optional_hash,
    require_token,
)
from mason.data.splits import SplitPolicy
from mason.data.similarity import SimilarityPolicy
from mason.data.privacy import PrivacyPolicy, Review
from mason.data.quality.profiles import (LanguagePolicy, QualityPolicy,
                                         TechnicalThreshold)

CONFIG_SCHEMA_VERSION = "1.1"
MAX_CONFIG_BYTES = 1024 * 1024
MAX_CONFIG_DEPTH = 24
MAX_CONFIG_NODES = 5000


def _error(code: str, message: str, field: str | None = None) -> None:
    raise ContractError(code, message, field=field)


_FORBIDDEN_OCR_TOKENS = {
    "ocr", "vision", "tesseract", "pytesseract", "easyocr",
    "paddleocr", "ocrmypdf", "trocr", "doctr", "recognition",
    "recognizer",
}


def _has_forbidden_ocr_token(text: str) -> bool:
    tokens = {part for part in re.split(r"[^a-z0-9]+", text.lower()) if part}
    return bool(tokens & _FORBIDDEN_OCR_TOKENS)


def _scan_tree(value: object, depth: int = 0, counter: list[int] | None = None) -> None:
    if counter is None:
        counter = [0]
    counter[0] += 1
    if counter[0] > MAX_CONFIG_NODES or depth > MAX_CONFIG_DEPTH:
        _error("CONFIG_INVALID", "configuration is too large or deeply nested")
    if isinstance(value, Mapping):
        for key, item in value.items():
            if type(key) is not str:
                _error("CONFIG_INVALID", "configuration keys must be strings")
            if _has_forbidden_ocr_token(key):
                _error("OCR_FORBIDDEN", "OCR or vision configuration is forbidden", key)
            _scan_tree(item, depth + 1, counter)
    elif type(value) is list:
        for item in value:
            _scan_tree(item, depth + 1, counter)
    elif type(value) is str:
        if _has_forbidden_ocr_token(value):
            _error("OCR_FORBIDDEN", "OCR or vision mode is forbidden")


def _mapping(value: object, field: str) -> dict:
    if type(value) is not dict:
        _error("CONFIG_INVALID", "expected a mapping", field)
    return value


def _fields(data: dict, allowed: set[str], field: str, required: set[str] = frozenset()) -> None:
    missing = sorted(set(required) - data.keys())
    extra = sorted(data.keys() - allowed)
    if missing:
        _error("CONFIG_INVALID", f"missing fields: {', '.join(missing)}", field)
    if extra:
        _error("CONFIG_INVALID", f"unknown fields: {', '.join(extra)}", field)


def _str(value: object, field: str) -> str:
    if type(value) is not str or not value.strip():
        _error("CONFIG_INVALID", "expected a nonempty string", field)
    return value


def _bool(value: object, field: str) -> bool:
    if type(value) is not bool:
        _error("CONFIG_INVALID", "expected a boolean", field)
    return value


def _positive_int(value: object, field: str) -> int:
    if type(value) is not int or value < 1:
        _error("CONFIG_INVALID", "expected a positive integer", field)
    return value


def _patterns(value: object, field: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    if type(value) is not list or (not value and not allow_empty):
        _error("CONFIG_INVALID", "expected a nonempty list of patterns", field)
    result = []
    for index, item in enumerate(value):
        if type(item) is not str or not item:
            _error("CONFIG_INVALID", "patterns must be nonempty strings", f"{field}[{index}]")
        result.append(item)
    return tuple(result)


def _resolve_path(value: object, field: str, base_dir: Path, root: Path) -> Path:
    text = _str(value, field)
    if "\x00" in text:
        _error("CONFIG_INVALID", "path contains NUL", field)
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        _error("CONFIG_INVALID", f"cannot resolve path: {exc}", field)
    if not resolved.is_relative_to(root):
        _error("CONFIG_INVALID", "path escapes authorized root", field)
    return resolved


@dataclass(frozen=True, slots=True)
class ProjectConfig:
    id: str
    profile: str
    storage_root: Path


@dataclass(frozen=True, slots=True)
class KnowledgeSourceConfig:
    type: str
    path: Path
    include: tuple[str, ...]
    exclude: tuple[str, ...]


ALLOWED_EXTRACTION_FORMATS = (
    "csv", "docx", "epub", "fb2", "html", "json", "jsonl",
    "markdown", "odt", "pdf", "tsv", "txt", "xhtml", "xml",
)
RECORD_FORMATS = ("csv", "json", "jsonl", "tsv")
_XML_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
_XML_QNAME_PATTERN = re.compile(
    r"^(?:[A-Za-z_][A-Za-z0-9_.-]{0,127}:)?[A-Za-z_][A-Za-z0-9_.-]{0,127}$"
)


@dataclass(frozen=True, slots=True)
class MarkdownExtractionConfig:
    table_profile: str = "gfm"
    frontmatter: str = "yaml"
    max_nodes: int = 100_000
    max_depth: int = 32
    max_output_chars: int = 16 * 1024 * 1024
    max_frontmatter_bytes: int = 64 * 1024
    max_link_chars: int = 4096

    def __post_init__(self) -> None:
        if self.table_profile != "gfm":
            _error("CONFIG_INVALID", "only gfm table profile is supported",
                   "markdown.table_profile")
        if self.frontmatter not in {"yaml", "none"}:
            _error("CONFIG_INVALID", "frontmatter must be yaml or none",
                   "markdown.frontmatter")
        for name in ("max_nodes", "max_depth", "max_output_chars",
                     "max_frontmatter_bytes", "max_link_chars"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                _error("CONFIG_INVALID", f"{name} must be a positive integer",
                       f"markdown.{name}")


@dataclass(frozen=True, slots=True)
class HtmlExtractionConfig:
    profile: str = "document"
    max_nodes: int = 100_000
    max_depth: int = 64
    max_attributes: int = 64
    max_attribute_chars: int = 4096
    max_entities: int = 100_000
    max_output_chars: int = 16 * 1024 * 1024
    max_link_chars: int = 4096

    def __post_init__(self) -> None:
        if self.profile not in {"document", "article"}:
            _error("CONFIG_INVALID", "profile must be document or article",
                   "html.profile")
        for name in ("max_nodes", "max_depth", "max_attributes",
                     "max_attribute_chars", "max_entities",
                     "max_output_chars", "max_link_chars"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                _error("CONFIG_INVALID", f"{name} must be a positive integer",
                       f"html.{name}")


@dataclass(frozen=True, slots=True)
class RecordsExtractionConfig:
    fields: tuple[str, ...] = ()
    encoding: str = "utf-8"
    null_values: tuple[str, ...] = ("",)
    delimiter: str | None = None
    header: bool = True
    max_records: int = 100_000
    max_output_chars: int = 16 * 1024 * 1024
    max_field_chars: int = 1024 * 1024

    def __post_init__(self) -> None:
        if type(self.fields) is not tuple:
            _error("CONFIG_INVALID", "records.fields must be a tuple", "records.fields")
        seen = set()
        for index, field in enumerate(self.fields):
            if (type(field) is not str or not field or len(field) > 256
                    or any(ord(ch) < 32 or ord(ch) == 127 for ch in field)
                    or field in seen):
                _error("CONFIG_INVALID",
                       "records fields must be unique nonempty strings without controls",
                       f"records.fields[{index}]")
            seen.add(field)
        if self.encoding not in {"utf-8", "utf-8-sig"}:
            _error("CONFIG_INVALID", "records.encoding must be utf-8 or utf-8-sig",
                   "records.encoding")
        if type(self.null_values) is not tuple or any(
                type(item) is not str or any(ord(ch) < 32 or ord(ch) == 127 for ch in item)
                for item in self.null_values):
            _error("CONFIG_INVALID", "records.null_values must be a tuple of strings",
                   "records.null_values")
        if self.delimiter is not None:
            if (type(self.delimiter) is not str or len(self.delimiter) != 1
                    or self.delimiter in "\r\n\""
                    or (ord(self.delimiter) < 32 and self.delimiter != "\t")):
                _error("CONFIG_INVALID", "records delimiter must be a single safe character",
                       "records.delimiter")
        if type(self.header) is not bool or self.header is not True:
            _error("CONFIG_INVALID", "only headered CSV/TSV is supported",
                   "records.header")
        for name in ("max_records", "max_output_chars", "max_field_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                _error("CONFIG_INVALID", f"{name} must be a positive integer",
                       f"records.{name}")


@dataclass(frozen=True, slots=True)
class XmlFieldConfig:
    name: str
    path: tuple[str, ...]
    include_descendants: bool = False

    def __post_init__(self) -> None:
        if type(self.name) is not str or not _XML_NAME_PATTERN.fullmatch(self.name):
            _error("CONFIG_INVALID", "xml field name is invalid", "xml.fields[].name")
        if (type(self.path) is not tuple or not self.path
                or any(type(part) is not str or not _XML_QNAME_PATTERN.fullmatch(part)
                       for part in self.path)):
            _error("CONFIG_INVALID",
                   "xml field path must be slash-separated qualified names",
                   "xml.fields[].path")
        if type(self.include_descendants) is not bool:
            _error("CONFIG_INVALID", "include_descendants must be boolean",
                   "xml.fields[].include_descendants")


@dataclass(frozen=True, slots=True)
class XmlExtractionConfig:
    profile: str = "fields-2"
    root: str | None = None
    fields: tuple[XmlFieldConfig, ...] = ()
    max_nodes: int = 100_000
    max_depth: int = 64
    max_output_chars: int = 16 * 1024 * 1024
    namespaces: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.profile not in {"fields-1", "fields-2"}:
            _error("CONFIG_INVALID", "unsupported XML field profile",
                   "xml.profile")
        if self.root is not None and (type(self.root) is not str
                                      or not _XML_QNAME_PATTERN.fullmatch(self.root)):
            _error("CONFIG_INVALID", "xml.root must be a qualified name",
                   "xml.root")
        if type(self.fields) is not tuple or any(
                not isinstance(item, XmlFieldConfig) for item in self.fields):
            _error("CONFIG_INVALID", "xml.fields must be a tuple of field rules",
                   "xml.fields")
        names = [item.name for item in self.fields]
        if len(names) != len(set(names)):
            _error("CONFIG_INVALID", "xml field names must be unique", "xml.fields")
        if (type(self.namespaces) is not tuple or any(
                type(item) is not tuple or len(item) != 2
                or type(item[0]) is not str or not _XML_NAME_PATTERN.fullmatch(item[0])
                or type(item[1]) is not str or not item[1]
                or len(item[1]) > 1024 or any(char.isspace() or ord(char) < 32
                                               for char in item[1])
                for item in self.namespaces)):
            _error("CONFIG_INVALID", "invalid XML namespace mapping", "xml.namespaces")
        prefixes = [prefix for prefix, _uri in self.namespaces]
        if len(prefixes) != len(set(prefixes)):
            _error("CONFIG_INVALID", "duplicate XML namespace prefix", "xml.namespaces")
        if self.profile == "fields-1":
            if self.namespaces or (self.root is not None and ":" in self.root) or any(
                    item.include_descendants or any(":" in part for part in item.path)
                    for item in self.fields):
                _error("CONFIG_INVALID", "fields-1 accepts local names only",
                       "xml")
        else:
            used = ([self.root] if self.root is not None else []) + [
                part for item in self.fields for part in item.path
            ]
            if any(":" in part and part.split(":", 1)[0] not in prefixes
                   for part in used):
                _error("CONFIG_INVALID", "unbound XML namespace prefix", "xml")
        for name in ("max_nodes", "max_depth", "max_output_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                _error("CONFIG_INVALID", f"{name} must be a positive integer",
                       f"xml.{name}")


@dataclass(frozen=True, slots=True)
class PdfExtractionConfig:
    max_pages: int = 1000
    max_stream_bytes: int = 16 * 1024 * 1024
    max_output_chars: int = 16 * 1024 * 1024
    fallback_backends: tuple[str, ...] = ()
    compare_pages: bool = False
    max_fallback_pages: int = 25
    character_diagnostics: bool = False
    character_recovery: bool = False
    repair: bool = False
    layout: bool = False
    structure: bool = False
    elements: bool = False

    def __post_init__(self) -> None:
        if (type(self.fallback_backends) is not tuple
                or len(set(self.fallback_backends)) != len(self.fallback_backends)
                or any(name not in ("pypdfium2", "pdfminer.six")
                       for name in self.fallback_backends)
                or type(self.compare_pages) is not bool
                or type(self.character_diagnostics) is not bool
                or type(self.character_recovery) is not bool
                or type(self.repair) is not bool
                or type(self.layout) is not bool
                or type(self.structure) is not bool
                or type(self.elements) is not bool
                or (self.compare_pages and not self.fallback_backends)):
            _error("CONFIG_INVALID", "invalid PDF fallback settings", "pdf")
        if self.character_recovery and not self.character_diagnostics:
            _error("CONFIG_INVALID",
                   "pdf character_recovery requires character_diagnostics",
                   "pdf.character_recovery")
        if self.structure and not self.layout:
            _error("CONFIG_INVALID", "pdf structure requires layout",
                   "pdf.structure")
        if self.elements and not self.layout:
            _error("CONFIG_INVALID", "pdf elements requires layout",
                   "pdf.elements")
        if type(self.max_fallback_pages) is not int or self.max_fallback_pages < 1:
            _error("CONFIG_INVALID", "max_fallback_pages must be positive",
                   "pdf.max_fallback_pages")
        for name in ("max_pages", "max_stream_bytes", "max_output_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                _error("CONFIG_INVALID", f"{name} must be a positive integer",
                       f"pdf.{name}")


@dataclass(frozen=True, slots=True)
class IngestionConfig:
    max_file_bytes: int = 32 * 1024 * 1024
    max_total_bytes: int = 256 * 1024 * 1024
    max_zip_entries: int = 1000
    max_zip_compressed: int = 32 * 1024 * 1024
    max_zip_uncompressed: int = 64 * 1024 * 1024
    max_zip_ratio: int = 100
    max_xml_bytes: int = 8 * 1024 * 1024
    max_xml_depth: int = 64


@dataclass(frozen=True, slots=True)
class ExtractionConfig:
    regional_codec: str | None = None
    max_bytes: int = 16 * 1024 * 1024
    repair_mojibake: bool = False
    repair_expected_sha256: str | None = None
    allow_partial_documents: bool = False
    formats: tuple[str, ...] = ("txt",)
    markdown: MarkdownExtractionConfig = MarkdownExtractionConfig()
    html: HtmlExtractionConfig = HtmlExtractionConfig()
    records: RecordsExtractionConfig = RecordsExtractionConfig()
    xml: XmlExtractionConfig = XmlExtractionConfig()
    pdf: PdfExtractionConfig = PdfExtractionConfig()

    def __post_init__(self) -> None:
        if (type(self.formats) is not tuple or not self.formats
                or any(item not in ALLOWED_EXTRACTION_FORMATS
                       for item in self.formats)
                or len(set(self.formats)) != len(self.formats)
                or tuple(sorted(self.formats)) != self.formats):
            _error("CONFIG_INVALID",
                   "formats must be a sorted unique subset of "
                   + "/".join(ALLOWED_EXTRACTION_FORMATS),
                   "formats")
        if not isinstance(self.markdown, MarkdownExtractionConfig):
            _error("CONFIG_INVALID", "expected MarkdownExtractionConfig",
                   "markdown")
        if "markdown" not in self.formats and self.markdown != MarkdownExtractionConfig():
            _error("CONFIG_INVALID", "markdown options require markdown format",
                   "markdown")
        if not isinstance(self.html, HtmlExtractionConfig):
            _error("CONFIG_INVALID", "expected HtmlExtractionConfig", "html")
        if not ({"html", "xhtml", "epub"} & set(self.formats)) and self.html != HtmlExtractionConfig():
            _error("CONFIG_INVALID", "html options require html, xhtml or epub format",
                   "html")
        if not isinstance(self.records, RecordsExtractionConfig):
            _error("CONFIG_INVALID", "expected RecordsExtractionConfig", "records")
        if set(self.formats) & set(RECORD_FORMATS):
            if not self.records.fields:
                _error("CONFIG_INVALID", "records format requires explicit records.fields",
                       "records.fields")
        elif self.records != RecordsExtractionConfig():
            _error("CONFIG_INVALID",
                   "records options require json, jsonl, csv or tsv format",
                   "records")
        if not isinstance(self.xml, XmlExtractionConfig):
            _error("CONFIG_INVALID", "expected XmlExtractionConfig", "xml")
        if "xml" in self.formats:
            if not self.xml.fields:
                _error("CONFIG_INVALID", "xml format requires explicit xml.fields",
                       "xml.fields")
        elif self.xml != XmlExtractionConfig():
            if "fb2" not in self.formats:
                _error("CONFIG_INVALID", "xml options require xml or fb2 format",
                       "xml")
            if self.xml.fields or self.xml.root is not None:
                _error("CONFIG_INVALID",
                       "xml fields and root require xml format", "xml")
        if not isinstance(self.pdf, PdfExtractionConfig):
            _error("CONFIG_INVALID", "expected PdfExtractionConfig", "pdf")
        if "pdf" not in self.formats and self.pdf != PdfExtractionConfig():
            _error("CONFIG_INVALID", "pdf options require pdf format", "pdf")


@dataclass(frozen=True, slots=True)
class PermissionsPolicy:
    default: str = "review_required"
    allow_remote_processing: bool = False
    license_policy: str = "review_unknown"


@dataclass(frozen=True, slots=True)
class OutputConfig:
    format: str = "jsonl"
    text_format: str = "plain"
    compression: str = "gzip"
    include_metadata: bool = True
    max_record_bytes: int = 32 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ViewsConfig:
    document_ir_enabled: bool = True
    training_corpus_enabled: bool = False
    training_output: OutputConfig = OutputConfig()
    knowledge_enabled: bool = False
    constitutional_sources_enabled: bool = False

    @property
    def purposes(self) -> tuple[str, ...]:
        enabled = (("knowledge", self.knowledge_enabled),
                   ("constitutional_sources", self.constitutional_sources_enabled))
        if any(type(flag) is not bool for _, flag in enabled):
            _error("CONFIG_INVALID", "Expected explicit view flags")
        return tuple(name for name, flag in enabled if flag)


@dataclass(frozen=True, slots=True)
class ExecutionConfig:
    workers: int = 0
    segment_records: int = 128
    timeout_seconds: int = 120
    memory_mib: int = 1024
    file_mib: int = 256
    handles: int = 128
    segment_bytes: int | None = None

    def __post_init__(self):
        limits = {"workers": (0, 8), "segment_records": (1, 100000),
                  "timeout_seconds": (1, 86400), "memory_mib": (128, 65536),
                  "file_mib": (1, 65536), "handles": (32, 4096)}
        if self.segment_bytes is not None:
            limits["segment_bytes"] = (1, 2**63 - 1)
        for key, (low, high) in limits.items():
            value = getattr(self, key)
            if type(value) is not int or not low <= value <= high:
                _error("CONFIG_INVALID", "Invalid execution limit", key)

    @classmethod
    def parse(cls, data):
        from dataclasses import fields
        _fields(_mapping(data, "execution"), {f.name for f in fields(cls)}, "execution")
        return cls(**data)


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    schema_version: str
    authorized_root: Path
    project: ProjectConfig
    knowledge_source: KnowledgeSourceConfig
    ingestion: IngestionConfig
    extraction: ExtractionConfig
    permissions: PermissionsPolicy
    views: ViewsConfig
    output_root: Path
    quality: QualityPolicy | None = None
    privacy: PrivacyPolicy | None = None
    checkpoints: bool = False
    identity_index: bool = False
    split_policy: SplitPolicy | None = None
    execution: ExecutionConfig | None = None
    similarity: SimilarityPolicy | None = None

    def __post_init__(self):
        if self.similarity is not None:
            if not isinstance(self.similarity, SimilarityPolicy):
                _error("CONFIG_INVALID", "Expected a similarity policy")
            if self.similarity.compare_catalog and not (self.split_policy and self.split_policy.catalog_sha256):
                _error("CONFIG_INVALID", "Approximate exclusions require a protected catalog")

    @property
    def group_policy(self):
        # Additional views always need group lineage, even without training.
        grouped = self.views.purposes or (self.similarity and self.similarity.mode == "group")
        return self.split_policy or (SplitPolicy() if grouped else None)

    def _relative(self, path: Path) -> str:
        return path.relative_to(self.authorized_root).as_posix()

    def effective_dict(self) -> dict[str, object]:
        extraction: dict[str, object] = {
            "regional_codec": self.extraction.regional_codec,
            "max_bytes": self.extraction.max_bytes,
            "repair_mojibake": self.extraction.repair_mojibake,
            "repair_expected_sha256": self.extraction.repair_expected_sha256,
            "allow_partial_documents": self.extraction.allow_partial_documents,
        }
        # Los campos nuevos solo aparecen cuando difieren del perfil TXT
        # histórico, para no cambiar el digest de configuraciones 1.0/1.1 TXT.
        if self.extraction.formats != ("txt",):
            extraction["formats"] = list(self.extraction.formats)
        if "markdown" in self.extraction.formats:
            md = self.extraction.markdown
            extraction["markdown"] = {
                "table_profile": md.table_profile,
                "frontmatter": md.frontmatter,
                "max_nodes": md.max_nodes,
                "max_depth": md.max_depth,
                "max_output_chars": md.max_output_chars,
                "max_frontmatter_bytes": md.max_frontmatter_bytes,
                "max_link_chars": md.max_link_chars,
            }
        if {"html", "xhtml", "epub"} & set(self.extraction.formats):
            hp = self.extraction.html
            extraction["html"] = {
                "profile": hp.profile,
                "max_nodes": hp.max_nodes,
                "max_depth": hp.max_depth,
                "max_attributes": hp.max_attributes,
                "max_attribute_chars": hp.max_attribute_chars,
                "max_entities": hp.max_entities,
                "max_output_chars": hp.max_output_chars,
                "max_link_chars": hp.max_link_chars,
            }
        if set(self.extraction.formats) & set(RECORD_FORMATS):
            rp = self.extraction.records
            extraction["records"] = {
                "fields": list(rp.fields),
                "encoding": rp.encoding,
                "null_values": list(rp.null_values),
                "delimiter": rp.delimiter,
                "header": rp.header,
                "max_records": rp.max_records,
                "max_output_chars": rp.max_output_chars,
                "max_field_chars": rp.max_field_chars,
            }
        if {"xml", "fb2"} & set(self.extraction.formats):
            xp = self.extraction.xml
            xml_effective = {
                "profile": xp.profile if "xml" in self.extraction.formats else "fields-1",
                "root": xp.root,
                "fields": [{"name": item.name, "path": "/".join(item.path)}
                           for item in xp.fields],
                "max_nodes": xp.max_nodes,
                "max_depth": xp.max_depth,
                "max_output_chars": xp.max_output_chars,
            }
            if "xml" in self.extraction.formats and xp.profile == "fields-2":
                xml_effective["namespaces"] = dict(xp.namespaces)
                xml_effective["fields"] = [
                    {"name": item.name, "path": "/".join(item.path),
                     "include_descendants": item.include_descendants}
                    for item in xp.fields
                ]
            extraction["xml"] = xml_effective
        if "pdf" in self.extraction.formats:
            pp = self.extraction.pdf
            extraction["pdf"] = {
                "max_pages": pp.max_pages,
                "max_stream_bytes": pp.max_stream_bytes,
                "max_output_chars": pp.max_output_chars,
            }
            if pp.fallback_backends:
                extraction["pdf"]["fallback_backends"] = list(pp.fallback_backends)
                extraction["pdf"]["compare_pages"] = pp.compare_pages
                extraction["pdf"]["max_fallback_pages"] = pp.max_fallback_pages
            if pp.character_diagnostics:
                extraction["pdf"]["character_diagnostics"] = True
            if pp.character_recovery:
                extraction["pdf"]["character_recovery"] = True
            if pp.repair:
                extraction["pdf"]["repair"] = True
            if pp.layout:
                extraction["pdf"]["layout"] = True
            if pp.structure:
                extraction["pdf"]["structure"] = True
            if pp.elements:
                extraction["pdf"]["elements"] = True
        result = {
            "schema_version": self.schema_version,
            "project": {
                "id": self.project.id,
                "profile": self.project.profile,
                "storage_root": self._relative(self.project.storage_root),
            },
            "knowledge_source": {
                "type": self.knowledge_source.type,
                "path": self._relative(self.knowledge_source.path),
                "include": list(self.knowledge_source.include),
                "exclude": list(self.knowledge_source.exclude),
            },
            "data_curation": {
                "ingestion": {
                    "max_file_bytes": self.ingestion.max_file_bytes,
                    "max_total_bytes": self.ingestion.max_total_bytes,
                    "max_zip_entries": self.ingestion.max_zip_entries,
                    "max_zip_compressed": self.ingestion.max_zip_compressed,
                    "max_zip_uncompressed": self.ingestion.max_zip_uncompressed,
                    "max_zip_ratio": self.ingestion.max_zip_ratio,
                    "max_xml_bytes": self.ingestion.max_xml_bytes,
                    "max_xml_depth": self.ingestion.max_xml_depth,
                },
                "extraction": extraction,
                "permissions": {
                    "default": self.permissions.default,
                    "allow_remote_processing": self.permissions.allow_remote_processing,
                    "license_policy": self.permissions.license_policy,
                },
                "views": {
                    "document_ir": {"enabled": self.views.document_ir_enabled},
                    "training_corpus": {
                        "enabled": self.views.training_corpus_enabled,
                        "output": {
                            "format": self.views.training_output.format,
                            "text_format": self.views.training_output.text_format,
                            "compression": self.views.training_output.compression,
                            "include_metadata": self.views.training_output.include_metadata,
                            "max_record_bytes": self.views.training_output.max_record_bytes,
                        },
                    },
                },
                "output_root": self._relative(self.output_root),
            },
        }
        for purpose in self.views.purposes:
            result["data_curation"]["views"][purpose] = {"enabled": True}
        if self.similarity:
            result["data_curation"]["similarity"] = {
                "policy": self.similarity.digest, "parameters": asdict(self.similarity)}
        if self.execution:
            execution = asdict(self.execution)
            if self.execution.segment_bytes is None:
                del execution["segment_bytes"]
            result["data_curation"]["execution"] = execution
        if self.split_policy:
            result["data_curation"]["split_policy"] = self.split_policy.to_dict()
        if self.identity_index:
            result["data_curation"]["identity_index"] = True
        if self.checkpoints:
            result["data_curation"]["checkpoints"] = True
        if self.privacy is not None:
            result["data_curation"]["privacy"] = self.privacy.effective_dict()
        if self.quality is not None:
            result["data_curation"]["quality"] = self.quality.effective_dict(
                self._relative)
        return result

    @property
    def effective_sha256(self) -> str:
        return canonical_sha256(self.effective_dict())


def _parse_ingestion(value: object) -> IngestionConfig:
    data = _mapping(value, "data_curation.ingestion")
    allowed = {
        "recursive", "detect_content_type", "network_access", "symlinks",
        "max_file_bytes", "max_total_bytes", "max_zip_entries",
        "max_zip_compressed", "max_zip_uncompressed", "max_zip_ratio",
        "max_xml_bytes", "max_xml_depth",
    }
    _fields(data, allowed, "data_curation.ingestion")
    if "recursive" in data and _bool(data["recursive"], "recursive") is not True:
        _error("CONFIG_INVALID", "only recursive inventory is supported", "recursive")
    if "detect_content_type" in data and _bool(data["detect_content_type"], "detect_content_type") is not True:
        _error("CONFIG_INVALID", "content detection is required", "detect_content_type")
    if "network_access" in data and _bool(data["network_access"], "network_access") is not False:
        _error("CONFIG_INVALID", "network access is forbidden", "network_access")
    if "symlinks" in data and _str(data["symlinks"], "symlinks") != "reject":
        _error("CONFIG_INVALID", "only symlink rejection is supported", "symlinks")
    defaults = IngestionConfig()
    values = {}
    for name in ("max_file_bytes", "max_total_bytes", "max_zip_entries",
                 "max_zip_compressed", "max_zip_uncompressed", "max_zip_ratio",
                 "max_xml_bytes", "max_xml_depth"):
        values[name] = _positive_int(data[name], name) if name in data else getattr(defaults, name)
    return IngestionConfig(**values)


def _parse_extraction(value: object) -> ExtractionConfig:
    data = _mapping(value, "data_curation.extraction")
    _fields(data, {
        "regional_codec", "max_bytes", "repair_mojibake",
        "repair_expected_sha256", "allow_partial_documents",
        "formats", "markdown", "html", "records", "xml", "pdf",
    }, "data_curation.extraction")
    regional = data.get("regional_codec")
    if regional is not None and regional != "cp1252":
        _error("CONFIG_INVALID", "unsupported regional_codec", "regional_codec")
    max_bytes = _positive_int(data.get("max_bytes", 16 * 1024 * 1024), "max_bytes")
    repair = _bool(data.get("repair_mojibake", False), "repair_mojibake")
    expected = data.get("repair_expected_sha256")
    if expected is not None:
        require_optional_hash(expected, "repair_expected_sha256")
    if repair and expected is None:
        _error("CONFIG_INVALID", "repair_mojibake requires repair_expected_sha256", "repair_expected_sha256")
    partial = _bool(data.get("allow_partial_documents", False), "allow_partial_documents")
    formats_value = data.get("formats", ["txt"])
    if type(formats_value) is not list or not formats_value:
        _error("CONFIG_INVALID", "formats must be a nonempty list", "formats")
    formats_list = []
    for index, item in enumerate(formats_value):
        if type(item) is not str or item not in ALLOWED_EXTRACTION_FORMATS:
            _error("CONFIG_INVALID", "unsupported extraction format",
                   f"formats[{index}]")
        if item in formats_list:
            _error("CONFIG_INVALID", "duplicate extraction format",
                   f"formats[{index}]")
        formats_list.append(item)
    formats = tuple(sorted(formats_list))
    if "markdown" in data and "markdown" not in formats:
        _error("CONFIG_INVALID", "markdown options require formats to include markdown",
               "markdown")
    markdown = MarkdownExtractionConfig()
    if "markdown" in data:
        md_data = _mapping(data["markdown"], "data_curation.extraction.markdown")
        _fields(md_data, {
            "table_profile", "frontmatter", "max_nodes", "max_depth",
            "max_output_chars", "max_frontmatter_bytes", "max_link_chars",
        }, "data_curation.extraction.markdown")
        defaults = MarkdownExtractionConfig()
        markdown = MarkdownExtractionConfig(
            table_profile=_str(md_data.get("table_profile", defaults.table_profile),
                               "markdown.table_profile"),
            frontmatter=_str(md_data.get("frontmatter", defaults.frontmatter),
                             "markdown.frontmatter"),
            max_nodes=_positive_int(md_data.get("max_nodes", defaults.max_nodes),
                                    "markdown.max_nodes"),
            max_depth=_positive_int(md_data.get("max_depth", defaults.max_depth),
                                    "markdown.max_depth"),
            max_output_chars=_positive_int(
                md_data.get("max_output_chars", defaults.max_output_chars),
                "markdown.max_output_chars"),
            max_frontmatter_bytes=_positive_int(
                md_data.get("max_frontmatter_bytes", defaults.max_frontmatter_bytes),
                "markdown.max_frontmatter_bytes"),
            max_link_chars=_positive_int(
                md_data.get("max_link_chars", defaults.max_link_chars),
                "markdown.max_link_chars"),
        )
    if "html" in data and not ({"html", "xhtml", "epub"} & set(formats)):
        _error("CONFIG_INVALID", "html options require formats to include html, xhtml or epub",
               "html")
    html = HtmlExtractionConfig()
    if "html" in data:
        html_data = _mapping(data["html"], "data_curation.extraction.html")
        _fields(html_data, {
            "profile", "max_nodes", "max_depth", "max_attributes",
            "max_attribute_chars", "max_entities", "max_output_chars",
            "max_link_chars",
        }, "data_curation.extraction.html")
        defaults = HtmlExtractionConfig()
        html = HtmlExtractionConfig(
            profile=_str(html_data.get("profile", defaults.profile),
                         "html.profile"),
            max_nodes=_positive_int(html_data.get("max_nodes", defaults.max_nodes),
                                    "html.max_nodes"),
            max_depth=_positive_int(html_data.get("max_depth", defaults.max_depth),
                                    "html.max_depth"),
            max_attributes=_positive_int(
                html_data.get("max_attributes", defaults.max_attributes),
                "html.max_attributes"),
            max_attribute_chars=_positive_int(
                html_data.get("max_attribute_chars", defaults.max_attribute_chars),
                "html.max_attribute_chars"),
            max_entities=_positive_int(
                html_data.get("max_entities", defaults.max_entities),
                "html.max_entities"),
            max_output_chars=_positive_int(
                html_data.get("max_output_chars", defaults.max_output_chars),
                "html.max_output_chars"),
            max_link_chars=_positive_int(
                html_data.get("max_link_chars", defaults.max_link_chars),
                "html.max_link_chars"),
        )
    records = RecordsExtractionConfig()
    if "records" in data:
        records_data = _mapping(data["records"], "data_curation.extraction.records")
        _fields(records_data, {
            "fields", "encoding", "null_values", "delimiter", "header",
            "max_records", "max_output_chars", "max_field_chars",
        }, "data_curation.extraction.records", required={"fields"})
        raw_fields = records_data["fields"]
        if type(raw_fields) is not list or not raw_fields:
            _error("CONFIG_INVALID", "records.fields must be a nonempty list",
                   "records.fields")
        fields_list = []
        for index, item in enumerate(raw_fields):
            if type(item) is not str:
                _error("CONFIG_INVALID", "records fields must be strings",
                       f"records.fields[{index}]")
            fields_list.append(item)
        raw_nulls = records_data.get("null_values", [""])
        if type(raw_nulls) is not list or any(type(item) is not str for item in raw_nulls):
            _error("CONFIG_INVALID", "records.null_values must be a list of strings",
                   "records.null_values")
        delimiter = records_data.get("delimiter")
        if delimiter is not None and type(delimiter) is not str:
            _error("CONFIG_INVALID", "records.delimiter must be null or a character",
                   "records.delimiter")
        defaults = RecordsExtractionConfig()
        records = RecordsExtractionConfig(
            fields=tuple(fields_list),
            encoding=_str(records_data.get("encoding", defaults.encoding),
                          "records.encoding"),
            null_values=tuple(raw_nulls),
            delimiter=delimiter,
            header=_bool(records_data.get("header", defaults.header), "records.header"),
            max_records=_positive_int(
                records_data.get("max_records", defaults.max_records), "records.max_records"),
            max_output_chars=_positive_int(
                records_data.get("max_output_chars", defaults.max_output_chars),
                "records.max_output_chars"),
            max_field_chars=_positive_int(
                records_data.get("max_field_chars", defaults.max_field_chars),
                "records.max_field_chars"),
        )
    xml = XmlExtractionConfig()
    if "xml" in data:
        xml_data = _mapping(data["xml"], "data_curation.extraction.xml")
        _fields(xml_data, {
            "profile", "root", "fields", "max_nodes", "max_depth",
            "max_output_chars", "namespaces",
        }, "data_curation.extraction.xml")
        defaults = XmlExtractionConfig()
        root_value = xml_data.get("root")
        if root_value is not None and type(root_value) is not str:
            _error("CONFIG_INVALID", "xml.root must be a string or null", "xml.root")
        xml_fields = ()
        if "fields" in xml_data:
            raw_xml_fields = xml_data["fields"]
            if type(raw_xml_fields) is not list or not raw_xml_fields:
                _error("CONFIG_INVALID", "xml.fields must be a nonempty list",
                       "xml.fields")
            parsed_fields = []
            for index, item in enumerate(raw_xml_fields):
                rule = _mapping(item, f"data_curation.extraction.xml.fields[{index}]")
                _fields(rule, {"name", "path", "include_descendants"},
                        f"data_curation.extraction.xml.fields[{index}]",
                        required={"name", "path"})
                name = _str(rule["name"], f"xml.fields[{index}].name")
                path_text = _str(rule["path"], f"xml.fields[{index}].path")
                parts = path_text.split("/")
                if any(not part for part in parts):
                    _error("CONFIG_INVALID", "xml field path has empty segment",
                           f"xml.fields[{index}].path")
                parsed_fields.append(XmlFieldConfig(
                    name, tuple(parts),
                    _bool(rule.get("include_descendants", False),
                          f"xml.fields[{index}].include_descendants")))
            xml_fields = tuple(parsed_fields)
        raw_namespaces = xml_data.get("namespaces", {})
        if type(raw_namespaces) is not dict:
            _error("CONFIG_INVALID", "xml.namespaces must be a mapping",
                   "xml.namespaces")
        xml = XmlExtractionConfig(
            profile=_str(xml_data.get("profile", defaults.profile), "xml.profile"),
            root=root_value,
            fields=xml_fields,
            namespaces=tuple(sorted(raw_namespaces.items())),
            max_nodes=_positive_int(
                xml_data.get("max_nodes", defaults.max_nodes), "xml.max_nodes"),
            max_depth=_positive_int(
                xml_data.get("max_depth", defaults.max_depth), "xml.max_depth"),
            max_output_chars=_positive_int(
                xml_data.get("max_output_chars", defaults.max_output_chars),
                "xml.max_output_chars"),
        )
    if "pdf" in data and "pdf" not in formats:
        _error("CONFIG_INVALID", "pdf options require formats to include pdf",
               "pdf")
    pdf = PdfExtractionConfig()
    if "pdf" in data:
        pdf_data = _mapping(data["pdf"], "data_curation.extraction.pdf")
        _fields(pdf_data, {"max_pages", "max_stream_bytes", "max_output_chars",
                           "fallback_backends", "compare_pages",
                           "max_fallback_pages", "character_diagnostics",
                           "character_recovery", "repair", "layout",
                           "structure", "elements"},
                "data_curation.extraction.pdf")
        defaults = PdfExtractionConfig()
        fallback_value = pdf_data.get("fallback_backends", [])
        if (type(fallback_value) is not list
                or any(type(item) is not str for item in fallback_value)):
            _error("CONFIG_INVALID", "fallback_backends must be a list of names",
                   "pdf.fallback_backends")
        pdf = PdfExtractionConfig(
            max_pages=_positive_int(pdf_data.get("max_pages", defaults.max_pages),
                                    "pdf.max_pages"),
            max_stream_bytes=_positive_int(
                pdf_data.get("max_stream_bytes", defaults.max_stream_bytes),
                "pdf.max_stream_bytes"),
            max_output_chars=_positive_int(
                pdf_data.get("max_output_chars", defaults.max_output_chars),
                "pdf.max_output_chars"),
            fallback_backends=tuple(fallback_value),
            compare_pages=pdf_data.get("compare_pages", False),
            max_fallback_pages=_positive_int(
                pdf_data.get("max_fallback_pages",
                             defaults.max_fallback_pages),
                "pdf.max_fallback_pages"),
            character_diagnostics=pdf_data.get("character_diagnostics", False),
            character_recovery=pdf_data.get("character_recovery", False),
            repair=pdf_data.get("repair", False),
            layout=pdf_data.get("layout", False),
            structure=pdf_data.get("structure", False),
            elements=pdf_data.get("elements", False),
        )
    return ExtractionConfig(regional, max_bytes, repair, expected, partial,
                            formats, markdown, html, records, xml, pdf)


def _parse_permissions(value: object) -> PermissionsPolicy:
    data = _mapping(value, "data_curation.permissions")
    _fields(data, {"default", "allow_remote_processing", "license_policy"},
            "data_curation.permissions")
    default = _str(data.get("default", "review_required"), "default")
    if default not in {"review_required", "unknown", "deny"}:
        _error("CONFIG_INVALID", "permissions.default cannot grant permission", "default")
    remote = _bool(data.get("allow_remote_processing", False), "allow_remote_processing")
    if remote:
        _error("CONFIG_INVALID", "remote processing is not available", "allow_remote_processing")
    license_policy = require_token(data.get("license_policy", "review_unknown"), "license_policy")
    return PermissionsPolicy(default, remote, license_policy)


def _parse_output(value: object) -> OutputConfig:
    data = _mapping(value, "data_curation.views.training_corpus.output")
    _fields(data, {"format", "text_format", "compression", "include_metadata", "max_record_bytes"},
            "data_curation.views.training_corpus.output")
    fmt = _str(data.get("format", "jsonl"), "format")
    if fmt != "jsonl":
        _error("CONFIG_INVALID", "only jsonl output is supported", "format")
    text_format = _str(data.get("text_format", "plain"), "text_format")
    if text_format not in {"plain", "markdown"}:
        _error("CONFIG_INVALID", "text_format must be plain or markdown", "text_format")
    compression = _str(data.get("compression", "gzip"), "compression")
    if compression not in {"gzip", "none"}:
        _error("CONFIG_INVALID", "compression must be gzip or none", "compression")
    metadata = _bool(data.get("include_metadata", True), "include_metadata")
    max_record = _positive_int(data.get("max_record_bytes", 32 * 1024 * 1024), "max_record_bytes")
    return OutputConfig(fmt, text_format, compression, metadata, max_record)


def _parse_views(value: object) -> ViewsConfig:
    data = _mapping(value, "data_curation.views")
    _fields(data, {"document_ir", "training_corpus", "knowledge", "constitutional_sources"},
            "data_curation.views")
    di = _mapping(data.get("document_ir", {}), "data_curation.views.document_ir")
    _fields(di, {"enabled"}, "data_curation.views.document_ir")
    di_enabled = _bool(di.get("enabled", True), "document_ir.enabled")
    if not di_enabled:
        _error("CONFIG_INVALID", "document_ir view is required by this pipeline", "document_ir.enabled")
    tc = _mapping(data.get("training_corpus", {}), "data_curation.views.training_corpus")
    _fields(tc, {"enabled", "output"}, "data_curation.views.training_corpus")
    tc_enabled = _bool(tc.get("enabled", False), "training_corpus.enabled")
    output = _parse_output(tc.get("output", {}))
    def enabled(name):
        view = _mapping(data.get(name, {}), name)
        _fields(view, {"enabled"}, name)
        return _bool(view.get("enabled", False), name + ".enabled")

    return ViewsConfig(True, tc_enabled, output, enabled("knowledge"),
                       enabled("constitutional_sources"))


def _parse_quality(value: object, base: Path, root: Path) -> QualityPolicy:
    data = _mapping(value, "data_curation.quality")
    _fields(data, {"profile", "thresholds", "language"}, "data_curation.quality")
    profile = _str(data.get("profile", "general"), "quality.profile")
    raw_thresholds = data.get("thresholds", [])
    if type(raw_thresholds) is not list or len(raw_thresholds) > 32:
        _error("CONFIG_INVALID", "quality thresholds must be a bounded list",
               "quality.thresholds")
    thresholds = []
    for index, item in enumerate(raw_thresholds):
        row = _mapping(item, f"quality.thresholds[{index}]")
        _fields(row, {"metric", "action", "at_least"},
                f"quality.thresholds[{index}]",
                {"metric", "action", "at_least"})
        thresholds.append(TechnicalThreshold(
            _str(row["metric"], "quality.threshold.metric"),
            _str(row["action"], "quality.threshold.action"),
            row["at_least"]))
    language_data = _mapping(data.get("language", {}), "quality.language")
    _fields(language_data, {"backend", "model_path", "model_sha256",
                            "model_version", "license_id"}, "quality.language")
    backend = _str(language_data.get("backend", "disabled"),
                   "quality.language.backend")
    model_path = (_resolve_path(language_data["model_path"],
                                "quality.language.model_path", base, root)
                  if "model_path" in language_data else None)
    language = LanguagePolicy(
        backend=backend, model_path=model_path,
        model_sha256=language_data.get("model_sha256"),
        model_version=language_data.get("model_version"),
        license_id=language_data.get("license_id"))
    return QualityPolicy(profile, tuple(thresholds), language)


def _load_config_data(data: object, *, base_dir: str | Path = ".",
                      authorized_root: str | Path | None = None) -> PipelineConfig:
    """Valida un mapeo Python/YAML y resuelve rutas bajo la raíz autorizada."""
    _scan_tree(data)
    root = Path(authorized_root if authorized_root is not None else base_dir).resolve()
    base = Path(base_dir).resolve()
    if not base.is_relative_to(root):
        _error("CONFIG_INVALID", "base directory escapes authorized root")
    data = _mapping(data, "$")
    _fields(data, {"schema_version", "project", "knowledge_source", "data_curation"},
            "$", {"schema_version", "project", "knowledge_source", "data_curation"})
    version = data["schema_version"]
    if version != CONFIG_SCHEMA_VERSION:
        _error("CONFIG_INVALID", f"unsupported config schema_version {version!r}", "schema_version")
    project = _mapping(data["project"], "project")
    _fields(project, {"id", "profile", "storage_root"}, "project", {"id", "storage_root"})
    project_id = require_id(project["id"], "project.id")
    profile = require_token(project.get("profile", "general"), "project.profile")
    storage_root = _resolve_path(project["storage_root"], "project.storage_root", base, root)
    ks = _mapping(data["knowledge_source"], "knowledge_source")
    _fields(ks, {"type", "path", "glob", "include", "exclude"},
            "knowledge_source", {"type", "path"})
    if _str(ks["type"], "knowledge_source.type") != "local":
        _error("CONFIG_INVALID", "only local knowledge_source is supported", "knowledge_source.type")
    source_path = _resolve_path(ks["path"], "knowledge_source.path", base, root)
    if "glob" in ks and "include" in ks:
        _error("CONFIG_INVALID", "use glob or include, not both", "knowledge_source")
    if "glob" in ks:
        include = (_str(ks["glob"], "knowledge_source.glob"),)
    elif "include" in ks:
        include = _patterns(ks["include"], "knowledge_source.include")
    else:
        include = ("*.txt",)
    exclude = (_patterns(ks["exclude"], "knowledge_source.exclude", allow_empty=True)
               if "exclude" in ks else ())
    dc = _mapping(data["data_curation"], "data_curation")
    _fields(dc, {"ingestion", "extraction", "permissions", "views", "output_root",
                 "quality", "privacy", "checkpoints", "identity_index", "split_policy", "execution", "similarity"},
            "data_curation", {"views"})
    ingestion = _parse_ingestion(dc.get("ingestion", {}))
    extraction = _parse_extraction(dc.get("extraction", {}))
    permissions = _parse_permissions(dc.get("permissions", {}))
    views = _parse_views(dc["views"])
    privacy = None
    if "privacy" in dc:
        policy = _mapping(dc["privacy"], "data_curation.privacy")
        _fields(policy, {"exclude_emails", "exclude_secrets", "allowed_licenses",
                         "actions", "license_mode", "reviews", "withhold_on_flag"},
                "data_curation.privacy")
        licenses = policy.get("allowed_licenses", [])
        if type(licenses) is not list or ("allowed_licenses" in policy and not licenses):
            _error("CONFIG_INVALID", "allowed_licenses requires a nonempty list")
        actions = _mapping(policy.get("actions", {}), "privacy.actions")
        if any(name in actions and key in policy for name, key in
               (("email", "exclude_emails"), ("secret", "exclude_secrets"))):
            _error("CONFIG_INVALID", "Use one action per privacy rule")
        reviews = policy.get("reviews", [])
        if type(reviews) is not list or len(reviews) > 256:
            _error("CONFIG_INVALID", "Expected a bounded list of privacy reviews")
        for item in reviews:
            fields = {"id", "reviewer", "decision"}
            _fields(_mapping(item, "review"), fields, "privacy.reviews", fields)
        withheld = policy.get("withhold_on_flag", [])
        if type(withheld) is not list:
            _error("CONFIG_INVALID", "Expected a list of purposes")
        privacy = PrivacyPolicy(policy.get("exclude_emails", True),
                                policy.get("exclude_secrets", True), tuple(licenses),
                                policy.get("license_mode"), tuple(sorted(actions.items())),
                                tuple(Review(**item) for item in reviews), tuple(withheld))
    quality = (_parse_quality(dc["quality"], base, root)
               if "quality" in dc else None)
    if "output_root" in dc:
        output_root = _resolve_path(dc["output_root"], "data_curation.output_root", base, root)
    else:
        output_root = storage_root / "runs"
        if not output_root.is_relative_to(root):
            _error("CONFIG_INVALID", "output_root escapes authorized root", "output_root")
    return PipelineConfig(
        schema_version=CONFIG_SCHEMA_VERSION,
        authorized_root=root,
        project=ProjectConfig(project_id, profile, storage_root),
        knowledge_source=KnowledgeSourceConfig("local", source_path, include, exclude),
        ingestion=ingestion,
        extraction=extraction,
        permissions=permissions,
        views=views,
        output_root=output_root,
        quality=quality,
        privacy=privacy,
        similarity=SimilarityPolicy.parse(dc["similarity"]) if "similarity" in dc else None,
        execution=ExecutionConfig.parse(dc["execution"]) if "execution" in dc else None,
        split_policy=SplitPolicy.parse(dc["split_policy"]) if "split_policy" in dc else None,
        checkpoints=_bool(dc.get("checkpoints", False), "checkpoints"),
        identity_index=_bool(dc.get("identity_index", False), "identity_index"),
    )


def load_config_data(data: object, *, base_dir: str | Path = ".",
                     authorized_root: str | Path | None = None) -> PipelineConfig:
    """Valida un mapeo Python/YAML y resuelve rutas bajo la raíz autorizada."""
    try:
        return _load_config_data(data, base_dir=base_dir,
                                 authorized_root=authorized_root)
    except ContractError as exc:
        if exc.code in {"CONFIG_INVALID", "OCR_FORBIDDEN"}:
            raise
        raise ContractError("CONFIG_INVALID", exc.message, field=exc.field) from exc


def _load_yaml_text(text: str):
    try:
        import yaml
        from yaml.events import AliasEvent
    except ModuleNotFoundError as exc:  # pragma: no cover - instalación incompleta
        raise ContractError(
            "DEPENDENCY_MISSING",
            "PyYAML is required to load YAML configuration",
        ) from exc

    class _StrictSafeLoader(yaml.SafeLoader):
        """SafeLoader que rechaza anclas, alias y claves duplicadas."""

        def compose_node(self, parent, index):
            if self.check_event(AliasEvent):
                mark = self.peek_event().start_mark
                raise yaml.constructor.ConstructorError(
                    None, None, "YAML aliases are not allowed", mark
                )
            event = self.peek_event()
            if getattr(event, "anchor", None) is not None:
                raise yaml.constructor.ConstructorError(
                    None, None, "YAML anchors are not allowed", event.start_mark
                )
            return super().compose_node(parent, index)

        def construct_mapping(self, node, deep=False):
            if not isinstance(node, yaml.MappingNode):
                raise yaml.constructor.ConstructorError(
                    None, None, "expected a mapping node", node.start_mark
                )
            mapping = {}
            for key_node, value_node in node.value:
                key = self.construct_object(key_node, deep=deep)
                if type(key) is not str:
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping",
                        node.start_mark,
                        "mapping keys must be strings",
                        key_node.start_mark,
                    )
                if key == "<<":
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping",
                        node.start_mark,
                        "YAML merge keys are not allowed",
                        key_node.start_mark,
                    )
                if key in mapping:
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping",
                        node.start_mark,
                        f"duplicate key {key!r}",
                        key_node.start_mark,
                    )
                mapping[key] = self.construct_object(value_node, deep=deep)
            return mapping

    try:
        return yaml.load(text, Loader=_StrictSafeLoader)
    except yaml.YAMLError as exc:
        code = "OCR_FORBIDDEN" if _has_forbidden_ocr_token(str(exc)) else "CONFIG_INVALID"
        _error(code, f"invalid YAML: {exc}")
    except RecursionError as exc:
        _error("CONFIG_INVALID", f"invalid YAML nesting: {exc}")


def load_config_yaml(path: str | Path, *, authorized_root: str | Path | None = None) -> PipelineConfig:
    """Carga YAML UTF-8 con SafeLoader estricto y lo valida."""
    config_path = Path(path)
    try:
        raw = config_path.read_bytes()
    except OSError as exc:
        _error("CONFIG_INVALID", f"cannot read config: {exc}")
    if len(raw) > MAX_CONFIG_BYTES:
        _error("CONFIG_INVALID", "configuration file exceeds size limit")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        _error("CONFIG_INVALID", f"configuration is not valid UTF-8: {exc}")
    data = _load_yaml_text(text)
    return load_config_data(
        data,
        base_dir=config_path.resolve().parent,
        authorized_root=authorized_root,
    )
