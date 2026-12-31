"""Extracción local de HTML y XHTML a DocumentIR, sin red ni ejecución.

HTML se analiza con ``html.parser`` de la biblioteca estándar y un árbol
acotado con reglas explícitas de cierre implícito. XHTML se analiza como XML
estricto con ``xml.parsers.expat`` rechazando DTD, declaraciones de entidades y
referencias externas. Ambos caminos construyen el mismo árbol de bloques
``DocumentIR`` 1.1; el contenido excluido por política se cuenta sin registrar
su texto y nunca se ejecuta JavaScript, CSS, recursos ni enlaces.
"""
from __future__ import annotations

import codecs
from dataclasses import dataclass
import re
import sys
from urllib.parse import urlsplit

from mason.contracts import DocumentRevision, canonical_sha256
from mason.data.document import (Block, Diagnostic, Document, ExtractionResult,
    ExtractionState, Provenance, Severity, derived_digest, stable_block_id)

HTML_PARSER_NAME = "html.parser"
XHTML_PARSER_NAME = "xml.parsers.expat"
HTML_PARSER_PROFILE = "stdlib-html-tree-1.0"
XHTML_PARSER_PROFILE = "expat-safe-xml-1.0"
POLICY_VERSION = "1.0"
PROFILE_DOCUMENT = "document"
PROFILE_ARTICLE = "article"
SUPPORTED_PROFILES = (PROFILE_DOCUMENT, PROFILE_ARTICLE)
DOCUMENT_RULES_VERSION = "document-conservative-1.0"
ARTICLE_RULES_VERSION = "article-1.0"

DEFAULT_MAX_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_NODES = 100_000
DEFAULT_MAX_DEPTH = 64
DEFAULT_MAX_ATTRIBUTES = 64
DEFAULT_MAX_ATTRIBUTE_CHARS = 4096
DEFAULT_MAX_ENTITIES = 100_000
DEFAULT_MAX_OUTPUT_CHARS = 16 * 1024 * 1024
DEFAULT_MAX_LINK_CHARS = 4096

_HTML_SPACE = re.compile(r"[ \t\r\n\f]+")
_ENTITY_REF = re.compile(
    r"&(?:#[xX][0-9A-Fa-f]{1,6}|#[0-9]{1,7}|[A-Za-z][A-Za-z0-9]{0,31});"
)
_SAFE_LANGUAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$")
_LANGUAGE_CLASS = re.compile(r"^(?:language|lang)-(.+)$")
_INTEGER = re.compile(r"^[+-]?[0-9]{1,9}$")
_XML_ENCODING = re.compile(
    r"^\s*<\?xml\b[^>]*\bencoding\s*=\s*(['\"])([^'\"]+)\1",
    re.IGNORECASE,
)

_VOID = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})
_P_CLOSERS = frozenset({
    "address", "article", "aside", "blockquote", "details", "div", "dl",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hgroup", "hr", "main", "menu", "nav", "ol",
    "p", "pre", "section", "table", "ul",
})
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_OPTIONAL_END_TAGS = frozenset({
    "html", "head", "body", "p", "li", "dt", "dd", "option", "optgroup",
    "tr", "td", "th", "thead", "tbody", "tfoot", "colgroup", "rt", "rp",
})

# Elementos que nunca aportan texto visible o son recursos/controles activos.
_EXCLUDED_TAGS = {
    "script": "script",
    "style": "style",
    "template": "template",
    "iframe": "embedded",
    "frame": "embedded",
    "frameset": "embedded",
    "object": "embedded",
    "embed": "embedded",
    "applet": "embedded",
    "canvas": "embedded",
    "svg": "embedded",
    "audio": "media",
    "video": "media",
    "source": "media",
    "track": "media",
    "head": "head",
    "title": "metadata",
    "meta": "metadata",
    "link": "metadata",
    "base": "metadata",
    "button": "control",
    "input": "control",
    "select": "control",
    "option": "control",
    "optgroup": "control",
    "textarea": "control",
    "datalist": "control",
    "progress": "control",
    "meter": "control",
    "output": "control",
}
_ARTICLE_EXCLUDED_TAGS = {
    "nav": "article_nav",
    "aside": "article_aside",
    "header": "article_chrome",
    "footer": "article_chrome",
    "form": "article_form",
    "menu": "article_menu",
    "noscript": "article_noscript",
}
_ARTICLE_EXCLUDED_ROLES = frozenset({
    "navigation", "banner", "contentinfo", "complementary", "search",
    "menu", "menubar", "toolbar",
})
_ARTICLE_NOISE_TOKENS = frozenset({
    "nav", "navigation", "menu", "menubar", "breadcrumb", "breadcrumbs",
    "site-header", "site-footer", "cookie-banner", "cookie-notice",
    "sidebar", "skip-link",
})
_NOTE_ROLES = frozenset({"doc-footnote", "doc-endnote", "note"})
_NOTE_TOKENS = frozenset({
    "note", "footnote", "endnote", "rearnote", "doc-footnote",
    "doc-endnote",
})
_AMBIGUOUS_HIDDEN_TOKENS = frozenset({
    "hidden", "visually-hidden", "sr-only", "d-none", "invisible",
})
_KNOWN_TAGS = frozenset({
    "html", "head", "title", "base", "link", "meta", "style", "body",
    "article", "section", "nav", "aside", "header", "footer", "address",
    "main", "div", "p", "hr", "pre", "blockquote", "ol", "ul", "li", "dl",
    "dt", "dd", "figure", "figcaption", "table", "caption", "colgroup",
    "col", "thead", "tbody", "tfoot", "tr", "td", "th", "form", "fieldset",
    "legend", "label", "input", "button", "select", "datalist", "optgroup",
    "option", "textarea", "output", "progress", "meter", "details",
    "summary", "dialog", "menu", "h1", "h2", "h3", "h4", "h5", "h6", "a",
    "em", "strong", "small", "mark", "abbr", "cite", "q", "dfn", "time",
    "code", "kbd", "samp", "var", "sub", "sup", "i", "b", "u", "s", "span",
    "br", "wbr", "img", "picture", "source", "iframe", "object", "embed",
    "param", "video", "audio", "track", "canvas", "map", "area", "svg",
    "math", "script", "noscript", "template", "slot", "bdi", "bdo", "ruby",
    "rt", "rp", "data", "del", "ins", "s", "strike", "tt", "center", "font",
    "big", "nobr", "applet", "frame", "frameset", "plaintext", "xmp",
})
_BLOCK_TAGS = frozenset({
    "html", "body", "head", "address", "article", "aside", "blockquote",
    "details", "dialog", "div", "dl", "dt", "dd", "fieldset", "figcaption",
    "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header",
    "hgroup", "hr", "li", "main", "menu", "nav", "noscript", "ol", "p",
    "pre", "section", "table", "tbody", "td", "tfoot", "th", "thead", "tr",
    "ul", "caption", "legend", "summary", "center", "plaintext", "xmp",
    "math",
})


