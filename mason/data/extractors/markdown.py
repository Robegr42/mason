"""Extracción local de Markdown a DocumentIR, sin red ni ejecución de HTML.

El adaptador usa markdown-it-py sobre un perfil versionado CommonMark + tablas
GFM. El parser solo construye tokens; el HTML incrustado se conserva como texto
literal con diagnóstico y nunca se renderiza ni se ejecuta. Los límites son
explícitos antes y durante la conversión a bloques.
"""
from __future__ import annotations

import codecs
from dataclasses import dataclass, field
import math
import re
from urllib.parse import urlsplit

from mason.contracts import DocumentRevision, canonical_sha256
from mason.data.document import (Block, Diagnostic, Document, ExtractionResult,
    ExtractionState, Provenance, Severity, derived_digest, stable_block_id)

PARSER_NAME = "markdown-it-py"
PARSER_PROFILE = "commonmark-gfm-tables-1.0"
SUPPORTED_TABLE_PROFILES = ("gfm",)
SUPPORTED_FRONTMATTER_PROFILES = ("yaml", "none")
DEFAULT_MAX_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_NODES = 100_000
DEFAULT_MAX_DEPTH = 32
DEFAULT_MAX_OUTPUT_CHARS = 16 * 1024 * 1024
DEFAULT_MAX_FRONTMATTER_BYTES = 64 * 1024
DEFAULT_MAX_LINK_CHARS = 4096

_SAFE_LANGUAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$")
_BLOCK_TYPES = {
    "heading_open": "heading",
    "paragraph_open": "paragraph",
    "bullet_list_open": "list",
    "ordered_list_open": "list",
    "list_item_open": "list_item",
    "blockquote_open": "blockquote",
    "table_open": "table",
    "tr_open": "table_row",
    "th_open": "table_cell",
    "td_open": "table_cell",
}
_IGNORED_OPEN = {"thead_open", "tbody_open"}
_IGNORED_CLOSE = {"thead_close", "tbody_close"}


def _failure(code: str, message: str, details: dict | None = None,
             stage: str = "extract") -> ExtractionResult:
    return ExtractionResult(
        ExtractionState.FAILED,
        diagnostics=(Diagnostic(code, message, Severity.ERROR, stage,
                                details=details or {}),),
    )


def _finite_number(value: object) -> bool:
    return type(value) in (int, float) and not (type(value) is float and not math.isfinite(value))


def _json_safe(value: object, *, depth: int = 0, counter: list[int] | None = None) -> object:
    """Convierte YAML seguro en JSON sin objetos ejecutables ni fechas opacas."""
    if counter is None:
        counter = [0]
    counter[0] += 1
    if counter[0] > 1000 or depth > 32:
        raise ValueError("frontmatter too large or deep")
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("non-finite number")
        return value
    if type(value) in (list, tuple):
        return [_json_safe(item, depth=depth + 1, counter=counter) for item in value]
    if type(value) is dict:
        result = {}
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError("frontmatter keys must be strings")
            result[key] = _json_safe(item, depth=depth + 1, counter=counter)
        return result
    # PyYAML SafeLoader may build dates/timestamps; keep them as ISO strings.
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat) and type(value).__module__ in ("datetime", "date"):
        return isoformat()
    raise ValueError(f"unsupported frontmatter value type: {type(value).__name__}")


