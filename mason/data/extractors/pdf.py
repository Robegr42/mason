"""Local PDF inspection and text-layer extraction with per-page coverage.

Este módulo lee únicamente capas textuales ya presentes en PDF locales con
``pypdf`` (carga perezosa). No ejecuta OCR, visión, renderizado de páginas,
red ni procesos externos. La extracción usa el modo ``plain`` del backend y
clasifica cada página con evidencia estructural acotada; un PDF sin capa
textual útil se rechaza o se marca parcial, nunca se rellena con texto
inventado.
"""
from __future__ import annotations

from dataclasses import dataclass
from importlib.util import find_spec
from io import BytesIO
import unicodedata

from mason.contracts import ContractError, DocumentRevision, canonical_sha256
from mason.data.document import (Block, Diagnostic, Document, ExtractionResult,
                                 ExtractionState, Provenance, Severity,
                                 derived_digest, stable_block_id)

PDF_ENGINE = "pypdf"
PDF_MODE = "plain"
PDF_POLICY_VERSION = "pdf-basic-coverage-1.1"
PDF_COVERAGE_SCHEMA_VERSION = "1.0"
PDF_PAGE_KIND = "pdf_page"

DEFAULT_MAX_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_PAGES = 1000
DEFAULT_MAX_STREAM_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_OUTPUT_CHARS = 16 * 1024 * 1024

# Límites internos del perfil versionado. Se incluyen en el digest de
# configuración de la revisión para que un cambio de perfil cree otra revisión.
ROOT_OBJECT_RECOVERY_LIMIT = 100
STREAM_PARSING_WORK_LIMIT = 200_000
PAGE_TREE_DEPTH_LIMIT = 64
CONTAINER_ELEMENT_LIMIT = 20_000
OUTLINE_ENTRIES_LIMIT = 1_000
OUTLINE_DEPTH_LIMIT = 32
FORM_FIELD_ENTRIES_LIMIT = 10_000
FORM_FIELD_DEPTH_LIMIT = 32
NAMED_DESTINATIONS_LIMIT = 10_000
NAMED_DESTINATIONS_DEPTH_LIMIT = 32
XFORM_INVOCATIONS_LIMIT = 500
STREAM_FILTERS_LIMIT = 16
XMP_ELEMENT_LIMIT = 20_000
MAX_PAGE_ENTRIES_FACTOR = 500
MAX_PAGE_ENTRIES_CAP = 2_000_000

_TEXT_OPERATORS = frozenset({b"Tj", b"TJ", b"'", b'"'})
_IMAGE_OPERATORS = frozenset({b"BI", b"INLINE IMAGE"})


