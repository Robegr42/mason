"""Bounded, local ZIP/XML helpers shared by structured book extractors."""
from __future__ import annotations

from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import PurePosixPath
import stat
import xml.etree.ElementTree as ET
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile

from mason.contracts import DocumentRevision, canonical_sha256
from mason.data.document import (Block, Diagnostic, Document, ExtractionResult,
    ExtractionState, Provenance, Severity, derived_digest, stable_block_id)


class ArchiveError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def failure(code: str) -> ExtractionResult:
    return ExtractionResult(ExtractionState.FAILED, diagnostics=(
        Diagnostic(code, "Structured archive cannot be extracted", Severity.ERROR, "extract"),))


@dataclass(frozen=True)
class ArchiveLimits:
    max_bytes: int = 32 * 1024 * 1024
    max_entries: int = 1000
    max_compressed: int = 32 * 1024 * 1024
    max_uncompressed: int = 64 * 1024 * 1024
    max_ratio: int = 100
    max_xml_bytes: int = 8 * 1024 * 1024
    max_xml_depth: int = 64

    def __post_init__(self):
        if any(type(getattr(self, name)) is not int or getattr(self, name) < 1
               for name in self.__dataclass_fields__):
            raise ValueError("archive limits must be positive integers")


class SafeArchive:
    def __init__(self, raw: bytes, limits: ArchiveLimits):
        if len(raw) > limits.max_bytes:
            raise ArchiveError("DOCUMENT_TOO_LARGE")
        self.limits = limits
        try:
            self.zip = ZipFile(BytesIO(raw))
            infos = self.zip.infolist()
            if len(infos) > limits.max_entries:
                raise ArchiveError("ARCHIVE_LIMIT_EXCEEDED")
            names = set()
            total = compressed = 0
            for info in infos:
                name = info.filename
                parts = name.split("/")
                if (not name or name.startswith("/") or "\\" in name or
                    any(p in ("", ".", "..") for p in parts[:-1]) or
                    ".." in parts or ":" in parts[0] or
                    stat.S_ISLNK(info.external_attr >> 16) or name in names):
                    raise ArchiveError("UNSAFE_ARCHIVE_PATH")
                names.add(name)
                total += info.file_size
                compressed += info.compress_size
                if (total > limits.max_uncompressed or compressed > limits.max_compressed or
                    info.file_size > limits.max_ratio * max(1, info.compress_size)):
                    raise ArchiveError("ARCHIVE_LIMIT_EXCEEDED")
                if info.flag_bits & 1:
                    raise ArchiveError("DOCUMENT_ENCRYPTED")
            self.names = names
        except (BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
            raise ArchiveError("DOCUMENT_CORRUPTED") from exc

    def read(self, name: str) -> bytes:
        if name not in self.names:
            raise ArchiveError("ARCHIVE_RESOURCE_MISSING")
        limit = min(self.limits.max_uncompressed, self.limits.max_xml_bytes
                    if name.lower().endswith((".xml", ".xhtml", ".rels", ".opf"))
                    else self.limits.max_uncompressed)
        try:
            with self.zip.open(name) as stream:
                data = stream.read(limit + 1)
                if len(data) > limit:
                    raise ArchiveError("ARCHIVE_LIMIT_EXCEEDED")
                return data
        except (BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
            raise ArchiveError("DOCUMENT_CORRUPTED") from exc

    def xml(self, name: str) -> ET.Element:
        return parse_xml_bytes(
            self.read(name),
            max_bytes=self.limits.max_xml_bytes,
            max_depth=self.limits.max_xml_depth,
        )


XINCLUDE_NS = "http://www.w3.org/2001/XInclude"


def parse_xml_bytes(raw: bytes, *, max_bytes: int, max_depth: int,
                    max_nodes: int | None = None) -> ET.Element:
    """Parse bounded local XML without DTD, entities or XInclude."""
    if len(raw) > max_bytes:
        raise ArchiveError("ARCHIVE_LIMIT_EXCEEDED")
    parser = expat.ParserCreate(namespace_separator=" ")
    depth = 0
    nodes = 0

    def forbidden(*args):
        raise ArchiveError("XML_UNSAFE")

    def start(name, attrs):
        nonlocal depth, nodes
        if name == XINCLUDE_NS + " include":
            raise ArchiveError("XML_UNSAFE")
        depth += 1
        nodes += 1
        if depth > max_depth:
            raise ArchiveError("ARCHIVE_LIMIT_EXCEEDED")
        if max_nodes is not None and nodes > max_nodes:
            raise ArchiveError("ARCHIVE_LIMIT_EXCEEDED")

    def end(name):
        nonlocal depth
        depth -= 1

    parser.StartDoctypeDeclHandler = forbidden
    parser.EntityDeclHandler = forbidden
    parser.ExternalEntityRefHandler = forbidden
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(raw, True)
        return ET.fromstring(raw)
    except (expat.ExpatError, ET.ParseError) as exc:
        raise ArchiveError("DOCUMENT_CORRUPTED") from exc


def member_path(base: str, href: str) -> str:
    """Resolve one internal reference; fragments and query strings are not resources."""
    from urllib.parse import unquote, urlsplit
    ref = urlsplit(href)
    if ref.scheme or ref.netloc or not ref.path or ref.path.startswith(("/", "\\")):
        raise ArchiveError("UNSAFE_ARCHIVE_PATH")
    parts = list(PurePosixPath(base).parts[:-1])
    for part in unquote(ref.path).split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                raise ArchiveError("UNSAFE_ARCHIVE_PATH")
            parts.pop()
        elif "\\" in part or ":" in part or "\x00" in part:
            raise ArchiveError("UNSAFE_ARCHIVE_PATH")
        else:
            parts.append(part)
    if not parts:
        raise ArchiveError("UNSAFE_ARCHIVE_PATH")
    return "/".join(parts)


def rebase(block: Block, record, prefix: str, extractor: str) -> Block:
    locator = f"{prefix}!{block.locator or block.block_id}"
    prov = tuple(replace(p, locator=f"{prefix}!{p.locator}", extractor=extractor,
                         extractor_version="1.0") for p in block.provenance)
    return replace(block, block_id=stable_block_id(record.document_id, locator),
                   locator=locator, provenance=prov,
                   children=tuple(rebase(c, record, prefix, extractor) for c in block.children))


def make_document(record, name: str, blocks: list[Block], diagnostics: list[Diagnostic],
                  configuration: dict, partial: bool = False) -> ExtractionResult:
    if not blocks:
        return failure("EMPTY_TEXT")
    blocks_tuple = tuple(blocks)
    digest = derived_digest(blocks_tuple)
    config_hash = canonical_sha256(configuration)
    revision = DocumentRevision(
        document_id=record.document_id, revision_id="r-" + canonical_sha256({
            "source": record.source_sha256, "source_revision": record.source_revision,
            "document": record.document_id, "extractor": name,
            "config": config_hash, "derived": digest}),
        source_id=record.source_id, source_revision=record.source_revision,
        source_sha256=record.source_sha256, derived_sha256=digest,
        extractor_name=name, extractor_version="1.0", ir_schema_version="1.1",
        config_sha256=config_hash)
    document = Document(record.project_id, revision, blocks_tuple, tuple(diagnostics), partial)
    return ExtractionResult(ExtractionState.PARTIAL if partial else ExtractionState.COMPLETE,
                            document, tuple(diagnostics))