def _parse_frontmatter_yaml(raw: str) -> tuple[dict, str | None]:
    """Parsea YAML acotado sin anclas, alias, tags arbitrarios ni claves duplicadas."""
    try:
        import yaml
        from yaml.events import AliasEvent
    except ModuleNotFoundError:
        return {}, "dependency_missing"

    class _StrictLoader(yaml.SafeLoader):
        def compose_node(self, parent, index):
            if self.check_event(AliasEvent):
                raise yaml.constructor.ConstructorError(
                    None, None, "YAML aliases are not allowed",
                    self.peek_event().start_mark)
            event = self.peek_event()
            if getattr(event, "anchor", None) is not None:
                raise yaml.constructor.ConstructorError(
                    None, None, "YAML anchors are not allowed", event.start_mark)
            return super().compose_node(parent, index)

        def construct_mapping(self, node, deep=False):
            if not isinstance(node, yaml.MappingNode):
                raise yaml.constructor.ConstructorError(
                    None, None, "expected a mapping node", node.start_mark)
            mapping = {}
            for key_node, value_node in node.value:
                key = self.construct_object(key_node, deep=deep)
                if type(key) is not str:
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping", node.start_mark,
                        "mapping keys must be strings", key_node.start_mark)
                if key == "<<":
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping", node.start_mark,
                        "YAML merge keys are not allowed", key_node.start_mark)
                if key in mapping:
                    raise yaml.constructor.ConstructorError(
                        "while constructing a mapping", node.start_mark,
                        f"duplicate key {key!r}", key_node.start_mark)
                mapping[key] = self.construct_object(value_node, deep=deep)
            return mapping

    try:
        loaded = yaml.load(raw, Loader=_StrictLoader)
        if loaded is None:
            loaded = {}
        if not isinstance(loaded, dict):
            return {}, "frontmatter_not_mapping"
        safe = _json_safe(loaded)
        if not isinstance(safe, dict):
            return {}, "frontmatter_not_mapping"
        return safe, None
    except ModuleNotFoundError:
        return {}, "dependency_missing"
    except (yaml.YAMLError, ValueError, RecursionError, TypeError) as exc:
        return {}, type(exc).__name__