class PdfInspectionError(Exception):
    """Fallo tipado de inspección previa o apertura estructural."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _failure(code: str, message: str, details: dict | None = None,
             stage: str = "extract") -> ExtractionResult:
    return ExtractionResult(
        ExtractionState.FAILED,
        diagnostics=(Diagnostic(code, message, Severity.ERROR, stage,
                                details=details or {}),),
    )


def _limits(max_pages: int, max_stream_bytes: int) -> dict[str, object]:
    return {
        "maximum_declared_stream_length": max_stream_bytes,
        "array_based_stream_maximum_output_length": max_stream_bytes,
        "array_maximum_element_count": CONTAINER_ELEMENT_LIMIT,
        "dictionary_maximum_element_count": CONTAINER_ELEMENT_LIMIT,
        "jbig2_maximum_output_length": max_stream_bytes,
        "lzw_maximum_output_length": max_stream_bytes,
        "run_length_maximum_output_length": max_stream_bytes,
        "zlib_maximum_output_length": max_stream_bytes,
        "zlib_maximum_recovery_input_length": min(max_stream_bytes, 1_000_000),
        "brotli_maximum_output_length": max_stream_bytes,
        "flate_maximum_columns": min(250_000, max(1, max_stream_bytes)),
        "flate_maximum_row_length": min(4_000_000, max(1, max_stream_bytes)),
        "image_maximum_buffer_size": max_stream_bytes,
        "stream_filters_maximum_length": STREAM_FILTERS_LIMIT,
        "stream_decoding_work_maximum_length": max_stream_bytes * 2,
        "stream_parsing_work_maximum_count": STREAM_PARSING_WORK_LIMIT,
        "xmp_maximum_input_length": max_stream_bytes,
        "xmp_maximum_element_count": XMP_ELEMENT_LIMIT,
        "outline_maximum_entries": OUTLINE_ENTRIES_LIMIT,
        "outline_maximum_depth": OUTLINE_DEPTH_LIMIT,
        "page_tree_maximum_entries": max_pages * 2 + 64,
        "page_tree_maximum_depth": PAGE_TREE_DEPTH_LIMIT,
        "page_tree_maximum_page_entries": min(
            MAX_PAGE_ENTRIES_CAP,
            max(1_000, max_pages * MAX_PAGE_ENTRIES_FACTOR),
        ),
        "form_fields_maximum_entries": FORM_FIELD_ENTRIES_LIMIT,
        "form_fields_maximum_depth": FORM_FIELD_DEPTH_LIMIT,
        "named_destinations_maximum_entries": NAMED_DESTINATIONS_LIMIT,
        "named_destinations_maximum_depth": NAMED_DESTINATIONS_DEPTH_LIMIT,
        "xform_maximum_invocations_per_extraction": XFORM_INVOCATIONS_LIMIT,
        "xfa_decoding_work_maximum_length": max_stream_bytes,
        "jbig2dec_binary": None,
        "disable_legacy_handling": True,
    }


def _xref_limit(max_pages: int) -> int:
    return min(2_000_000, max(10_000, max_pages * 200))


def _error_code(exc: BaseException, limit_error: type[BaseException],
                dependency_error: type[BaseException]) -> str:
    if isinstance(exc, (limit_error, RecursionError, MemoryError)):
        return "RESOURCE_LIMIT"
    if isinstance(exc, dependency_error):
        return "DEPENDENCY_MISSING"
    return "DOCUMENT_CORRUPTED"


def _run_reader(stream, *, max_pages: int, max_stream_bytes: int) -> int:
    """Abre el PDF con límites acotados; usado por el preflight del inventario."""
    try:
        import pypdf
        from pypdf.errors import DependencyError, LimitReachedError
    except ModuleNotFoundError as exc:
        raise PdfInspectionError(
            "DEPENDENCY_MISSING", "pypdf is required for PDF inspection"
        ) from exc
    try:
        with pypdf.apply_configuration(**_limits(max_pages, max_stream_bytes)):
            reader = pypdf.PdfReader(
                stream,
                strict=True,
                root_object_recovery_limit=ROOT_OBJECT_RECOVERY_LIMIT,
                xref_stream_maximum_entries=_xref_limit(max_pages),
            )
            try:
                if reader.is_encrypted:
                    raise PdfInspectionError(
                        "DOCUMENT_ENCRYPTED",
                        "Encrypted or password-protected PDF is rejected",
                    )
                pages = reader.get_num_pages()
                if pages > max_pages:
                    raise PdfInspectionError(
                        "RESOURCE_LIMIT",
                        "PDF exceeds the configured page limit",
                    )
                return pages
            finally:
                reader.close()
    except PdfInspectionError:
        raise
    except Exception as exc:  # noqa: BLE001 - frontera de parser no confiable
        code = _error_code(exc, LimitReachedError, DependencyError)
        message = {
            "RESOURCE_LIMIT": "PDF parser resource limit exceeded",
            "DEPENDENCY_MISSING": "PDF parser dependency is unavailable",
            "DOCUMENT_CORRUPTED": "PDF structure could not be parsed",
        }[code]
        raise PdfInspectionError(code, message) from exc


def preflight_pdf(stream, *, max_pages: int = DEFAULT_MAX_PAGES,
                  max_stream_bytes: int = DEFAULT_MAX_STREAM_BYTES) -> int:
    """Valida firma/estructura, cifrado y cuota de páginas sin modificar el PDF.

    El stream debe estar posicionado al inicio y ser de solo lectura. Devuelve
    el número de páginas. La inspección no extrae texto ni decodifica imágenes.
    """
    if type(max_pages) is not int or max_pages < 1:
        raise ValueError("max_pages must be a positive integer")
    if type(max_stream_bytes) is not int or max_stream_bytes < 1:
        raise ValueError("max_stream_bytes must be a positive integer")
    try:
        return _run_reader(
            stream, max_pages=max_pages, max_stream_bytes=max_stream_bytes
        )
    except PdfInspectionError:
        raise


def _unusable_char(char: str) -> bool:
    if char.isspace():
        return True
    return unicodedata.category(char) in {"Cc", "Cf", "Cs"}


def _page_rotation(page, null_object) -> int | None:
    try:
        value = page.get("/Rotate")
        if value is None or isinstance(value, null_object):
            return None
        value = value.get_object()
        if isinstance(value, int) and not isinstance(value, bool):
            return int(value)
    except Exception:
        return None
    return None


def _page_evidence(page, dictionary_object, null_object) -> dict[str, object]:
    uncertain = False
    has_images = False
    has_content = False
    has_text_ops = False
    xobjects = None
    try:
        resources = page.get_inherited("/Resources", None)
    except Exception:
        return {"has_images": False, "has_content": None,
                "has_text_ops": False, "uncertain": True}
    if resources is not None and not isinstance(resources, null_object):
        try:
            resources = resources.get_object()
        except Exception:
            return {"has_images": False, "has_content": None,
                    "has_text_ops": False, "uncertain": True}
        if resources is not None and not isinstance(resources, null_object):
            if isinstance(resources, dictionary_object):
                try:
                    xobjects = resources.get("/XObject")
                    if xobjects is not None and not isinstance(xobjects, null_object):
                        xobjects = xobjects.get_object()
                        if not isinstance(xobjects, dictionary_object):
                            uncertain = True
                except Exception:
                    uncertain = True
            else:
                uncertain = True
    try:
        contents = page.get_contents()
        if contents is not None:
            operations = contents.operations
            if operations:
                has_content = True
                for operands, operator in operations:
                    if operator in _IMAGE_OPERATORS:
                        has_images = True
                    elif operator == b"Do":
                        try:
                            if (not isinstance(xobjects, dictionary_object)
                                    or len(operands) != 1):
                                uncertain = True
                                continue
                            reference = xobjects.get(operands[0])
                            if reference is None:
                                uncertain = True
                                continue
                            item = reference.get_object()
                            if not isinstance(item, dictionary_object):
                                uncertain = True
                            elif item.get("/Subtype") == "/Image":
                                has_images = True
                            else:
                                # A Form XObject can draw images or text itself.
                                uncertain = True
                        except Exception:
                            uncertain = True
                    elif operator in _TEXT_OPERATORS:
                        has_text_ops = True
    except Exception:
        uncertain = True
    return {
        "has_images": has_images,
        "has_content": has_content,
        "has_text_ops": has_text_ops,
        "uncertain": uncertain,
    }


def _page_provenance(record, locator: str, page: int, engine_version: str,
                     rotation: int | None, engine: str = PDF_ENGINE,
                     recovery: dict[str, object] | None = None,
                     source_repair: dict[str, object] | None = None
                     ) -> Provenance:
    attributes: dict[str, object] = {
        "engine": engine,
        "engine_version": engine_version,
        "mode": PDF_MODE,
        "page": page,
    }
    if rotation is not None:
        attributes["rotation"] = rotation
    if recovery is not None:
        attributes["recovery"] = recovery
    if source_repair is not None:
        attributes["source_repair"] = source_repair
    return Provenance(
        record.source_id,
        record.source_revision,
        locator,
        page=page,
        extractor="pdf",
        extractor_version="1.0",
        attributes=attributes,
    )


def _page_block(record, locator: str, page: int, text: str,
                engine_version: str, rotation: int | None,
                engine: str = PDF_ENGINE,
                recovery: dict[str, object] | None = None,
                source_repair: dict[str, object] | None = None) -> Block:
    attributes: dict[str, object] = {
        "engine": engine,
        "engine_version": engine_version,
        "mode": PDF_MODE,
        "characters": len(text),
    }
    if rotation is not None:
        attributes["rotation"] = rotation
    if recovery is not None:
        attributes["recovered"] = True
        attributes["recovery"] = recovery
    if source_repair is not None:
        attributes["source_repair"] = source_repair
    return Block(
        stable_block_id(record.document_id, locator),
        PDF_PAGE_KIND,
        text,
        (_page_provenance(record, locator, page, engine_version, rotation,
                          engine, recovery, source_repair),),
        page=page,
        locator=locator,
        attributes=attributes,
    )


def _partial_page_block(record, locator: str, page: int, status: str,
                        reason: str | None, has_images: bool | None,
                        engine_version: str, rotation: int | None,
                        source_repair: dict[str, object] | None = None
                        ) -> Block:
    attributes: dict[str, object] = {
        "engine": PDF_ENGINE,
        "engine_version": engine_version,
        "mode": PDF_MODE,
        "status": status,
    }
    if reason is not None:
        attributes["reason"] = reason
    if has_images is not None:
        attributes["has_images"] = has_images
    if rotation is not None:
        attributes["rotation"] = rotation
    if source_repair is not None:
        attributes["source_repair"] = source_repair
    return Block(
        stable_block_id(record.document_id, locator),
        PDF_PAGE_KIND,
        None,
        (_page_provenance(record, locator, page, engine_version, rotation,
                          None, source_repair),),
        partial=True,
        page=page,
        locator=locator,
        attributes=attributes,
    )


def _source_repair_context(source) -> dict[str, object] | None:
    derivation = getattr(source, "derivation", None)
    if derivation is None:
        return None
    from .pdf_repair import (repair_diagnostic_details, repair_lineage,
                             validate_repair_lineage)
    receipt, digest = validate_repair_lineage(
        source.record.source_sha256, source.content, derivation)
    return {
        "receipt": receipt,
        "receipt_sha256": digest,
        "lineage": repair_lineage(receipt, digest),
        "details": repair_diagnostic_details(receipt, digest),
    }


def _repair_diagnostic(context: dict[str, object] | None) -> Diagnostic | None:
    if context is None:
        return None
    return Diagnostic(
        "PDF_STRUCTURAL_REPAIR",
        "PDF structural repair lineage recorded",
        Severity.INFO, "extract",
        details=context["details"],
    )


@dataclass(frozen=True, slots=True)
class PdfExtractor:
    max_bytes: int = DEFAULT_MAX_BYTES
    max_pages: int = DEFAULT_MAX_PAGES
    max_stream_bytes: int = DEFAULT_MAX_STREAM_BYTES
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS
    fallback_backends: tuple[str, ...] = ()
    compare_pages: bool = False
    max_fallback_pages: int = 25
    character_diagnostics: bool = False
    character_recovery: bool = False
    layout: bool = False
    structure: bool = False
    elements: bool = False
    name = "pdf"
    version = "1.0"
    formats = ("pdf",)

    def __post_init__(self) -> None:
        from .pdf_backends import BACKENDS
        if (type(self.fallback_backends) is not tuple
                or len(set(self.fallback_backends)) != len(self.fallback_backends)
                or any(name not in BACKENDS for name in self.fallback_backends)
                or type(self.compare_pages) is not bool
                or type(self.character_diagnostics) is not bool
                or type(self.character_recovery) is not bool
                or type(self.layout) is not bool
                or type(self.structure) is not bool
                or type(self.elements) is not bool
                or (self.compare_pages and not self.fallback_backends)):
            raise ValueError("invalid PDF fallback configuration")
        if self.character_recovery and not self.character_diagnostics:
            raise ValueError(
                "character_recovery requires character_diagnostics")
        if self.structure and not self.layout:
            raise ValueError("structure requires layout")
        if self.elements and not self.layout:
            raise ValueError("elements requires layout")
        for name in ("max_bytes", "max_pages", "max_stream_bytes",
                     "max_output_chars", "max_fallback_pages"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")

    def available(self) -> bool:
        try:
            return find_spec("pypdf") is not None
        except (ImportError, ValueError):
            return False

    def _configuration(self, engine_version: str, repair_context=None) -> str:
        config = {
            "engine": PDF_ENGINE,
            "engine_version": engine_version,
            "mode": PDF_MODE,
            "policy_version": PDF_POLICY_VERSION,
            "extractor": self.name,
            "extractor_version": self.version,
            "max_bytes": self.max_bytes,
            "max_pages": self.max_pages,
            "max_stream_bytes": self.max_stream_bytes,
            "max_output_chars": self.max_output_chars,
            "reader": {
                "strict": True,
                "root_object_recovery_limit": ROOT_OBJECT_RECOVERY_LIMIT,
                "xref_stream_maximum_entries": _xref_limit(self.max_pages),
            },
            "limits": _limits(self.max_pages, self.max_stream_bytes),
        }
        if self.fallback_backends:
            from .pdf_backends import POLICY, backend_version
            config["fallback"] = {
                "policy": POLICY,
                "backends": [{"name": name, "version": backend_version(name)}
                             for name in self.fallback_backends],
                "compare_pages": self.compare_pages,
                "max_fallback_pages": self.max_fallback_pages,
            }
        if self.character_diagnostics:
            from . import pdf_characters
            config["characters"] = {
                "policy": pdf_characters.POLICY_VERSION,
                "schema_version": pdf_characters.SCHEMA_VERSION,
                "inspection_version": pdf_characters.INSPECTION_VERSION,
                "limits": pdf_characters.limits(),
            }
        if self.character_recovery:
            from . import pdf_recovery
            config["recovery"] = {
                "engine": pdf_recovery.ENGINE,
                "policy": pdf_recovery.POLICY_VERSION,
                "schema_version": pdf_recovery.SCHEMA_VERSION,
                "resolver_version": pdf_recovery.RESOLVER_VERSION,
                "embedded_parser_version": pdf_recovery.EMBEDDED_PARSER_VERSION,
                "supported_maps": list(pdf_recovery.SUPPORTED_MAPS),
                "dependencies": {"fonttools": None},
                "limits": pdf_recovery.limits(),
            }
        if self.layout:
            from .pdf_layout import MAX_EVENTS, POLICY_VERSION
            config["layout"] = {"policy_version": POLICY_VERSION,
                                "max_events": MAX_EVENTS}
        if self.structure:
            from mason.data.normalization.pdf_structure import POLICY_VERSION
            config["structure"] = {"policy_version": POLICY_VERSION}
        if self.elements:
            from .pdf_elements import POLICY_VERSION
            config["elements"] = {"policy_version": POLICY_VERSION}
        if repair_context is not None:
            config["source_repair"] = {
                "policy_version": repair_context["receipt"]["policy_version"],
                "receipt_sha256": repair_context["receipt_sha256"],
                "receipt": repair_context["receipt"],
            }
        return canonical_sha256(config)

    def extract(self, source) -> ExtractionResult:
        repair_context = None
        try:
            repair_context = _source_repair_context(source)
        except ContractError as exc:
            return _failure("PDF_REPAIR_INVALID",
                            "PDF repair lineage is invalid",
                            {"reason": exc.code}, stage="source")
        except Exception:
            return _failure("PDF_REPAIR_INVALID",
                            "PDF repair lineage is invalid", stage="source")
        repair_diag = _repair_diagnostic(repair_context)

        def fail(code, message, details=None, stage="extract"):
            result = _failure(code, message, details, stage)
            if repair_diag is None:
                return result
            return ExtractionResult(result.state, result.document,
                                    (repair_diag,) + result.diagnostics)

        record = source.record
        if record.document_id is None:
            return fail("DOCUMENT_ID_REQUIRED",
                        "Source requires a document ID", stage="source")
        raw = source.content
        if len(raw) > self.max_bytes:
            return fail(
                "DOCUMENT_TOO_LARGE",
                "PDF exceeds configured byte limit",
                {"max_bytes": self.max_bytes, "size_bytes": len(raw)},
            )
        if not raw.startswith(b"%PDF-"):
            return fail("FORMAT_MISMATCH",
                        "Input does not have a PDF signature")
        try:
            import pypdf
            from pypdf.errors import DependencyError, LimitReachedError
            from pypdf.generic import DictionaryObject, NullObject
        except ModuleNotFoundError:
            return fail("DEPENDENCY_MISSING",
                        "pypdf is required for PDF extraction")
        try:
            with pypdf.apply_configuration(
                    **_limits(self.max_pages, self.max_stream_bytes)):
                reader = pypdf.PdfReader(
                    BytesIO(raw),
                    strict=True,
                    root_object_recovery_limit=ROOT_OBJECT_RECOVERY_LIMIT,
                    xref_stream_maximum_entries=_xref_limit(self.max_pages),
                )
                try:
                    if reader.is_encrypted:
                        return fail(
                            "DOCUMENT_ENCRYPTED",
                            "Encrypted or password-protected PDF is rejected",
                        )
                    total_pages = reader.get_num_pages()
                    if total_pages > self.max_pages:
                        return fail(
                            "RESOURCE_LIMIT",
                            "PDF exceeds the configured page limit",
                            {"max_pages": self.max_pages,
                             "total_pages": total_pages},
                        )
                    return self._extract_reader(
                        reader, source, pypdf.__version__, total_pages,
                        pypdf, DictionaryObject, NullObject,
                        LimitReachedError, DependencyError,
                        repair_context=repair_context,
                    )
                finally:
                    reader.close()
        except PdfInspectionError as exc:
            return fail(exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001 - frontera de parser no confiable
            code = _error_code(exc, LimitReachedError, DependencyError)
            message = {
                "RESOURCE_LIMIT": "PDF parser resource limit exceeded",
                "DEPENDENCY_MISSING": "PDF parser dependency is unavailable",
                "DOCUMENT_CORRUPTED": "PDF structure could not be parsed",
            }[code]
            return fail(code, message)

    def _extract_reader(self, reader, source, engine_version: str,
                        total_pages: int, pypdf, DictionaryObject, NullObject,
                        LimitReachedError, DependencyError,
                        *, repair_context=None) -> ExtractionResult:
        record = source.record
        repair_diag = _repair_diagnostic(repair_context)
        source_repair_lineage = (repair_context["lineage"]
                                 if repair_context is not None else None)

        def fail(code, message, details=None):
            result = _failure(code, message, details)
            if repair_diag is None:
                return result
            return ExtractionResult(result.state, result.document,
                                    (repair_diag,) + result.diagnostics)

        if total_pages == 0:
            return fail(
                "PDF_NO_TEXT_LAYER",
                "PDF has no pages with extractable text",
                {"total_pages": 0},
            )
        blocks: list[Block] = []
        page_diagnostics: list[Diagnostic] = []
        pages: list[dict[str, object]] = []
        texts: dict[int, str] = {}
        total_chars = 0
        counts = {"text": 0, "empty": 0, "image_only": 0, "vector_only": 0,
                  "uncertain": 0, "failed": 0}
        fallback_reports: list[dict[str, object]] = []
        inspector = None
        character_uncertain_pages = 0
        recovery_module = None
        recovery_resolver = None
        recovery_page_records: list[dict[str, object]] = []
        layout_page_records: list[dict[str, object]] = []
        if self.character_diagnostics:
            from .pdf_characters import CharacterInspector
            inspector = CharacterInspector(
                max_stream_bytes=self.max_stream_bytes,
                max_output_chars=self.max_output_chars,
                collect_recovery=self.character_recovery,
            )
        if self.character_recovery:
            from . import pdf_recovery as recovery_module
            from .pdf_recovery import PDFCharacterResolver
            recovery_resolver = PDFCharacterResolver(
                max_stream_bytes=self.max_stream_bytes,
                max_output_chars=self.max_output_chars,
            )

        for index in range(total_pages):
            page_number = index + 1
            locator = f"pdf:page[{page_number}]"
            page = None
            rotation = None
            extracted = ""
            extraction_error = None
            try:
                page = reader.pages[index]
                rotation = _page_rotation(page, NullObject)
                extracted = page.extract_text(extraction_mode="plain")
            except (LimitReachedError, DependencyError, RecursionError,
                    MemoryError):
                raise
            except Exception as exc:  # noqa: BLE001 - error por página aislado
                extraction_error = type(exc).__name__
            text = extracted if isinstance(extracted, str) else ""
            if (len(text) > self.max_output_chars
                    or total_chars + len(text) > self.max_output_chars):
                return fail(
                    "RESOURCE_LIMIT",
                    "PDF exceeds configured output character limit",
                    {"max_output_chars": self.max_output_chars,
                     "page": page_number},
                )
            stripped = text.strip()
            selected_engine = PDF_ENGINE
            selected_version = engine_version
            abstained = False
            abstain_reason = None
            abstain_code = "PDF_FALLBACK_ABSTAINED"
            abstain_message = "PDF fallback cannot select page text safely"
            abstain_details: dict[str, object] | None = None
            fallback_clean_texts: tuple[str, ...] = ()
            if self.fallback_backends:
                from .pdf_backends import PageAttempt, attempt
                from .pdf_selection import choose, signals, suspicious
                if (stripped and extraction_error is None
                        and not suspicious(stripped)):
                    fallback_clean_texts = (stripped,)
                trigger = ("comparison" if self.compare_pages else
                           "primary_failed" if extraction_error else
                           "empty" if not stripped else
                           "suspicious" if suspicious(stripped) else None)
                if trigger and len(fallback_reports) >= self.max_fallback_pages:
                    fallback_reports.append({
                        "page": page_number, "trigger": trigger,
                        "attempts": [], "signals": [],
                        "selected": None, "reason": "page_budget_exhausted",
                    })
                    abstained = True
                    abstain_reason = "page_budget_exhausted"
                    stripped = ""
                    extraction_error = None
                elif trigger:
                    primary = PageAttempt(
                        PDF_ENGINE, engine_version, page_number, PDF_MODE,
                        "failed" if extraction_error else
                        "text" if stripped else "empty", stripped,
                        extraction_error,
                    )
                    alternatives = tuple(
                        attempt(raw=source.content, backend=name,
                                page=page_number,
                                max_chars=self.max_output_chars)
                        for name in self.fallback_backends
                    )
                    fallback_clean_texts = tuple(
                        item.text.strip() for item in (primary, *alternatives)
                        if item.status == "text" and item.text.strip()
                        and not suspicious(item.text)
                    )
                    choice = choose(primary, alternatives)
                    fallback_reports.append({
                        "page": page_number, "trigger": trigger,
                        "attempts": [primary.report(),
                                     *(item.report() for item in alternatives)],
                        "signals": [signals(item.text)
                                    for item in (primary, *alternatives)],
                        "selected": choice.selected.backend
                        if choice.selected else None,
                        "reason": choice.reason,
                    })
                    if choice.selected:
                        stripped = choice.selected.text
                        selected_engine = choice.selected.backend
                        selected_version = choice.selected.version or "unknown"
                        extraction_error = None
                    elif (choice.reason == "divergent_candidates"
                          or (trigger == "suspicious"
                              and choice.reason == "no_clean_candidate")):
                        abstained = True
                        abstain_reason = choice.reason
                        stripped = ""
                        extraction_error = None
            page_char_report = None
            if inspector is not None:
                char_candidate = None
                if not abstained and extraction_error is None:
                    char_candidate = {
                        "engine": selected_engine,
                        "version": selected_version,
                    }
                page_char_report = inspector.inspect_page(
                    page, page_number,
                    text=stripped if extraction_error is None else "",
                    candidate=char_candidate,
                )
            page_recovery_evidence = None
            if (self.character_recovery and inspector is not None
                    and page_char_report is not None):
                page_recovery_evidence = inspector.pop_page_evidence(
                    page_number)
            recovery_candidate = None
            recovered_meta: dict[str, object] | None = None
            if (self.character_recovery and not extraction_error
                    and page_char_report is not None
                    and recovery_resolver is not None):
                needs_recovery = bool(
                    page_char_report.get("material_loss")
                    or (not stripped and int(
                        page_char_report.get("text_operators", 0)) > 0)
                )
                if needs_recovery:
                    recovery_candidate = recovery_resolver.recover_page(
                        page_recovery_evidence, page_char_report,
                        candidate_text=stripped,
                        competing_clean_texts=fallback_clean_texts,
                        candidate_engine=selected_engine,
                        candidate_version=selected_version,
                    )
                    recovery_page_records.append(
                        recovery_candidate.report())
                    if (recovery_candidate.status == "recovered"
                            and recovery_candidate.text):
                        stripped = recovery_candidate.text
                        abstained = False
                        abstain_reason = None
                        assert recovery_module is not None
                        recovered_meta = {
                            "engine": recovery_module.ENGINE,
                            "engine_version": recovery_module.RESOLVER_VERSION,
                            "policy_version": recovery_module.POLICY_VERSION,
                            "source_engine": selected_engine,
                            "source_engine_version": selected_version,
                            "maps": list(recovery_candidate.maps),
                            "evidence_sha256":
                                recovery_candidate.evidence_sha256,
                        }
            if extraction_error is not None:
                counts["failed"] += 1
                reason = extraction_error
                blocks.append(_partial_page_block(
                    record, locator, page_number, "failed", reason, None,
                    engine_version, rotation, source_repair_lineage,
                ))
                page_diagnostics.append(Diagnostic(
                    "PDF_PAGE_EXTRACTION_FAILED",
                    "PDF page text extraction failed",
                    Severity.ERROR, "extract", locator=locator,
                    details={"page": page_number, "reason": reason},
                ))
                pages.append({"page": page_number, "status": "failed",
                              "characters": 0, "has_images": None,
                              "rotation": rotation, "reason": reason})
                continue
            usable = bool(stripped) and any(
                not _unusable_char(char) for char in stripped
            )
            if (usable and recovered_meta is None
                    and page_char_report is not None
                    and page_char_report.get("material_loss")):
                usable = False
                abstained = True
                char_reason = page_char_report.get("reason")
                if (recovery_candidate is not None
                        and recovery_candidate.status == "abstained"
                        and recovery_candidate.reason):
                    char_reason = recovery_candidate.reason
                abstain_reason = (
                    str(char_reason) if char_reason else
                    "character_mapping_uncertain"
                )
                abstain_code = "PDF_CHARACTER_MAPPING_UNCERTAIN"
                abstain_message = (
                    "PDF character mapping is insufficient to accept page "
                    "text safely"
                )
                abstain_details = {
                    "page": page_number,
                    "reason": abstain_reason,
                    "state": page_char_report.get("state"),
                    "fonts": [
                        item.get("resource")
                        for item in page_char_report.get("fonts", [])
                        if item.get("material_loss")
                    ],
                }
                if recovery_candidate is not None:
                    abstain_details["recovery_reason"] = (
                        recovery_candidate.reason)
                character_uncertain_pages += 1
                stripped = ""
            if usable:
                layout_result = None
                if self.layout:
                    from .pdf_layout import build_layout
                    if (selected_engine == PDF_ENGINE and recovered_meta is None
                            and page is not None):
                        layout_result = build_layout(
                            page, stripped, max_chars=self.max_output_chars)
                    else:
                        from .pdf_layout import LayoutResult
                        layout_result = LayoutResult(
                            "abstained", "selected_text_has_no_aligned_geometry")
                    layout_page_records.append({"page": page_number,
                                                **layout_result.summary()})
                    page_diagnostics.append(Diagnostic(
                        "PDF_LAYOUT", "PDF geometric ordering evaluated",
                        Severity.INFO if layout_result.status == "ordered"
                        else Severity.WARNING, "extract", locator=locator,
                        details={"page": page_number,
                                 **layout_result.summary()}))
                if total_chars + len(stripped) > self.max_output_chars:
                    return fail(
                        "RESOURCE_LIMIT",
                        "PDF exceeds configured output character limit",
                        {"max_output_chars": self.max_output_chars,
                         "page": page_number},
                    )
                total_chars += len(stripped)
                counts["text"] += 1
                texts[page_number] = stripped
                if layout_result is not None and layout_result.status == "ordered":
                    from .pdf_layout import BBOX_SPACE
                    children = []
                    for line_index, line in enumerate(layout_result.lines, 1):
                        line_locator = f"{locator}:line[{line_index}]"
                        provenance = _page_provenance(
                            record, line_locator, page_number, selected_version,
                            rotation, selected_engine, recovered_meta,
                            source_repair_lineage)
                        children.append(Block(
                            stable_block_id(record.document_id, line_locator),
                            "pdf_line", line.text,
                            (Provenance(
                                provenance.source_id,
                                provenance.source_revision,
                                provenance.locator,
                                page=page_number, bbox=line.bbox,
                                bbox_space=BBOX_SPACE, extractor="pdf",
                                extractor_version="1.0",
                                attributes=provenance.attributes),),
                            page=page_number, locator=line_locator,
                            attributes={"column": line.column,
                                        "source_indexes": list(line.source_indexes)}))
                    blocks.append(Block(
                        stable_block_id(record.document_id, locator),
                        PDF_PAGE_KIND, None,
                        (_page_provenance(
                            record, locator, page_number, selected_version,
                            rotation, selected_engine, recovered_meta,
                            source_repair_lineage),),
                        tuple(children), page=page_number, locator=locator,
                        attributes={"layout_policy": "pdf-layout-1",
                                    "page_width": float(page.cropbox.width),
                                    "page_height": float(page.cropbox.height)}))
                else:
                    blocks.append(_page_block(
                        record, locator, page_number, stripped, selected_version,
                        rotation, selected_engine, recovered_meta,
                        source_repair_lineage,
                    ))
                page_record: dict[str, object] = {
                    "page": page_number, "status": "text",
                    "characters": len(stripped), "has_images": None,
                    "rotation": rotation, "reason": None,
                    **({"engine": selected_engine} if self.fallback_backends
                       else {}),
                }
                if recovered_meta is not None:
                    page_record["recovered"] = True
                    page_record["recovery"] = {
                        "policy_version": recovered_meta["policy_version"],
                        "resolver_version": recovered_meta["engine_version"],
                        "maps": recovered_meta["maps"],
                        "evidence_sha256":
                            recovered_meta["evidence_sha256"],
                    }
                if layout_result is not None:
                    page_record["layout"] = layout_result.summary()
                pages.append(page_record)
                continue

            if abstained:
                counts["uncertain"] += 1
                blocks.append(_partial_page_block(
                    record, locator, page_number, "uncertain",
                    abstain_reason, None, engine_version, rotation,
                    source_repair_lineage,
                ))
                page_diagnostics.append(Diagnostic(
                    abstain_code, abstain_message, Severity.WARNING,
                    "extract", locator=locator,
                    details=abstain_details or {
                        "page": page_number, "reason": abstain_reason,
                    },
                ))
                pages.append({"page": page_number, "status": "uncertain",
                              "characters": 0, "has_images": None,
                              "rotation": rotation,
                              "reason": abstain_reason})
                continue

            try:
                evidence = _page_evidence(page, DictionaryObject, NullObject)
            except (LimitReachedError, DependencyError, RecursionError,
                    MemoryError):
                raise
            except Exception:
                evidence = {"has_images": False, "has_content": None,
                            "has_text_ops": False, "uncertain": True}
            has_images = evidence["has_images"]
            has_content = evidence["has_content"]
            if evidence["uncertain"]:
                status = "uncertain"
                reason = "page_evidence_failed"
                code = "PDF_PAGE_UNCERTAIN"
                severity = Severity.WARNING
                message = "PDF page content could not be classified safely"
            elif has_images:
                status = "image_only"
                reason = "image_without_text"
                code = "PDF_PAGE_IMAGE_ONLY"
                severity = Severity.WARNING
                message = "PDF page has images but no extractable text layer"
            elif stripped:
                status = "uncertain"
                reason = "unusable_text_characters"
                code = "PDF_PAGE_UNCERTAIN"
                severity = Severity.WARNING
                message = "PDF page text contains no usable characters"
            elif not has_content:
                status = "empty"
                reason = None
                code = "PDF_PAGE_EMPTY"
                severity = Severity.INFO
                message = "PDF page is empty and has no text layer content"
            elif evidence["has_text_ops"]:
                status = "uncertain"
                reason = "text_operators_without_text"
                code = "PDF_PAGE_UNCERTAIN"
                severity = Severity.WARNING
                message = "PDF page has text operators without usable text"
            else:
                status = "vector_only"
                reason = "vector_without_text"
                code = "PDF_PAGE_VECTOR_ONLY"
                severity = Severity.WARNING
                message = "PDF page has vector content but no text layer"

            counts[status] += 1
            if status != "empty":
                blocks.append(_partial_page_block(
                    record, locator, page_number, status, reason, has_images,
                    engine_version, rotation, source_repair_lineage,
                ))
            page_diagnostics.append(Diagnostic(
                code, message, severity, "extract", locator=locator,
                details={
                    "page": page_number,
                    "status": status,
                    "characters": 0,
                    "has_images": has_images,
                    "rotation": rotation,
                    "reason": reason,
                },
            ))
            pages.append({
                "page": page_number, "status": status,
                "characters": 0, "has_images": has_images,
                "rotation": rotation, "reason": reason,
            })

        element_result = None
        if self.elements:
            from .pdf_elements import classify_pages
            element_result = classify_pages(tuple(blocks), record.document_id)
            blocks = list(element_result.blocks)
        structure_result = None
        if self.structure:
            from mason.data.normalization.pdf_structure import structure_pages
            structure_result = structure_pages(tuple(blocks), record.document_id)
            blocks = list(structure_result.blocks)
        material_missing = (counts["image_only"] + counts["vector_only"]
                            + counts["uncertain"] + counts["failed"])
        character_report = inspector.report() if inspector is not None else None
        recovery_report = None
        if recovery_module is not None:
            recovery_report = recovery_module.build_recovery_report(
                recovery_page_records)
        coverage = {
            "schema_version": ("1.6" if self.elements else
                               "1.5" if self.structure else
                               "1.4" if self.layout else
                               "1.3" if self.character_recovery else
                               "1.2" if self.character_diagnostics else
                               "1.1" if self.fallback_backends
                               else PDF_COVERAGE_SCHEMA_VERSION),
            "engine": PDF_ENGINE,
            "engine_version": engine_version,
            "mode": PDF_MODE,
            "policy_version": PDF_POLICY_VERSION,
            "total_pages": total_pages,
            "pages_with_text": counts["text"],
            "pages_empty": counts["empty"],
            "pages_image_only": counts["image_only"],
            "pages_vector_only": counts["vector_only"],
            "pages_uncertain": counts["uncertain"],
            "pages_failed": counts["failed"],
            "pages_without_text": total_pages - counts["text"],
            "complete": material_missing == 0,
            "partial": material_missing > 0,
            "pages": pages,
        }
        if self.fallback_backends:
            coverage["fallback"] = {
                "policy": "pdf-fallback-1", "attempted_pages": fallback_reports,
            }
        if self.layout:
            coverage["layout"] = {
                "policy_version": "pdf-layout-1",
                "pages_ordered": sum(item["status"] == "ordered"
                                     for item in layout_page_records),
                "pages_abstained": sum(item["status"] == "abstained"
                                       for item in layout_page_records),
                "pages": layout_page_records,
            }
        if structure_result is not None:
            coverage["structure"] = structure_result.summary()
        if element_result is not None:
            coverage["elements"] = element_result.summary()
        character_diagnostics: list[Diagnostic] = []
        if character_report is not None:
            summary = character_report["summary"]
            assert isinstance(summary, dict)
            coverage["characters"] = {
                "schema_version": character_report["schema_version"],
                "policy_version": character_report["policy_version"],
                "pages_inspected": summary["pages_inspected"],
                "pages_with_material_loss": summary["pages_with_material_loss"],
                "states": summary["states"],
                "truncated": summary["truncated"],
                "limit_reached": summary["limit_reached"],
            }
            if recovery_report is not None:
                recovered_pages = {
                    int(item["page"]) for item in recovery_page_records
                    if item.get("status") == "recovered"
                    and isinstance(item.get("page"), int)
                }
                unresolved_material = sum(
                    1 for page in character_report.get("pages", [])
                    if page.get("material_loss")
                    and page.get("page") not in recovered_pages
                )
                coverage["characters"]["pages_recovered"] = int(
                    recovery_report["summary"]["pages_recovered"])
                coverage["characters"][
                    "pages_with_unresolved_material_loss"
                ] = unresolved_material
                coverage["recovery"] = {
                    "schema_version": recovery_report["schema_version"],
                    "policy_version": recovery_report["policy_version"],
                    "resolver_version": recovery_report["resolver_version"],
                    "embedded_parser_version": recovery_report[
                        "embedded_parser_version"],
                    "supported_maps": recovery_report["supported_maps"],
                    "dependencies": recovery_report["dependencies"],
                    "limits": recovery_report["limits"],
                    "summary": recovery_report["summary"],
                }
                severity_warning = bool(
                    unresolved_material or summary["limit_reached"])
            else:
                severity_warning = bool(
                    summary["pages_with_material_loss"]
                    or summary["limit_reached"])
            severity = (Severity.WARNING if severity_warning
                        else Severity.INFO)
            character_diagnostics.append(Diagnostic(
                "PDF_CHARACTER_DIAGNOSTICS",
                "PDF character mapping diagnostics recorded",
                severity, "extract",
                details={"characters": character_report},
            ))
            if summary["limit_reached"]:
                character_diagnostics.append(Diagnostic(
                    "PDF_CHARACTER_INSPECTION_LIMIT",
                    "PDF character inspection budget was exhausted",
                    Severity.WARNING, "extract",
                    details={
                        "pages_inspected": summary["pages_inspected"],
                        "fonts_inspected": summary["fonts_inspected"],
                        "truncated": summary["truncated"],
                    },
                ))
            if recovery_report is not None:
                recovery_summary = recovery_report["summary"]
                recovery_severity = (
                    Severity.WARNING
                    if recovery_summary["pages_abstained"]
                    or recovery_summary["limit_reached"]
                    else Severity.INFO
                )
                character_diagnostics.append(Diagnostic(
                    "PDF_CHARACTER_RECOVERY",
                    "PDF deterministic character recovery evaluated",
                    recovery_severity, "extract",
                    details={"recovery": recovery_report},
                ))
        if counts["text"] == 0:
            if counts["failed"] == total_pages:
                code = "DOCUMENT_CORRUPTED"
                message = "PDF pages could not be parsed"
            elif character_uncertain_pages:
                code = "PDF_CHARACTER_MAPPING_UNCERTAIN"
                message = "PDF character mapping could not accept any text page"
            else:
                code = "PDF_NO_TEXT_LAYER"
                message = "PDF has no extractable text layer"
            diagnostics = (Diagnostic(
                code, message, Severity.ERROR, "extract",
                details={"coverage": coverage},
            ), *((repair_diag,) if repair_diag is not None else ()),
                *character_diagnostics, *page_diagnostics)
            return ExtractionResult(ExtractionState.FAILED,
                                    diagnostics=diagnostics)

        partial = material_missing > 0
        diagnostics_list: list[Diagnostic] = [Diagnostic(
            "PDF_COVERAGE",
            "PDF extraction coverage recorded",
            Severity.INFO,
            "extract",
            details={"coverage": coverage},
        )]
        if repair_diag is not None:
            diagnostics_list.append(repair_diag)
        diagnostics_list.extend(character_diagnostics)
        diagnostics_list.extend(page_diagnostics)
        if structure_result is not None:
            diagnostics_list.append(Diagnostic(
                "PDF_STRUCTURE", "PDF paragraph and layer decisions recorded",
                Severity.WARNING if structure_result.pages_abstained else Severity.INFO,
                "extract", details={"structure": structure_result.summary()}))
        if element_result is not None:
            diagnostics_list.append(Diagnostic(
                "PDF_ELEMENTS", "PDF text elements classified",
                Severity.WARNING if element_result.uncertain else Severity.INFO,
                "extract", details={"elements": element_result.summary()}))
            if element_result.uncertain:
                diagnostics_list.append(Diagnostic(
                    "PDF_ELEMENT_UNCERTAIN",
                    "PDF element candidates retained as source text",
                    Severity.WARNING, "extract",
                    details={"count": len(element_result.uncertain)}))
        if partial:
            diagnostics_list.append(Diagnostic(
                "PDF_PARTIAL_EXTRACTION",
                "PDF has pages without usable text",
                Severity.WARNING,
                "extract",
                details={
                    "total_pages": total_pages,
                    "pages_with_text": counts["text"],
                    "pages_image_only": counts["image_only"],
                    "pages_vector_only": counts["vector_only"],
                    "pages_uncertain": counts["uncertain"],
                    "pages_failed": counts["failed"],
                },
            ))
        diagnostics = tuple(diagnostics_list)
        blocks_tuple = tuple(blocks)
        digest = derived_digest(blocks_tuple)
        config = self._configuration(engine_version, repair_context)
        revision_id = "r-" + canonical_sha256({
            "project": record.project_id,
            "source_id": record.source_id,
            "source": record.source_sha256,
            "source_revision": record.source_revision,
            "document": record.document_id,
            "extractor": self.name,
            "version": self.version,
            "config": config,
            "derived": digest,
        })
        revision = DocumentRevision(
            document_id=record.document_id,
            revision_id=revision_id,
            source_id=record.source_id,
            source_revision=record.source_revision,
            source_sha256=record.source_sha256,
            derived_sha256=digest,
            extractor_name=self.name,
            extractor_version=self.version,
            ir_schema_version="1.1",
            config_sha256=config,
        )
        document = Document(record.project_id, revision, blocks_tuple,
                            diagnostics, partial=partial)
        return ExtractionResult(
            ExtractionState.PARTIAL if partial else ExtractionState.COMPLETE,
            document,
            diagnostics,
        )
