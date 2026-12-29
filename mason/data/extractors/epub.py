"""EPUB reading order from a bounded ZIP and its OPF spine."""
from __future__ import annotations

from dataclasses import dataclass, replace

from mason.contracts import sha256_bytes
from mason.data.document import Diagnostic, ExtractionState, Severity, Source
from .archive import (ArchiveError, ArchiveLimits, SafeArchive, failure,
                      make_document, member_path, rebase)
from .html import XhtmlExtractor


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


@dataclass(frozen=True)
class EpubExtractor:
    limits: ArchiveLimits = ArchiveLimits()
    html: XhtmlExtractor = XhtmlExtractor()
    name = "epub"
    version = "1.0"
    formats = ("epub",)

    def available(self) -> bool:
        return True

    def extract(self, source: Source):
        record = source.record
        if record.document_id is None:
            return failure("DOCUMENT_ID_REQUIRED")
        try:
            archive = SafeArchive(source.content, self.limits)
            if archive.read("mimetype") != b"application/epub+zip":
                raise ArchiveError("FORMAT_MISMATCH")
            container = archive.xml("META-INF/container.xml")
            rootfiles = [e for e in container.iter() if _local(e.tag) == "rootfile"]
            if len(rootfiles) != 1:
                raise ArchiveError("DOCUMENT_CORRUPTED")
            opf_path = member_path("container.xml", rootfiles[0].get("full-path", ""))
            opf = archive.xml(opf_path)
            if _local(opf.tag) != "package":
                raise ArchiveError("DOCUMENT_CORRUPTED")
            items = {e.get("id"): e for e in opf.iter() if _local(e.tag) == "item" and e.get("id")}
            spine = next((e for e in opf if _local(e.tag) == "spine"), None)
            if spine is None:
                raise ArchiveError("DOCUMENT_CORRUPTED")
            encrypted = set()
            if "META-INF/encryption.xml" in archive.names:
                encryption = archive.xml("META-INF/encryption.xml")
                for e in encryption.iter():
                    if _local(e.tag) == "CipherReference" and e.get("URI"):
                        uri = e.get("URI")
                        base = "META-INF/encryption.xml" if uri.startswith("../") else "root.xml"
                        encrypted.add(member_path(base, uri))
            blocks = []
            diagnostics = []
            skipped = 0
            for ref in spine:
                if _local(ref.tag) != "itemref":
                    continue
                item = items.get(ref.get("idref"))
                if item is None:
                    raise ArchiveError("ARCHIVE_RESOURCE_MISSING")
                properties = set(item.get("properties", "").split())
                if ref.get("linear") == "no" or "nav" in properties:
                    skipped += 1
                    continue
                href = item.get("href", "")
                path = member_path(opf_path, href)
                if path in encrypted:
                    raise ArchiveError("DOCUMENT_ENCRYPTED")
                if item.get("media-type") != "application/xhtml+xml":
                    diagnostics.append(Diagnostic("EPUB_UNSUPPORTED_SPINE_ITEM",
                        "Spine item is not XHTML", Severity.WARNING, "extract",
                        details={"index": len(blocks)}))
                    continue
                member = archive.read(path)
                nested_record = replace(record, source_sha256=sha256_bytes(member))
                result = self.html.extract(Source(nested_record, member))
                if result.state is ExtractionState.FAILED:
                    raise ArchiveError(result.diagnostics[0].code)
                blocks.extend(rebase(block, record, path, self.name)
                              for block in result.document.blocks)
                diagnostics.extend(result.diagnostics)
            if skipped:
                diagnostics.append(Diagnostic("EPUB_NONLINEAR_SKIPPED",
                    "Navigation and non-linear spine items omitted", Severity.INFO,
                    "extract", details={"count": skipped}))
            return make_document(record, self.name, blocks, diagnostics, {
                "format": "epub", "version": self.version,
                "limits": {k: getattr(self.limits, k) for k in self.limits.__dataclass_fields__},
                "html": self.html.configuration(), "policy": "spine-linear-xhtml-1"})
        except ArchiveError as exc:
            return failure(exc.code)