def _split_frontmatter(text: str, max_bytes: int) -> tuple[str | None, str, int, str | None]:
    """Devuelve (raw, body, consumed_lines, error_code) para frontmatter '---'."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return None, text, 0, None
    close = None
    for index in range(1, len(lines)):
        if lines[index].rstrip("\r\n") in ("---", "..."):
            close = index
            break
    if close is None:
        return None, text, 0, None
    raw = "".join(lines[1:close])
    if len(raw.encode("utf-8")) > max_bytes:
        return raw, "", close + 1, "MARKDOWN_FRONTMATTER_TOO_LARGE"
    body = "".join(lines[close + 1:])
    return raw, body, close + 1, None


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


def _align_from_style(style: object) -> str | None:
    if type(style) is not str:
        return None
    lowered = style.lower().replace(" ", "")
    if "text-align:center" in lowered:
        return "center"
    if "text-align:right" in lowered:
        return "right"
    if "text-align:left" in lowered:
        return "left"
    return None


@dataclass
class _Node:
    kind: str
    text: str | None = None
    attributes: dict = field(default_factory=dict)
    children: list["_Node"] = field(default_factory=list)
    lines: tuple[int, int] | None = None
    locator: str | None = None


@dataclass
class _Builder:
    kind: str
    attributes: dict = field(default_factory=dict)
    children: list[_Node] = field(default_factory=list)
    text: str | None = None
    lines: tuple[int, int] | None = None
    has_content: bool = False
    column_count: int = 0
    header: bool = False


@dataclass(frozen=True, slots=True)
class MarkdownExtractor:
    max_bytes: int = DEFAULT_MAX_BYTES
    max_nodes: int = DEFAULT_MAX_NODES
    max_depth: int = DEFAULT_MAX_DEPTH
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS
    max_frontmatter_bytes: int = DEFAULT_MAX_FRONTMATTER_BYTES
    max_link_chars: int = DEFAULT_MAX_LINK_CHARS
    frontmatter: str = "yaml"
    table_profile: str = "gfm"
    name = "markdown"
    version = "1.0"
    formats = ("markdown",)

    def __post_init__(self) -> None:
        for name in ("max_bytes", "max_nodes", "max_depth", "max_output_chars",
                     "max_frontmatter_bytes", "max_link_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.frontmatter not in SUPPORTED_FRONTMATTER_PROFILES:
            raise ValueError("unsupported frontmatter profile")
        if self.table_profile not in SUPPORTED_TABLE_PROFILES:
            raise ValueError("unsupported table profile")

    def available(self) -> bool:
        try:
            import markdown_it  # noqa: F401
            import yaml  # noqa: F401
        except ModuleNotFoundError:
            return False
        return True

    def configuration(self) -> dict[str, object]:
        return {
            "parser": PARSER_NAME,
            "parser_profile": PARSER_PROFILE,
            "table_profile": self.table_profile,
            "frontmatter": self.frontmatter,
            "max_bytes": self.max_bytes,
            "max_nodes": self.max_nodes,
            "max_depth": self.max_depth,
            "max_output_chars": self.max_output_chars,
            "max_frontmatter_bytes": self.max_frontmatter_bytes,
            "max_link_chars": self.max_link_chars,
        }

    def extract(self, source) -> ExtractionResult:
        raw = source.content
        if len(raw) > self.max_bytes:
            return _failure("TEXT_SIZE_LIMIT", "Markdown exceeds configured byte limit")
        if not raw:
            return _failure("EMPTY_TEXT", "Empty Markdown cannot form a document block")
        record = source.record
        if record.document_id is None:
            return _failure("DOCUMENT_ID_REQUIRED", "Source requires a document ID", stage="source")
        try:
            import markdown_it
            from markdown_it import MarkdownIt
        except ModuleNotFoundError:
            return _failure("DEPENDENCY_MISSING", "markdown-it-py is required for Markdown")
        try:
            from importlib.metadata import version as package_version
            parser_version = package_version(PARSER_NAME)
        except Exception:
            parser_version = "unknown"

        diagnostics: list[Diagnostic] = []
        if raw.startswith(codecs.BOM_UTF8):
            codec = "utf-8-sig"
            evidence = "bom"
        else:
            codec = "utf-8"
            evidence = "strict_utf8"
        try:
            text = raw.decode(codec, errors="strict")
        except UnicodeDecodeError as exc:
            return _failure("DECODE_ERROR", "Markdown is not valid UTF-8",
                            {"offset": exc.start, "codec": exc.encoding}, "decode")
        bad = next(((i, ord(c)) for i, c in enumerate(text)
                    if (ord(c) < 32 and c not in "\n\r\t\f")
                    or 0x7F <= ord(c) <= 0x9F), None)
        if bad:
            return _failure("BINARY_CONTROL", "Unexpected control character in Markdown",
                            {"offset": bad[0], "codepoint": bad[1]}, "decode")
        diagnostics.append(Diagnostic(
            "TEXT_CODEC", "Markdown decoded strictly as UTF-8", Severity.INFO,
            "decode", details={"codec": codec, "evidence": evidence},
        ))
        cr_count = text.count("\r")
        if cr_count:
            before = len(text)
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            diagnostics.append(Diagnostic(
                "NEWLINES_NORMALIZED", "CRLF and CR normalized to LF", Severity.INFO,
                "normalize",
                details={"count": cr_count, "before_length": before,
                         "after_length": len(text)},
            ))
        if not text:
            return _failure("EMPTY_TEXT", "Empty Markdown cannot form a document block")

        root_nodes: list[_Node] = []
        body_offset = 0
        frontmatter_raw = None
        if self.frontmatter == "yaml":
            frontmatter_raw, body, body_offset, fm_error = _split_frontmatter(
                text, self.max_frontmatter_bytes)
            if fm_error == "MARKDOWN_FRONTMATTER_TOO_LARGE":
                return _failure("RESOURCE_LIMIT", "Frontmatter exceeds configured byte limit",
                                {"limit": "max_frontmatter_bytes",
                                 "max": self.max_frontmatter_bytes}, "frontmatter")
            if frontmatter_raw is not None:
                metadata, parse_error = _parse_frontmatter_yaml(frontmatter_raw)
                if parse_error == "dependency_missing":
                    return _failure("DEPENDENCY_MISSING", "PyYAML is required for frontmatter")
                if frontmatter_raw:
                    attrs = {"format": "yaml", "valid": parse_error is None}
                    if parse_error is None:
                        attrs["metadata"] = metadata
                    root_nodes.append(_Node(
                        "frontmatter", frontmatter_raw, attrs,
                        lines=(1, body_offset),
                    ))
                if parse_error is None:
                    diagnostics.append(Diagnostic(
                        "MARKDOWN_FRONTMATTER", "YAML frontmatter parsed safely",
                        Severity.INFO, "frontmatter",
                        details={"keys": len(metadata)},
                    ))
                else:
                    diagnostics.append(Diagnostic(
                        "MARKDOWN_FRONTMATTER_INVALID",
                        "Invalid or unsupported frontmatter preserved as text",
                        Severity.WARNING, "frontmatter",
                        details={"reason": parse_error},
                    ))
        else:
            body = text
        if not body.strip():
            # Frontmatter alone is permitted if it produced a block.
            if not root_nodes:
                return _failure("EMPTY_TEXT", "Markdown has no extractable content")
            body = ""

        options = {
            "html": True,
            "linkify": False,
            "typographer": False,
            "breaks": False,
            # markdown-it consume varios niveles internos por bloque; dejamos
            # margen para que el límite de profundidad del IR sea el que decida.
            "maxNesting": max(100, min(1000, self.max_depth * 8)),
        }
        try:
            md = MarkdownIt("commonmark", options).enable("table")
            tokens = md.parse(body)
        except Exception as exc:
            return _failure("DOCUMENT_CORRUPTED", "Markdown parser rejected input",
                            {"error_type": type(exc).__name__}, "parse")
        node_count = 0
        for token in tokens:
            node_count += 1
            if token.children:
                node_count += len(token.children)
            if node_count > self.max_nodes:
                return _failure("RESOURCE_LIMIT", "Markdown token count exceeds limit",
                                {"limit": "max_nodes", "max": self.max_nodes}, "parse")

        counts = {
            "html_inline": 0, "html_block": 0, "unsafe_destination": 0,
            "destination_too_long": 0, "image_without_alt": 0,
            "unsupported_token": 0, "empty_block": 0, "language_omitted": 0,
        }
        output_chars = 0

        def add_output(node: _Node) -> None:
            nonlocal output_chars
            if node.text is not None:
                output_chars += len(node.text)

        def make_inline_block(kind: str, attributes: dict, segments: list[dict],
                              lines: tuple[int, int] | None) -> _Node | None:
            nonlocal output_chars
            if not segments:
                counts["empty_block"] += 1
                return None
            if len(segments) == 1 and segments[0]["kind"] == "text":
                text = segments[0]["text"]
                if not text:
                    counts["empty_block"] += 1
                    return None
                node = _Node(kind, text, dict(attributes), lines=lines)
                add_output(node)
                return node
            children: list[_Node] = []
            for segment in segments:
                text = segment["text"]
                if not text:
                    continue
                child_attrs = dict(segment.get("attributes", {}))
                child = _Node(segment["kind"], text, child_attrs, lines=lines)
                if segment["kind"] == "text":
                    child.kind = "inline_text"
                add_output(child)
                children.append(child)
            if not children:
                counts["empty_block"] += 1
                return None
            return _Node(kind, None, dict(attributes), children=children, lines=lines)

        def inline_segments(children, lines) -> list[dict]:
            segments: list[dict] = []
            link_stack: list[dict] = []

            def append_text(value: str) -> None:
                if not value:
                    return
                if link_stack:
                    link_stack[-1]["text"] += value
                    return
                if segments and segments[-1]["kind"] == "text":
                    segments[-1]["text"] += value
                else:
                    segments.append({"kind": "text", "text": value,
                                     "attributes": {}})

            for token in children:
                ctype = token.type
                if ctype == "text":
                    append_text(token.content)
                elif ctype == "code_inline":
                    if link_stack:
                        append_text(token.content)
                    elif token.content:
                        segments.append({"kind": "code_span",
                                         "text": token.content,
                                         "attributes": {}})
                    else:
                        counts["empty_block"] += 1
                elif ctype in ("softbreak", "hardbreak"):
                    append_text("\n")
                elif ctype == "html_inline":
                    counts["html_inline"] += 1
                    append_text(token.content)
                elif ctype == "link_open":
                    if not link_stack:
                        href, reason = _sanitize_destination(
                            token.attrGet("href"), self.max_link_chars)
                        attrs = {}
                        if href is not None:
                            attrs["href"] = href
                        title = token.attrGet("title")
                        if type(title) is str and title:
                            attrs["title"] = title
                        if reason == "too_long":
                            counts["destination_too_long"] += 1
                        elif reason is not None and reason != "empty":
                            counts["unsafe_destination"] += 1
                        link_stack.append({"kind": "link", "text": "",
                                           "attributes": attrs})
                elif ctype == "link_close":
                    if link_stack:
                        entry = link_stack.pop()
                        if entry["text"]:
                            segments.append({"kind": "link",
                                             "text": entry["text"],
                                             "attributes": entry["attributes"]})
                        else:
                            counts["empty_block"] += 1
                elif ctype == "image":
                    alt = token.content or ""
                    src, reason = _sanitize_destination(
                        token.attrGet("src"), self.max_link_chars)
                    attrs = {}
                    if src is not None:
                        attrs["src"] = src
                    title = token.attrGet("title")
                    if type(title) is str and title:
                        attrs["title"] = title
                    if reason == "too_long":
                        counts["destination_too_long"] += 1
                    elif reason is not None and reason != "empty":
                        counts["unsafe_destination"] += 1
                    if alt:
                        if link_stack:
                            append_text(alt)
                        else:
                            segments.append({"kind": "image", "text": alt,
                                             "attributes": attrs})
                    else:
                        counts["image_without_alt"] += 1
                elif ctype in ("em_open", "em_close", "strong_open", "strong_close",
                               "s_open", "s_close"):
                    continue
                elif ctype in ("text_special",):
                    append_text(token.content)
                else:
                    counts["unsupported_token"] += 1
            return segments

        stack: list[_Builder] = [_Builder("root")]
        stack[0].children = root_nodes if isinstance(root_nodes, list) else []
        root_children = stack[0].children
        body_lines = body.splitlines()
        # root_nodes may contain frontmatter; keep it as the first emitted node.
        for token in tokens:
            ttype = token.type
            lines = tuple(token.map) if token.map else None
            lines = (lines[0] + 1 + body_offset,
                     lines[1] + body_offset) if lines else None
            if ttype in _IGNORED_OPEN:
                continue
            if ttype in _IGNORED_CLOSE:
                continue
            if ttype in ("heading_open", "paragraph_open", "th_open", "td_open"):
                kind = _BLOCK_TYPES[ttype]
                attrs: dict = {}
                if kind == "heading":
                    level = int(token.tag[1:])
                    attrs["level"] = level
                elif kind == "table_cell":
                    row = next((b for b in reversed(stack) if b.kind == "table_row"), None)
                    column = row.column_count if row is not None else 0
                    if row is not None:
                        row.column_count += 1
                    attrs["column"] = column
                    attrs["header"] = ttype == "th_open"
                    align = _align_from_style(token.attrGet("style"))
                    if align is not None:
                        attrs["align"] = align
                    if ttype == "th_open" and row is not None:
                        row.header = True
                stack.append(_Builder(kind, attrs, lines=lines))
                if len(stack) - 1 > self.max_depth:
                    return _failure("RESOURCE_LIMIT",
                                    "Markdown block depth exceeds limit",
                                    {"limit": "max_depth",
                                     "max": self.max_depth}, "parse")
                continue
            if ttype in ("bullet_list_open", "ordered_list_open", "list_item_open",
                         "blockquote_open", "table_open", "tr_open"):
                kind = _BLOCK_TYPES[ttype]
                attrs = {}
                if kind == "list":
                    ordered = ttype == "ordered_list_open"
                    attrs["ordered"] = ordered
                    if ordered:
                        start = token.attrGet("start")
                        attrs["start"] = int(start) if start is not None else 1
                stack.append(_Builder(kind, attrs, lines=lines))
                if len(stack) - 1 > self.max_depth:
                    return _failure("RESOURCE_LIMIT",
                                    "Markdown block depth exceeds limit",
                                    {"limit": "max_depth",
                                     "max": self.max_depth}, "parse")
                continue
            if ttype == "inline":
                if not stack or stack[-1].kind not in ("heading", "paragraph", "table_cell"):
                    counts["unsupported_token"] += 1
                    continue
                builder = stack[-1]
                segments = inline_segments(token.children or [], lines)
                node = make_inline_block(builder.kind, builder.attributes, segments, builder.lines or lines)
                if node is not None:
                    builder.children.append(node)
                    builder.has_content = True
                continue
            if ttype in ("fence", "code_block"):
                if ttype == "fence":
                    attrs = {"fenced": True}
                    info = (token.info or "").strip()
                    if info:
                        language = info.split()[0]
                        if _SAFE_LANGUAGE.fullmatch(language):
                            attrs["language"] = language
                        else:
                            counts["language_omitted"] += 1
                else:
                    attrs = {"fenced": False}
                content = token.content
                if not content:
                    counts["empty_block"] += 1
                    continue
                node = _Node("code", content, attrs, lines=lines)
                add_output(node)
                stack[-1].children.append(node)
                continue
            if ttype == "hr":
                markup = token.markup or "---"
                original = markup
                if token.map and 0 <= token.map[0] < len(body_lines):
                    line = body_lines[token.map[0]].strip()
                    if line:
                        original = line
                node = _Node("thematic_break", original,
                             {"markup": markup}, lines=lines)
                add_output(node)
                stack[-1].children.append(node)
                continue
            if ttype == "html_block":
                counts["html_block"] += 1
                content = token.content.rstrip("\n")
                if not content:
                    counts["empty_block"] += 1
                    continue
                node = _Node("unknown", content, {"reason": "html"}, lines=lines)
                add_output(node)
                stack[-1].children.append(node)
                continue
            if ttype in ("heading_close", "paragraph_close", "th_close", "td_close",
                         "bullet_list_close", "ordered_list_close", "list_item_close",
                         "blockquote_close", "table_close", "tr_close"):
                if len(stack) <= 1:
                    continue
                builder = stack.pop()
                if builder.kind in ("heading", "paragraph", "table_cell"):
                    if not builder.has_content:
                        counts["empty_block"] += 1
                        continue
                    node = builder.children[0]
                else:
                    if not builder.children:
                        counts["empty_block"] += 1
                        continue
                    attrs = dict(builder.attributes)
                    if builder.kind == "table_row":
                        attrs["header"] = builder.header
                        attrs["column_count"] = builder.column_count
                    node = _Node(builder.kind, None, attrs,
                                 children=list(builder.children), lines=builder.lines)
                parent = stack[-1]
                parent.children.append(node)
                if parent.kind in ("heading", "paragraph", "table_cell"):
                    parent.has_content = True
                continue
            # Unknown structural token: preserve its content as unknown if present.
            counts["unsupported_token"] += 1
            content = getattr(token, "content", "") or ""
            if ttype not in ("inline",) and content:
                node = _Node("unknown", content, {"reason": "unsupported_token"}, lines=lines)
                add_output(node)
                stack[-1].children.append(node)

        if len(stack) != 1:
            return _failure("DOCUMENT_CORRUPTED", "Unbalanced Markdown token stream")

        if frontmatter_raw is not None:
            output_chars += len(frontmatter_raw)
        if output_chars > self.max_output_chars:
            return _failure("RESOURCE_LIMIT",
                            "Markdown output exceeds character limit",
                            {"limit": "max_output_chars",
                             "max": self.max_output_chars}, "parse")

        def check_tree(nodes: list[_Node], depth: int = 1) -> None:
            if depth > self.max_depth:
                raise _DepthLimit()
            for node in nodes:
                if node.children:
                    check_tree(node.children, depth + 1)

        # Build a fresh ordered root: frontmatter (if present) precedes parsed tokens.
        # stack root already contained frontmatter then parsed tokens.
        try:
            check_tree(root_children)
        except _DepthLimit:
            return _failure("RESOURCE_LIMIT", "Markdown block depth exceeds limit",
                            {"limit": "max_depth", "max": self.max_depth}, "parse")

        # Assign stable locators and convert to final blocks.
        def convert(node: _Node, path: str) -> Block:
            locator = f"md:{path}"
            node.locator = locator
            provenance_attrs = {}
            if node.lines is not None:
                provenance_attrs["line_start"] = node.lines[0]
                provenance_attrs["line_end"] = node.lines[1]
            provenance = Provenance(
                record.source_id, record.source_revision, locator,
                extractor=self.name, extractor_version=self.version,
                attributes=provenance_attrs,
            )
            children = tuple(convert(child, f"{path}.{index}")
                             for index, child in enumerate(node.children))
            text = node.text
            if children:
                text = None
            if text is None and not children:
                raise _EmptyBlock()
            if text is not None and not text:
                raise _EmptyBlock()
            return Block(
                stable_block_id(record.document_id, locator), node.kind, text,
                (provenance,), children=children, locator=locator,
                attributes=node.attributes,
            )

        try:
            blocks = tuple(
                convert(node, str(index))
                for index, node in enumerate(root_children)
            )
        except _EmptyBlock:
            return _failure("EMPTY_TEXT", "Markdown has no extractable content")
        if not blocks:
            return _failure("EMPTY_TEXT", "Markdown has no extractable content")

        if counts["html_inline"] or counts["html_block"]:
            diagnostics.append(Diagnostic(
                "MARKDOWN_HTML_AS_TEXT",
                "Embedded HTML was preserved as literal text and not executed",
                Severity.INFO, "parse",
                details={"inline": counts["html_inline"],
                         "blocks": counts["html_block"]},
            ))
        if counts["unsafe_destination"] or counts["destination_too_long"]:
            diagnostics.append(Diagnostic(
                "MARKDOWN_UNSAFE_DESTINATION",
                "Unsafe or oversized link/image destination was omitted",
                Severity.WARNING, "parse",
                details={"unsafe": counts["unsafe_destination"],
                         "too_long": counts["destination_too_long"]},
            ))
        if counts["image_without_alt"]:
            diagnostics.append(Diagnostic(
                "MARKDOWN_IMAGE_WITHOUT_ALT",
                "Image without textual alternative was recorded as diagnostic",
                Severity.INFO, "parse",
                details={"count": counts["image_without_alt"]},
            ))
        if counts["unsupported_token"]:
            diagnostics.append(Diagnostic(
                "MARKDOWN_UNSUPPORTED_TOKEN",
                "Markdown token without explicit IR mapping was handled conservatively",
                Severity.WARNING, "parse",
                details={"count": counts["unsupported_token"]},
            ))
        if counts["empty_block"]:
            diagnostics.append(Diagnostic(
                "MARKDOWN_EMPTY_BLOCK_OMITTED",
                "Empty Markdown syntax produced no text block",
                Severity.INFO, "parse",
                details={"count": counts["empty_block"]},
            ))
        if counts["language_omitted"]:
            diagnostics.append(Diagnostic(
                "MARKDOWN_LANGUAGE_FIELD_OMITTED",
                "Code fence info field was not a safe language token",
                Severity.INFO, "parse",
                details={"count": counts["language_omitted"]},
            ))
        diagnostics.append(Diagnostic(
            "MARKDOWN_PARSED", "Markdown parsed into ordered IR blocks",
            Severity.INFO, "parse",
            details={
                "parser": PARSER_NAME,
                "parser_version": parser_version,
                "profile": PARSER_PROFILE,
                "table_profile": self.table_profile,
                "frontmatter": self.frontmatter,
                "blocks": len(blocks),
            },
        ))
        incomplete = "\ufffd" in text
        if incomplete:
            diagnostics.append(Diagnostic(
                "REPLACEMENT_CHARACTER", "Source contains replacement character",
                Severity.WARNING, "decode",
                details={"offset": text.index("\ufffd")},
            ))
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


class _DepthLimit(Exception):
    pass


class _EmptyBlock(Exception):
    pass