class _ResourceLimit(Exception):
    def __init__(self, limit: str) -> None:
        super().__init__(limit)
        self.limit = limit


class _XmlUnsafe(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _XmlMalformed(Exception):
    def __init__(self, line: int | None = None, column: int | None = None) -> None:
        super().__init__("xml_parse_error")
        self.line = line
        self.column = column


class _EmptyDocument(Exception):
    pass


@dataclass(slots=True)
class _Element:
    tag: str
    attrs: dict[str, str]
    children: list[object]


def _failure(code: str, message: str, details: dict | None = None,
             stage: str = "extract") -> ExtractionResult:
    return ExtractionResult(
        ExtractionState.FAILED,
        diagnostics=(Diagnostic(code, message, Severity.ERROR, stage,
                                details=details or {}),),
    )


def _append_text(parent: _Element, text: str) -> bool:
    """Añade texto fusionando nodos adyacentes; devuelve True si creó nodo."""
    if not text:
        return False
    if parent.children and isinstance(parent.children[-1], str):
        parent.children[-1] += text
        return False
    parent.children.append(text)
    return True


def _local_name(name: str) -> str:
    if "}" in name:
        name = name.rsplit("}", 1)[-1]
    elif ":" in name:
        name = name.rsplit(":", 1)[-1]
    return name


def _sanitize_destination(value: object, max_chars: int) -> tuple[str | None, str | None]:
    if type(value) is not str or not value:
        return None, "empty"
    if len(value) > max_chars:
        return None, "too_long"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None, "control_character"
    scheme = urlsplit(value).scheme.lower()
    if scheme and scheme not in {"http", "https", "mailto"}:
        return None, "unsupported_scheme"
    return value, None


def _style_hides(value: str) -> bool:
    """Detecta solo declaraciones inline exactas display:none/visibility:hidden."""
    for declaration in value.split(";"):
        if ":" not in declaration:
            continue
        prop, raw = declaration.split(":", 1)
        prop = prop.strip().lower()
        raw = raw.strip().lower()
        if "!" in raw:
            raw = raw.split("!", 1)[0].strip()
        if prop == "display" and raw == "none":
            return True
        if prop == "visibility" and raw in {"hidden", "collapse"}:
            return True
    return False


def _hidden_reason(element: _Element) -> str | None:
    if "hidden" in element.attrs:
        return "hidden_attribute"
    aria = element.attrs.get("aria-hidden")
    if type(aria) is str and aria.strip().lower() == "true":
        return "aria_hidden"
    if "inert" in element.attrs:
        return "inert"
    style = element.attrs.get("style")
    if type(style) is str and _style_hides(style):
        return "inline_style"
    return None


def _attribute_tokens(element: _Element, name: str) -> set[str]:
    value = element.attrs.get(name)
    if type(value) is not str:
        return set()
    return {token for token in re.split(r"\s+", value.strip().lower()) if token}


def _is_note_element(element: _Element) -> bool:
    role = element.attrs.get("role")
    if type(role) is str and role.strip().lower() in _NOTE_ROLES:
        return True
    if _attribute_tokens(element, "class") & _NOTE_TOKENS:
        return True
    epub_type = element.attrs.get("epub:type")
    if type(epub_type) is str:
        tokens = {t for t in epub_type.strip().lower().split() if t}
        if tokens & _NOTE_TOKENS:
            return True
    return False


def _ambiguous_hidden(element: _Element) -> bool:
    if _attribute_tokens(element, "class") & _AMBIGUOUS_HIDDEN_TOKENS:
        return True
    identifier = element.attrs.get("id")
    if type(identifier) is str and identifier.strip().lower() in _AMBIGUOUS_HIDDEN_TOKENS:
        return True
    return False


def _excluded_reason(element: _Element, ancestors: tuple[str, ...],
                     profile: str) -> tuple[str, str] | None:
    hidden = _hidden_reason(element)
    if hidden is not None:
        return hidden, "hidden"
    tag = element.tag
    if tag in _EXCLUDED_TAGS:
        return tag, _EXCLUDED_TAGS[tag]
    if profile == PROFILE_ARTICLE:
        if tag in _ARTICLE_EXCLUDED_TAGS:
            if tag == "aside" and _is_note_element(element):
                pass
            elif (tag in {"header", "footer"}
                  and ("article" in ancestors or "main" in ancestors)
                  and not _is_note_element(element)):
                pass
            elif (tag in {"header", "footer"} and _is_note_element(element)):
                pass
            else:
                return tag, _ARTICLE_EXCLUDED_TAGS[tag]
        role = element.attrs.get("role")
        if type(role) is str and role.strip().lower() in _ARTICLE_EXCLUDED_ROLES:
            return "role", "article_role"
        tokens = _attribute_tokens(element, "class")
        if tokens & _ARTICLE_NOISE_TOKENS:
            return "class", "article_class"
        identifier = element.attrs.get("id")
        if type(identifier) is str and identifier.strip().lower() in _ARTICLE_NOISE_TOKENS:
            return "id", "article_class"
    return None


def _parse_html_dom(text: str, limits: "HtmlExtractor") -> tuple[_Element, dict[str, int]]:
    from html.parser import HTMLParser

    malformed = {"stray_end_tags": 0, "unclosed_elements": 0, "invalid_declarations": 0}

    class _Builder(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.root = _Element("#document", {}, [])
            self.stack = [self.root]
            self.nodes = 1

        def _clean_attrs(self, attrs) -> dict[str, str]:
            if len(attrs) > limits.max_attributes:
                raise _ResourceLimit("max_attributes")
            result: dict[str, str] = {}
            for name, value in attrs:
                name = (name or "").lower()
                if not name:
                    malformed["invalid_declarations"] += 1
                    continue
                text = "" if value is None else value
                if type(text) is not str:
                    text = str(text)
                if len(text) > limits.max_attribute_chars:
                    raise _ResourceLimit("max_attribute_chars")
                result[name] = text
            if len(result) > limits.max_attributes:
                raise _ResourceLimit("max_attributes")
            return result

        def _find_open(self, tags: frozenset[str] | set[str],
                       stops: frozenset[str] = frozenset()) -> int:
            for index in range(len(self.stack) - 1, 0, -1):
                current = self.stack[index].tag
                if current in tags:
                    return index
                if current in stops:
                    return -1
            return -1

        def _close_open(self, index: int) -> None:
            if index > 0:
                del self.stack[index:]

        def _auto_close(self, tag: str) -> None:
            if tag in _P_CLOSERS:
                self._close_open(self._find_open(frozenset({"p"})))
            if tag in _HEADINGS:
                self._close_open(self._find_open(_HEADINGS))
            elif tag == "li":
                self._close_open(self._find_open(frozenset({"li"}),
                                                 frozenset({"ul", "ol"})))
            elif tag in {"dt", "dd"}:
                self._close_open(self._find_open(frozenset({"dt", "dd"}),
                                                 frozenset({"dl"})))
            elif tag in {"td", "th"}:
                self._close_open(self._find_open(frozenset({"td", "th"}),
                                                 frozenset({"tr", "table"})))
            elif tag == "tr":
                self._close_open(self._find_open(frozenset({"tr"}),
                                                 frozenset({"table"})))
            elif tag in {"thead", "tbody", "tfoot"}:
                self._close_open(self._find_open(
                    frozenset({"thead", "tbody", "tfoot"}),
                    frozenset({"table"})))
            elif tag == "option":
                self._close_open(self._find_open(frozenset({"option"}),
                                                 frozenset({"select", "datalist"})))

        def _push_node(self, tag: str, attrs, *, self_closing: bool) -> None:
            tag = tag.lower()
            if not self_closing:
                self._auto_close(tag)
            node = _Element(tag, self._clean_attrs(attrs), [])
            self.nodes += 1
            if self.nodes > limits.max_nodes:
                raise _ResourceLimit("max_nodes")
            self.stack[-1].children.append(node)
            if tag not in _VOID and not self_closing:
                self.stack.append(node)
                if len(self.stack) - 1 > limits.max_depth:
                    raise _ResourceLimit("max_depth")

        def handle_starttag(self, tag, attrs):
            self._push_node(tag, attrs, self_closing=False)

        def handle_startendtag(self, tag, attrs):
            self._push_node(tag, attrs, self_closing=True)

        def handle_endtag(self, tag):
            tag = (tag or "").lower()
            if tag in _VOID:
                return
            for index in range(len(self.stack) - 1, 0, -1):
                if self.stack[index].tag == tag:
                    del self.stack[index:]
                    return
            malformed["stray_end_tags"] += 1

        def handle_data(self, data):
            if not data:
                return
            if _append_text(self.stack[-1], data):
                self.nodes += 1
                if self.nodes > limits.max_nodes:
                    raise _ResourceLimit("max_nodes")

        def handle_comment(self, data):
            return

        def handle_decl(self, decl):
            if decl.strip().lower().startswith("doctype"):
                return
            malformed["invalid_declarations"] += 1

        def handle_pi(self, data):
            return

        def unknown_decl(self, data):
            malformed["invalid_declarations"] += 1

    builder = _Builder()
    try:
        builder.feed(text)
        builder.close()
    except _ResourceLimit:
        raise
    except Exception as exc:  # el parser estándar puede lanzar en entradas raras
        raise _XmlMalformed() from exc
    for node in builder.stack[1:]:
        if node.tag not in _OPTIONAL_END_TAGS:
            malformed["unclosed_elements"] += 1
    return builder.root, malformed


def _parse_xml_dom(text: str, limits: "HtmlExtractor") -> _Element:
    import xml.parsers.expat as expat

    match = _XML_ENCODING.match(text[:512])
    if match and match.group(2).strip().lower().replace("_", "-") not in {"utf-8", "utf8"}:
        raise _XmlMalformed(None, None)
    root = _Element("#document", {}, [])
    stack = [root]
    depth = 0
    nodes = 1

    def forbidden(*args):
        raise _XmlUnsafe("forbidden_xml_declaration")

    def start_element(name, attrs):
        nonlocal depth, nodes
        depth += 1
        if depth > limits.max_depth:
            raise _ResourceLimit("max_depth")
        if len(attrs) > limits.max_attributes:
            raise _ResourceLimit("max_attributes")
        clean: dict[str, str] = {}
        for key, value in attrs.items():
            if len(value) > limits.max_attribute_chars:
                raise _ResourceLimit("max_attribute_chars")
            if "}" in key:
                namespace, local = key.rsplit("}", 1)
                if (local.lower() == "type"
                        and "idpf.org/2007/ops" in namespace):
                    clean["epub:type"] = value
                    continue
            clean[_local_name(key).lower()] = value
        node = _Element(_local_name(name).lower(), clean, [])
        nodes += 1
        if nodes > limits.max_nodes:
            raise _ResourceLimit("max_nodes")
        stack[-1].children.append(node)
        stack.append(node)

    def end_element(name):
        nonlocal depth
        depth -= 1
        if len(stack) > 1:
            stack.pop()

    def characters(data):
        nonlocal nodes
        if not data:
            return
        if _append_text(stack[-1], data):
            nodes += 1
            if nodes > limits.max_nodes:
                raise _ResourceLimit("max_nodes")

    parser = expat.ParserCreate(namespace_separator="}")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = forbidden
    parser.EntityDeclHandler = forbidden
    parser.ExternalEntityRefHandler = forbidden
    parser.NotationDeclHandler = forbidden
    parser.UnparsedEntityDeclHandler = forbidden
    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.CharacterDataHandler = characters
    try:
        parser.Parse(text.encode("utf-8"), True)
    except (_ResourceLimit, _XmlUnsafe):
        raise
    except expat.ExpatError as exc:
        raise _XmlMalformed(getattr(exc, "lineno", None),
                            getattr(exc, "offset", None)) from exc
    except ValueError as exc:
        raise _XmlMalformed() from exc
    elements = [child for child in root.children if isinstance(child, _Element)]
    if len(elements) != 1 or elements[0].tag != "html":
        raise _XmlMalformed()
    return root


class _Converter:
    def __init__(self, record, *, extractor_name: str, profile: str,
                 max_depth: int, max_output_chars: int,
                 max_link_chars: int) -> None:
        self.record = record
        self.document_id = record.document_id
        self.extractor_name = extractor_name
        self.profile = profile
        self.max_depth = max_depth
        self.max_output_chars = max_output_chars
        self.max_link_chars = max_link_chars
        self.output_chars = 0
        self.excluded: dict[str, int] = {}
        self.ambiguous_visibility = 0
        self.unsafe_destination = 0
        self.destination_too_long = 0
        self.images_without_alt = 0
        self.empty_omitted = 0
        self.table_spans = 0
        self.unknown_elements = 0
        self.math_unsupported = 0

    def note_excluded(self, reason: str) -> None:
        self.excluded[reason] = self.excluded.get(reason, 0) + 1

    def _ensure_depth(self, depth: int) -> None:
        if depth > self.max_depth:
            raise _ResourceLimit("max_depth")

    def _locator(self, path: str) -> str:
        return f"html:{path or 'root'}"

    def _prov(self, locator: str) -> Provenance:
        return Provenance(
            self.record.source_id, self.record.source_revision, locator,
            extractor=self.extractor_name, extractor_version="1.0",
        )

    def _leaf(self, kind: str, text: str, path: str, attrs: dict | None,
              depth: int) -> Block | None:
        if not text:
            return None
        self._ensure_depth(depth)
        self.output_chars += len(text)
        if self.output_chars > self.max_output_chars:
            raise _ResourceLimit("max_output_chars")
        locator = self._locator(path)
        return Block(
            stable_block_id(self.document_id, locator), kind, text,
            (self._prov(locator),), locator=locator,
            attributes=attrs or {},
        )

    def _container(self, kind: str, children: list[Block], path: str,
                   attrs: dict | None, depth: int) -> Block | None:
        if not children:
            return None
        self._ensure_depth(depth)
        locator = self._locator(path)
        return Block(
            stable_block_id(self.document_id, locator), kind, None,
            (self._prov(locator),), children=tuple(children), locator=locator,
            attributes=attrs or {},
        )

    def _check_element(self, element: _Element,
                       ancestors: tuple[str, ...]) -> bool:
        excluded = _excluded_reason(element, ancestors, self.profile)
        if excluded is not None:
            reason, category = excluded
            self.note_excluded(category)
            return False
        if _ambiguous_hidden(element):
            self.ambiguous_visibility += 1
        if element.tag not in _KNOWN_TAGS:
            self.unknown_elements += 1
        return True

    def _append_plain(self, segments: list[dict], text: str) -> None:
        if not text:
            return
        collapsed = _HTML_SPACE.sub(" ", text)
        if not collapsed:
            return
        if segments and segments[-1]["kind"] == "inline_text":
            previous = segments[-1]["text"]
            if previous.endswith(" ") and collapsed.startswith(" "):
                collapsed = collapsed[1:]
            if not collapsed:
                return
            segments[-1]["text"] = previous + collapsed
        else:
            segments.append({"kind": "inline_text", "text": collapsed,
                             "attributes": {}})

    def _append_break(self, segments: list[dict]) -> None:
        if segments and segments[-1]["kind"] == "inline_text":
            segments[-1]["text"] += "\n"
        else:
            segments.append({"kind": "inline_text", "text": "\n",
                             "attributes": {}})

    def _append_segment(self, segments: list[dict], kind: str, text: str,
                        attrs: dict) -> None:
        if not text:
            return
        segments.append({"kind": kind, "text": text, "attributes": attrs})

    def _trim_segments(self, segments: list[dict]) -> list[dict]:
        cleaned = [item for item in segments if item.get("text")]
        while cleaned and cleaned[0]["kind"] == "inline_text":
            cleaned[0]["text"] = cleaned[0]["text"].lstrip(" \t\r\n\f")
            if cleaned[0]["text"]:
                break
            cleaned.pop(0)
        while cleaned and cleaned[-1]["kind"] == "inline_text":
            cleaned[-1]["text"] = cleaned[-1]["text"].rstrip(" \t\r\n\f")
            if cleaned[-1]["text"]:
                break
            cleaned.pop()
        return [item for item in cleaned if item.get("text")]

    def _collect_exact_text(self, element: _Element,
                            ancestors: tuple[str, ...]) -> str:
        parts: list[str] = []

        def visit(node: _Element, chain: tuple[str, ...]) -> None:
            for child in node.children:
                if isinstance(child, str):
                    parts.append(child)
                    continue
                if not self._check_element(child, chain):
                    continue
                if child.tag == "br":
                    parts.append("\n")
                    continue
                if child.tag == "img":
                    alt = child.attrs.get("alt")
                    if type(alt) is str and alt:
                        parts.append(alt)
                    else:
                        self.images_without_alt += 1
                    continue
                if child.tag in {"script", "style", "template"}:
                    continue
                visit(child, chain + (child.tag,))

        visit(element, ancestors + (element.tag,))
        return "".join(parts)

    def _collect_visible_text(self, element: _Element,
                              ancestors: tuple[str, ...]) -> str:
        segments: list[dict] = []

        def visit(node: _Element, chain: tuple[str, ...]) -> None:
            for child in node.children:
                if isinstance(child, str):
                    self._append_plain(segments, child)
                    continue
                if not self._check_element(child, chain):
                    continue
                tag = child.tag
                if tag == "br":
                    self._append_plain(segments, " ")
                    continue
                if tag == "img":
                    self._image(child, segments)
                    continue
                if tag == "math":
                    from .math_markup import mathml_dom_tokens
                    parsed = mathml_dom_tokens(child)
                    if parsed is None:
                        self.math_unsupported += 1
                    else:
                        self._append_plain(segments, parsed[0])
                    continue
                if tag == "code":
                    exact = self._collect_exact_text(child, chain)
                    if exact:
                        self._append_plain(segments, exact)
                    continue
                if tag in _BLOCK_TAGS:
                    if segments and not segments[-1]["text"].endswith((" ", "\n")):
                        self._append_plain(segments, " ")
                    visit(child, chain + (tag,))
                    if segments and not segments[-1]["text"].endswith((" ", "\n")):
                        self._append_plain(segments, " ")
                else:
                    visit(child, chain + (tag,))

        visit(element, ancestors + (element.tag,))
        trimmed = self._trim_segments(segments)
        return "".join(item["text"] for item in trimmed)

    def _image(self, element: _Element, segments: list[dict]) -> None:
        alt = element.attrs.get("alt")
        label = _HTML_SPACE.sub(" ", alt).strip() if type(alt) is str else ""
        if not label:
            self.images_without_alt += 1
            return
        src, reason = _sanitize_destination(element.attrs.get("src"),
                                            self.max_link_chars)
        attrs: dict[str, object] = {}
        if src is not None:
            attrs["src"] = src
        if reason == "too_long":
            self.destination_too_long += 1
        elif reason not in (None, "empty"):
            self.unsafe_destination += 1
        title = element.attrs.get("title")
        if type(title) is str and title:
            attrs["title"] = title
        self._append_segment(segments, "image", label, attrs)

    def _inline_segments(self, element: _Element,
                         ancestors: tuple[str, ...]) -> list[dict]:
        segments: list[dict] = []

        def visit(node: _Element, chain: tuple[str, ...]) -> None:
            for child in node.children:
                if isinstance(child, str):
                    self._append_plain(segments, child)
                    continue
                if not self._check_element(child, chain):
                    continue
                tag = child.tag
                if tag == "br":
                    self._append_break(segments)
                    continue
                if tag == "img":
                    self._image(child, segments)
                    continue
                if tag == "math":
                    from .math_markup import mathml_dom_tokens
                    parsed = mathml_dom_tokens(child)
                    if parsed is None:
                        self.math_unsupported += 1
                    else:
                        value, tokens = parsed
                        self._append_segment(segments, "math", value,
                                             {"representation": "mathml_tokens_1",
                                              "tokens": tokens})
                    continue
                if tag == "code":
                    exact = self._collect_exact_text(child, chain)
                    if exact:
                        self._append_segment(segments, "code_span", exact, {})
                    continue
                if tag == "a":
                    href, reason = _sanitize_destination(
                        child.attrs.get("href"), self.max_link_chars)
                    attrs: dict[str, object] = {}
                    if href is not None:
                        attrs["href"] = href
                    title = child.attrs.get("title")
                    if type(title) is str and title:
                        attrs["title"] = title
                    if reason == "too_long":
                        self.destination_too_long += 1
                    elif reason not in (None, "empty"):
                        self.unsafe_destination += 1
                    label = self._collect_visible_text(child, chain)
                    if label:
                        self._append_segment(segments, "link", label, attrs)
                    else:
                        self.empty_omitted += 1
                    continue
                if tag in _BLOCK_TAGS:
                    if segments and not segments[-1]["text"].endswith((" ", "\n")):
                        self._append_plain(segments, " ")
                    visit(child, chain + (tag,))
                    if segments and not segments[-1]["text"].endswith((" ", "\n")):
                        self._append_plain(segments, " ")
                else:
                    visit(child, chain + (tag,))

        visit(element, ancestors + (element.tag,))
        return self._trim_segments(segments)

    def _make_inline_block(self, kind: str, attrs: dict, segments: list[dict],
                           path: str, depth: int) -> Block | None:
        if not segments:
            self.empty_omitted += 1
            return None
        if len(segments) == 1 and segments[0]["kind"] == "inline_text":
            return self._leaf(kind, segments[0]["text"], path, attrs, depth)
        self._ensure_depth(depth)
        locator = self._locator(path)
        children: list[Block] = []
        child_depth = depth + 1
        self._ensure_depth(child_depth)
        for index, segment in enumerate(segments):
            child_locator = f"{locator}/i{index}"
            self.output_chars += len(segment["text"])
            if self.output_chars > self.max_output_chars:
                raise _ResourceLimit("max_output_chars")
            children.append(Block(
                stable_block_id(self.document_id, child_locator),
                segment["kind"], segment["text"],
                (self._prov(child_locator),),
                locator=child_locator,
                attributes=segment.get("attributes") or {},
            ))
        return Block(
            stable_block_id(self.document_id, locator), kind, None,
            (self._prov(locator),), children=tuple(children), locator=locator,
            attributes=attrs,
        )

    def _inline_element_block(self, kind: str, attrs: dict, element: _Element,
                              ancestors: tuple[str, ...], path: str,
                              depth: int) -> list[Block]:
        segments = self._inline_segments(element, ancestors)
        block = self._make_inline_block(kind, attrs, segments, path, depth)
        return [block] if block is not None else []

    def _code_language(self, element: _Element) -> str | None:
        candidates = [element.attrs.get("class")]
        for child in element.children:
            if isinstance(child, _Element) and child.tag == "code":
                candidates.append(child.attrs.get("class"))
                break
        for value in candidates:
            if type(value) is not str:
                continue
            for token in value.split():
                match = _LANGUAGE_CLASS.match(token.strip())
                if not match:
                    continue
                language = match.group(1)
                if _SAFE_LANGUAGE.fullmatch(language):
                    return language
        return None

    def _table_cell(self, cell: _Element, cell_path: str,
                    ancestors: tuple[str, ...], depth: int,
                    column: int) -> Block | None:
        attrs: dict[str, object] = {
            "column": column,
            "header": cell.tag == "th",
        }
        if "align" in cell.attrs:
            align = cell.attrs["align"].strip().lower()
            if align in {"left", "center", "right"}:
                attrs["align"] = align
        style = cell.attrs.get("style")
        if type(style) is str and "align" not in attrs:
            for declaration in style.split(";"):
                if ":" not in declaration:
                    continue
                prop, value = declaration.split(":", 1)
                if prop.strip().lower() == "text-align":
                    align = value.split("!", 1)[0].strip().lower()
                    if align in {"left", "center", "right"}:
                        attrs["align"] = align
                    break
        if cell.attrs.get("colspan") not in (None, "1") or cell.attrs.get("rowspan") not in (None, "1"):
            self.table_spans += 1
        segments = self._inline_segments(cell, ancestors)
        block = self._make_inline_block("table_cell", attrs, segments,
                                        cell_path, depth)
        return block

    def _table_rows(self, table: _Element, ancestors: tuple[str, ...],
                    table_path: str, depth: int) -> tuple[list[Block], list[Block]]:
        captions: list[Block] = []
        rows: list[Block] = []

        def collect_rows(container: _Element, chain: tuple[str, ...],
                         in_thead: bool, base_path: str) -> None:
            for index, child in enumerate(container.children):
                if isinstance(child, str):
                    continue
                if not self._check_element(child, chain):
                    continue
                child_path = f"{base_path}.{index}" if base_path else str(index)
                if child.tag == "caption" and container is table:
                    segments = self._inline_segments(child, chain)
                    caption = self._make_inline_block(
                        "paragraph", {}, segments, child_path, depth)
                    if caption is not None:
                        captions.append(caption)
                    continue
                if child.tag in {"thead", "tbody", "tfoot"}:
                    collect_rows(child, chain + (child.tag,),
                                 in_thead or child.tag == "thead", child_path)
                    continue
                if child.tag != "tr":
                    if child.tag in _BLOCK_TAGS:
                        # Contenido inesperado dentro de table: se conserva como
                        # párrafo solo si no es ruido/una fila válida.
                        if child.tag in {"caption"}:
                            continue
                        self.note_excluded("table_other")
                    continue
                row_depth = depth + 1
                self._ensure_depth(row_depth)
                cells: list[Block] = []
                column = 0
                has_header_cell = False
                for cell_index, cell in enumerate(child.children):
                    if isinstance(cell, str):
                        continue
                    if not self._check_element(cell, chain + ("tr",)):
                        continue
                    cell_path = f"{child_path}.{cell_index}"
                    if cell.tag not in {"td", "th"}:
                        continue
                    if cell.tag == "th":
                        has_header_cell = True
                    cell_block = self._table_cell(
                        cell, cell_path, chain + ("tr",), depth + 2, column)
                    if cell_block is not None:
                        cells.append(cell_block)
                    column += 1
                if not cells:
                    self.empty_omitted += 1
                    continue
                row_attrs = {
                    "header": bool(in_thead or has_header_cell),
                    "column_count": column,
                }
                row = self._container("table_row", cells, child_path,
                                      row_attrs, row_depth)
                if row is not None:
                    rows.append(row)

        collect_rows(table, ancestors + ("table",), False, table_path)
        return captions, rows

    def _element_block(self, element: _Element, ancestors: tuple[str, ...],
                       path: str, depth: int) -> list[Block]:
        tag = element.tag
        chain = ancestors + (tag,)
        if tag == "math":
            from .math_markup import mathml_dom_tokens
            parsed = mathml_dom_tokens(element)
            if parsed is None:
                self.math_unsupported += 1
                return []
            value, tokens = parsed
            item = self._leaf("equation", value, path,
                              {"representation": "mathml_tokens_1",
                               "tokens": tokens}, depth)
            return [item] if item is not None else []
        if tag in _HEADINGS:
            return self._inline_element_block(
                "heading", {"level": int(tag[1])}, element, ancestors, path,
                depth)
        if tag == "p":
            return self._inline_element_block(
                "paragraph", {}, element, ancestors, path, depth)
        if tag in {"dt", "dd"}:
            return self._inline_element_block(
                "paragraph", {}, element, ancestors, path, depth)
        if tag in {"address", "figcaption", "legend", "summary"}:
            return self._inline_element_block(
                "paragraph", {}, element, ancestors, path, depth)
        if tag == "pre":
            text = self._collect_exact_text(element, ancestors)
            if not text.strip():
                self.empty_omitted += 1
                return []
            attrs: dict[str, object] = {}
            language = self._code_language(element)
            if language is not None:
                attrs["language"] = language
            block = self._leaf("code", text, path, attrs, depth)
            return [block] if block is not None else []
        if tag == "blockquote":
            children = self._children_blocks(element, ancestors, path, depth + 1)
            block = self._container("blockquote", children, path, {}, depth)
            return [block] if block is not None else []
        if tag in {"ul", "ol"}:
            ordered = tag == "ol"
            attrs: dict[str, object] = {"ordered": ordered}
            if ordered:
                raw_start = element.attrs.get("start", "")
                start = 1
                if type(raw_start) is str and _INTEGER.fullmatch(raw_start.strip()):
                    try:
                        start = int(raw_start.strip())
                    except ValueError:
                        start = 1
                attrs["start"] = start
            items: list[Block] = []
            for index, child in enumerate(element.children):
                if isinstance(child, str):
                    if child.strip():
                        # Texto suelto dentro de una lista: se conserva en un
                        # elemento de lista sintético para no perder contenido.
                        synthetic_path = f"{path}/t{index}"
                        synthetic = self._inline_element_block(
                            "paragraph", {}, _Element("span", {}, [child]),
                            ancestors + (tag,), synthetic_path, depth + 2)
                        item = self._container("list_item", synthetic,
                                               synthetic_path, {}, depth + 1)
                        if item is not None:
                            items.append(item)
                    continue
                child_path = f"{path}.{index}"
                if not self._check_element(child, ancestors + (tag,)):
                    continue
                child_ancestors = ancestors + (tag,)
                if child.tag != "li":
                    child_depth = depth + 1
                    blocks = self._element_block(child, child_ancestors,
                                                 child_path, child_depth)
                    item = self._container("list_item", blocks, child_path,
                                           {}, depth + 1)
                    if item is not None:
                        items.append(item)
                    continue
                blocks = self._children_blocks(
                    child, ancestors + (tag,), child_path, depth + 2)
                item = self._container("list_item", blocks, child_path, {},
                                       depth + 1)
                if item is None:
                    self.empty_omitted += 1
                    continue
                items.append(item)
            block = self._container("list", items, path, attrs, depth)
            return [block] if block is not None else []
        if tag == "table":
            captions, rows = self._table_rows(element, ancestors, path, depth)
            table = self._container("table", rows, path, {}, depth)
            result = list(captions)
            if table is not None:
                result.append(table)
            else:
                self.empty_omitted += 1
            return result
        if tag in {"hr", "br"}:
            self.empty_omitted += 1
            return []
        if tag == "img":
            segments: list[dict] = []
            self._image(element, segments)
            block = self._make_inline_block("paragraph", {}, segments, path,
                                            depth)
            return [block] if block is not None else []
        if tag in {"html", "body", "main", "article", "section", "div",
                   "header", "footer", "nav", "aside", "figure", "form",
                   "fieldset", "details", "dialog", "menu", "hgroup",
                   "noscript", "center", "plaintext", "xmp"}:
            return self._children_blocks(element, ancestors, path, depth)
        if tag in {"caption"}:
            return self._inline_element_block(
                "paragraph", {}, element, ancestors, path, depth)
        # Nodo desconocido o contenedor no listado: conserva sus hijos en orden.
        return self._children_blocks(element, ancestors, path, depth)

    def _children_blocks(self, container: _Element,
                         ancestors: tuple[str, ...], path: str,
                         depth: int) -> list[Block]:
        blocks: list[Block] = []
        pending: list[object] = []
        synthetic_count = 0

        def flush_inline() -> None:
            nonlocal pending, synthetic_count
            if not pending:
                return
            wrapper = _Element("#inline", {}, pending)
            segments = self._inline_segments(wrapper, ancestors + (container.tag,))
            pending = []
            if not segments:
                return
            synthetic_path = f"{path or 'root'}/t{synthetic_count}"
            synthetic_count += 1
            block = self._make_inline_block(
                "paragraph", {}, segments, synthetic_path, depth)
            if block is not None:
                blocks.append(block)

        for index, child in enumerate(container.children):
            child_path = f"{path}.{index}" if path else str(index)
            if isinstance(child, str):
                pending.append(child)
                continue
            if not self._check_element(child, ancestors + (container.tag,)):
                if child.tag in _BLOCK_TAGS:
                    flush_inline()
                continue
            if child.tag in _BLOCK_TAGS:
                flush_inline()
                blocks.extend(self._element_block(
                    child, ancestors + (container.tag,), child_path, depth))
            else:
                pending.append(child)
        flush_inline()
        return blocks

    def convert(self, root: _Element) -> list[Block]:
        blocks = self._children_blocks(root, (), "", 1)
        if not blocks:
            raise _EmptyDocument()
        return blocks


@dataclass(frozen=True, slots=True)
class HtmlExtractor:
    max_bytes: int = DEFAULT_MAX_BYTES
    max_nodes: int = DEFAULT_MAX_NODES
    max_depth: int = DEFAULT_MAX_DEPTH
    max_attributes: int = DEFAULT_MAX_ATTRIBUTES
    max_attribute_chars: int = DEFAULT_MAX_ATTRIBUTE_CHARS
    max_entities: int = DEFAULT_MAX_ENTITIES
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS
    max_link_chars: int = DEFAULT_MAX_LINK_CHARS
    profile: str = PROFILE_DOCUMENT
    name = "html"
    version = "1.0"
    formats = ("html",)
    parser_name = HTML_PARSER_NAME
    parser_profile = HTML_PARSER_PROFILE
    format_kind = "html"

    def __post_init__(self) -> None:
        for field_name in (
            "max_bytes", "max_nodes", "max_depth", "max_attributes",
            "max_attribute_chars", "max_entities", "max_output_chars",
            "max_link_chars",
        ):
            value = getattr(self, field_name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{field_name} must be a positive integer")
        if self.profile not in SUPPORTED_PROFILES:
            raise ValueError("unsupported HTML profile")

    def available(self) -> bool:
        return True

    def configuration(self) -> dict[str, object]:
        return {
            "parser": self.parser_name,
            "parser_profile": self.parser_profile,
            "format": self.format_kind,
            "profile": self.profile,
            "policy_version": POLICY_VERSION,
            "document_rules": DOCUMENT_RULES_VERSION,
            "article_rules": ARTICLE_RULES_VERSION,
            "max_bytes": self.max_bytes,
            "max_nodes": self.max_nodes,
            "max_depth": self.max_depth,
            "max_attributes": self.max_attributes,
            "max_attribute_chars": self.max_attribute_chars,
            "max_entities": self.max_entities,
            "max_output_chars": self.max_output_chars,
            "max_link_chars": self.max_link_chars,
        }

    def _parser_version(self) -> str:
        python_version = ".".join(str(part) for part in sys.version_info[:3])
        if self.format_kind == "xhtml":
            import xml.parsers.expat as expat
            return f"{getattr(expat, 'EXPAT_VERSION', 'unknown')};python-{python_version}"
        return f"python-{python_version}"

    def extract(self, source) -> ExtractionResult:
        raw = source.content
        if len(raw) > self.max_bytes:
            return _failure("TEXT_SIZE_LIMIT", "HTML/XHTML exceeds configured byte limit",
                            stage="extract")
        if not raw:
            return _failure("EMPTY_TEXT", "Empty HTML/XHTML cannot form a document")
        record = source.record
        if record.document_id is None:
            return _failure("DOCUMENT_ID_REQUIRED", "Source requires a document ID",
                            stage="source")
        if raw.startswith(codecs.BOM_UTF8):
            codec = "utf-8-sig"
            evidence = "bom"
        else:
            codec = "utf-8"
            evidence = "strict_utf8"
        try:
            text = raw.decode(codec, errors="strict")
        except UnicodeDecodeError as exc:
            return _failure("DECODE_ERROR", "HTML/XHTML is not valid UTF-8",
                            {"offset": exc.start, "codec": exc.encoding}, "decode")
        bad = next(((i, ord(c)) for i, c in enumerate(text)
                    if (ord(c) < 32 and c not in "\n\r\t\f")
                    or 0x7F <= ord(c) <= 0x9F), None)
        if bad:
            return _failure("BINARY_CONTROL",
                            "Unexpected control character in HTML/XHTML",
                            {"offset": bad[0], "codepoint": bad[1]}, "decode")
        if not text:
            return _failure("EMPTY_TEXT", "Empty HTML/XHTML cannot form a document")
        diagnostics: list[Diagnostic] = [
            Diagnostic("TEXT_CODEC", "HTML/XHTML decoded strictly as UTF-8",
                       Severity.INFO, "decode",
                       details={"codec": codec, "evidence": evidence}),
        ]
        cr_count = text.count("\r")
        if cr_count:
            before = len(text)
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            diagnostics.append(Diagnostic(
                "NEWLINES_NORMALIZED", "CRLF and CR normalized to LF",
                Severity.INFO, "normalize",
                details={"count": cr_count, "before_length": before,
                         "after_length": len(text)},
            ))
        entity_count = len(_ENTITY_REF.findall(text))
        if entity_count > self.max_entities:
            return _failure("RESOURCE_LIMIT", "HTML/XHTML entity references exceed limit",
                            {"limit": "max_entities", "max": self.max_entities},
                            "parse")
        try:
            if self.format_kind == "xhtml":
                root = _parse_xml_dom(text, self)
                malformed = {"stray_end_tags": 0, "unclosed_elements": 0,
                             "invalid_declarations": 0}
            else:
                root, malformed = _parse_html_dom(text, self)
        except _ResourceLimit as exc:
            return _failure("RESOURCE_LIMIT", "HTML/XHTML resource limit exceeded",
                            {"limit": exc.limit, "max": getattr(self, exc.limit)},
                            "parse")
        except _XmlUnsafe:
            return _failure("XML_UNSAFE",
                            "XHTML DTD or entity declaration is forbidden",
                            {"reason": "forbidden_xml_declaration"}, "parse")
        except _XmlMalformed as exc:
            details: dict[str, object] = {"reason": "xml_parse_error"}
            if exc.line is not None:
                details["line"] = exc.line
            if exc.column is not None:
                details["column"] = exc.column
            message = ("XHTML is not well-formed strict XML"
                       if self.format_kind == "xhtml"
                       else "HTML parser could not process input")
            return _failure("DOCUMENT_CORRUPTED", message, details, "parse")
        try:
            converter = _Converter(
                record, extractor_name=self.name, profile=self.profile,
                max_depth=self.max_depth,
                max_output_chars=self.max_output_chars,
                max_link_chars=self.max_link_chars,
            )
            blocks_list = converter.convert(root)
        except _ResourceLimit as exc:
            return _failure("RESOURCE_LIMIT", "HTML/XHTML resource limit exceeded",
                            {"limit": exc.limit, "max": getattr(self, exc.limit)},
                            "convert")
        except _EmptyDocument:
            return _failure(
                "EMPTY_TEXT",
                "HTML/XHTML has no extractable text outside configured policy",
                {"profile": self.profile}, "convert",
            )
        blocks = tuple(blocks_list)
        if malformed["stray_end_tags"] or malformed["unclosed_elements"] or malformed["invalid_declarations"]:
            diagnostics.append(Diagnostic(
                "HTML_MALFORMED_RECOVERED",
                "Malformed HTML was recovered with explicit structure diagnostics",
                Severity.WARNING, "parse",
                details=dict(malformed),
            ))
        if converter.excluded:
            diagnostics.append(Diagnostic(
                "HTML_EXCLUDED_CONTENT",
                "HTML elements excluded by policy were counted without text",
                Severity.INFO, "convert",
                details={"profile": self.profile,
                         "counts": dict(sorted(converter.excluded.items()))},
            ))
        if converter.ambiguous_visibility:
            diagnostics.append(Diagnostic(
                "HTML_VISIBILITY_AMBIGUOUS",
                "Ambiguous hidden markers were preserved for review",
                Severity.WARNING, "convert",
                details={"count": converter.ambiguous_visibility},
            ))
        if converter.unsafe_destination or converter.destination_too_long:
            diagnostics.append(Diagnostic(
                "HTML_UNSAFE_DESTINATION",
                "Unsafe or oversized link/image destination was omitted",
                Severity.WARNING, "convert",
                details={"unsafe": converter.unsafe_destination,
                         "too_long": converter.destination_too_long},
            ))
        if converter.images_without_alt:
            diagnostics.append(Diagnostic(
                "HTML_IMAGE_WITHOUT_ALT",
                "Image without explicit alternative text was recorded",
                Severity.INFO, "convert",
                details={"count": converter.images_without_alt},
            ))
        if converter.empty_omitted:
            diagnostics.append(Diagnostic(
                "HTML_EMPTY_BLOCK_OMITTED",
                "Empty or non-textual element produced no IR block",
                Severity.INFO, "convert",
                details={"count": converter.empty_omitted},
            ))
        if converter.table_spans:
            diagnostics.append(Diagnostic(
                "HTML_TABLE_SPANS_NOT_EXPANDED",
                "Table span attributes are recorded but not expanded in views",
                Severity.INFO, "convert",
                details={"count": converter.table_spans},
            ))
        if converter.unknown_elements:
            diagnostics.append(Diagnostic(
                "HTML_UNKNOWN_ELEMENTS_PRESERVED",
                "Unmapped elements were traversed preserving their child text",
                Severity.INFO, "convert",
                details={"count": converter.unknown_elements},
            ))
        if converter.math_unsupported:
            diagnostics.append(Diagnostic(
                "HTML_MATH_UNSUPPORTED",
                "Math markup outside the literal token subset was omitted",
                Severity.WARNING, "convert",
                details={"count": converter.math_unsupported},
            ))
        leaf_replacement = sum(
            (leaf.text or "").count("\ufffd")
            for block in blocks for leaf in block.leaves()
        )
        source_replacement = text.count("\ufffd")
        if source_replacement:
            diagnostics.append(Diagnostic(
                "REPLACEMENT_CHARACTER", "Source contains replacement character",
                Severity.WARNING, "decode",
                details={"offset": text.index("\ufffd"),
                         "count": source_replacement},
            ))
        elif leaf_replacement:
            diagnostics.append(Diagnostic(
                "HTML_INVALID_CHARACTER_REFERENCE",
                "Invalid numeric character reference was decoded as replacement",
                Severity.WARNING, "parse",
                details={"count": leaf_replacement},
            ))
        parser_version = self._parser_version()
        diagnostics.append(Diagnostic(
            "HTML_PARSED", "HTML/XHTML parsed into ordered IR blocks",
            Severity.INFO, "parse",
            details={
                "parser": self.parser_name,
                "parser_version": parser_version,
                "parser_profile": self.parser_profile,
                "format": self.format_kind,
                "policy_version": POLICY_VERSION,
                "rules_version": (ARTICLE_RULES_VERSION
                                  if self.profile == PROFILE_ARTICLE
                                  else DOCUMENT_RULES_VERSION),
                "profile": self.profile,
                "blocks": len(blocks),
                "entity_references": entity_count,
            },
        ))
        incomplete = source_replacement > 0
        digest = derived_digest(blocks)
        config = canonical_sha256({
            **self.configuration(),
            "parser_version": parser_version,
            "extractor": self.name,
            "extractor_version": self.version,
        })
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
        document = Document(
            record.project_id, revision, blocks, tuple(diagnostics),
            partial=incomplete,
        )
        return ExtractionResult(
            ExtractionState.PARTIAL if incomplete else ExtractionState.COMPLETE,
            document, tuple(diagnostics),
        )


@dataclass(frozen=True, slots=True)
class XhtmlExtractor(HtmlExtractor):
    name = "xhtml"
    version = "1.0"
    formats = ("xhtml",)
    parser_name = XHTML_PARSER_NAME
    parser_profile = XHTML_PARSER_PROFILE
    format_kind = "xhtml"
