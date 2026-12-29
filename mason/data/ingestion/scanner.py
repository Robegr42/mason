"""Inventario determinista de archivos no confiables, sin seguir enlaces."""
from __future__ import annotations

import codecs
import fnmatch
import hashlib
import os
import stat
import zipfile
import zlib
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from xml.parsers import expat

from mason.data.document import Diagnostic, ExtractionResult, Severity, Source
from mason.data.registry import ExtractorRegistry
from mason.data.text_encoding import structural_unicode_codec


@dataclass(frozen=True, slots=True)
class InventoryRequest:
    root: str | Path
    include: tuple[str, ...] = ('*',)
    exclude: tuple[str, ...] = ()
    max_file_bytes: int = 32 * 1024 * 1024
    max_total_bytes: int = 256 * 1024 * 1024
    max_zip_entries: int = 1000
    max_zip_compressed: int = 32 * 1024 * 1024
    max_zip_uncompressed: int = 64 * 1024 * 1024
    max_zip_ratio: int = 100
    max_xml_bytes: int = 8 * 1024 * 1024
    max_xml_depth: int = 64
    symlinks: str = 'reject'
    max_pdf_pages: int = 1000
    max_pdf_stream_bytes: int = 16 * 1024 * 1024
    pdf_repair: bool = False

    def __post_init__(self):
        for name in ('max_file_bytes', 'max_total_bytes', 'max_zip_entries', 'max_zip_compressed', 'max_zip_uncompressed', 'max_zip_ratio', 'max_xml_bytes', 'max_xml_depth', 'max_pdf_pages', 'max_pdf_stream_bytes'):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError(f'{name} must be a positive integer')
        if type(self.pdf_repair) is not bool:
            raise ValueError('pdf_repair must be bool')
        if self.symlinks != 'reject':
            raise ValueError('only reject symlink policy is supported')
        if not self.include or any(not isinstance(x, str) or not x for x in (*self.include, *self.exclude)):
            raise ValueError('patterns must be nonempty strings')


@dataclass(frozen=True, slots=True)
class InventoryEntry:
    path: str
    state: str
    format: str | None = None
    sha256: str | None = None
    size: int | None = None
    representative: str | None = None
    diagnostics: tuple[Diagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class DispatchResult:
    path: str
    state: str
    result: ExtractionResult


def _diag(code: str, message: str) -> tuple[Diagnostic, ...]:
    return (Diagnostic(code, message, Severity.ERROR, 'ingestion'),)


def _reject(path: str, code: str, message: str, **kwargs) -> InventoryEntry:
    return InventoryEntry(path, 'rejected', diagnostics=_diag(code, message), **kwargs)


def _xml(stream, limits: InventoryRequest, expected_root: str | None = None) -> None:
    parser = expat.ParserCreate(namespace_separator=' ')
    depth = 0
    total = 0
    root = None
    def forbidden(*args):
        raise ValueError('XML_FORBIDDEN_DECLARATION')
    def start(name, attrs):
        nonlocal depth, root
        local = name.rsplit(' ', 1)[-1]
        if name.startswith('http://www.w3.org/2001/XInclude '):
            raise ValueError('XML_UNSAFE')
        if root is None:
            root = local
            if expected_root is not None and root != expected_root:
                raise ValueError('XML_ROOT_MISMATCH')
        depth += 1
        if depth > limits.max_xml_depth:
            raise ValueError('XML_DEPTH_LIMIT')
    def end(*args):
        nonlocal depth
        depth -= 1
    parser.StartDoctypeDeclHandler = forbidden
    parser.EntityDeclHandler = forbidden
    parser.ExternalEntityRefHandler = forbidden
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    while chunk := stream.read(65536):
        total += len(chunk)
        if total > limits.max_xml_bytes:
            raise ValueError('XML_SIZE_LIMIT')
        parser.Parse(chunk, False)
    parser.Parse(b'', True)


def _zip(stream, limits: InventoryRequest) -> None:
    try:
        with zipfile.ZipFile(stream) as archive:
            entries = archive.infolist()
            if len(entries) > limits.max_zip_entries:
                raise ValueError('ZIP_ENTRY_LIMIT')
            compressed = uncompressed = 0
            names = set()
            for info in entries:
                name = info.filename
                parts = name.replace('\\', '/').split('/')
                mode = info.external_attr >> 16
                if (info.orig_filename != name or not name or name.startswith(('/', '\\')) or '\\' in name or
                    any(part == '..' for part in parts) or ':' in parts[0] or
                    stat.S_ISLNK(mode) or name in names):
                    raise ValueError('ZIP_UNSAFE_PATH')
                names.add(name)
                compressed += info.compress_size
                uncompressed += info.file_size
                if (compressed > limits.max_zip_compressed or uncompressed > limits.max_zip_uncompressed or
                    info.file_size > limits.max_zip_ratio * max(1, info.compress_size)):
                    raise ValueError('ZIP_SIZE_LIMIT')
                if info.flag_bits & 1:
                    raise ValueError('ZIP_ENCRYPTED')
            # Read all members with quotas and CRC verification; XML gets the stricter parser.
            actual = 0
            for info in entries:
                if info.is_dir():
                    continue
                with archive.open(info) as member:
                    if info.filename.lower().endswith(('.xml', '.rels', '.xhtml', '.opf')):
                        _xml(member, limits)
                        actual += info.file_size
                    else:
                        while chunk := member.read(65536):
                            actual += len(chunk)
                            if actual > limits.max_zip_uncompressed:
                                raise ValueError('ZIP_SIZE_LIMIT')
                    if actual > limits.max_zip_uncompressed:
                        raise ValueError('ZIP_SIZE_LIMIT')
    except (zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError, expat.ExpatError, zlib.error) as exc:
        raise ValueError('ZIP_INVALID') from exc


def _pdf(stream, limits: InventoryRequest) -> None:
    """Preflight PDF acotado: apertura estricta, cifrado y número de páginas."""
    from mason.data.extractors.pdf import PdfInspectionError, preflight_pdf
    try:
        preflight_pdf(
            stream,
            max_pages=limits.max_pdf_pages,
            max_stream_bytes=limits.max_pdf_stream_bytes,
        )
    except PdfInspectionError as exc:
        raise ValueError(exc.code) from exc


def inventory(request: InventoryRequest) -> tuple[InventoryEntry, ...]:
    """Recorre por descriptores O_NOFOLLOW; no abre enlaces ni archivos especiales."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root = os.open(request.root, flags)
    entries: list[InventoryEntry] = []
    consumed = 0
    seen: dict[str, str] = {}
    def walk(fd: int, prefix: str = '') -> None:
        nonlocal consumed
        try:
            names = sorted(os.listdir(fd))
        except OSError:
            entries.append(_reject(prefix or '.', 'DIRECTORY_UNREADABLE', 'Cannot enumerate directory'))
            return
        for name in names:
            path = f'{prefix}/{name}' if prefix else name
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(st.st_mode):
                    entries.append(_reject(path, 'SYMLINK_REJECTED', 'Symbolic links are not followed'))
                    continue
                if any(fnmatch.fnmatchcase(path, pat) for pat in request.exclude):
                    entries.append(InventoryEntry(path, 'omitted', diagnostics=_diag('EXCLUDED', 'Path excluded by policy')))
                    continue
                if stat.S_ISDIR(st.st_mode):
                    child = os.open(name, flags, dir_fd=fd)
                    try:
                        walk(child, path)
                    finally:
                        os.close(child)
                    continue
                if not stat.S_ISREG(st.st_mode):
                    entries.append(_reject(path, 'UNSUPPORTED_FILE', 'Not a regular file'))
                    continue
                if not any(fnmatch.fnmatchcase(path, pat) for pat in request.include):
                    entries.append(InventoryEntry(path, 'omitted', diagnostics=_diag('NOT_INCLUDED', 'Path not included by policy')))
                    continue
                if st.st_size > request.max_file_bytes or st.st_size > max(0, request.max_total_bytes - consumed) or consumed > request.max_total_bytes:
                    entries.append(_reject(path, 'QUOTA_EXCEEDED', 'File or total byte quota exceeded', size=st.st_size))
                    continue
                filefd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(filefd, 'rb') as stream:
                    before = os.fstat(stream.fileno())
                    if not stat.S_ISREG(before.st_mode) or (before.st_dev, before.st_ino) != (st.st_dev, st.st_ino):
                        entries.append(_reject(path, 'FILE_CHANGED', 'File changed before reading'))
                        continue
                    digest = hashlib.sha256()
                    sample = bytearray()
                    decoder = None
                    text_encoding = 'utf-8'
                    text = True
                    bom = False
                    regional_safe = True
                    decode_failed = False
                    ascii_letters = ascii_printable = 0
                    size = 0
                    over = False
                    while chunk := stream.read(min(65536, request.max_file_bytes + 1 - size, request.max_total_bytes - consumed + 1)):
                        size += len(chunk)
                        consumed += len(chunk)
                        if size > request.max_file_bytes or consumed > request.max_total_bytes:
                            over = True
                            break
                        digest.update(chunk)
                        if len(sample) < 4096:
                            sample.extend(chunk[:4096-len(sample)])
                        if decoder is None:
                            encoding = 'utf-8'
                            if chunk.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
                                encoding, bom = 'utf-32', True
                            elif chunk.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
                                encoding, bom = 'utf-16', True
                            elif chunk.startswith(codecs.BOM_UTF8):
                                encoding, bom = 'utf-8-sig', True
                            text_encoding = encoding
                            decoder = codecs.getincrementaldecoder(encoding)('strict')
                        regional_safe &= not any(b < 32 and b not in (9, 10, 13) or b == 127 for b in chunk)
                        ascii_letters += sum(65 <= b <= 90 or 97 <= b <= 122 for b in chunk)
                        ascii_printable += sum(32 <= b <= 126 or b in (9, 10, 13) for b in chunk)
                        if text:
                            try:
                                decoded = decoder.decode(chunk)
                                if any((ord(c) < 32 and c not in '\t\n\r\f') or 0x7f <= ord(c) <= 0x9f for c in decoded):
                                    text = False
                            except UnicodeDecodeError:
                                decode_failed = True
                                text = False
                    after = os.fstat(stream.fileno())
                    if over:
                        entries.append(_reject(path, 'QUOTA_EXCEEDED', 'Byte quota exceeded during reading', size=size))
                        continue
                    if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns) or size != after.st_size:
                        entries.append(_reject(path, 'FILE_CHANGED', 'File changed during reading', size=size))
                        continue
                    if text and decoder is not None:
                        try:
                            decoder.decode(b'', final=True)
                        except UnicodeDecodeError:
                            decode_failed = True
                            text = False
                    # Regional single-byte text is only a provisional candidate.
                    if not text and decode_failed and not bom and regional_safe and ascii_letters >= 4 and ascii_printable * 2 >= size:
                        text = True
                    # A structural sample makes TXT a candidate only; the extractor validates all bytes.
                    if not text and not bom and PurePosixPath(name).suffix.lower() == '.txt' and structural_unicode_codec(bytes(sample)):
                        text = True
                    fmt = 'pdf' if sample.startswith(b'%PDF-') else 'zip' if sample.startswith((b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08')) else 'text' if text else 'binary'
                    sha = digest.hexdigest()
                    suffix = PurePosixPath(name).suffix.lower()
                    structured_utf8 = {'.json', '.jsonl', '.csv', '.tsv', '.fb2'}
                    if fmt == 'text' and suffix in structured_utf8 and (
                            decode_failed or text_encoding not in ('utf-8', 'utf-8-sig')):
                        entries.append(_reject(path, 'ENCODING_UNDETERMINED',
                            'Structured text requires strict UTF-8', format=fmt, sha256=sha, size=size))
                        continue
                    if fmt == 'text' and suffix in {'.json', '.jsonl'}:
                        sample_prefix = bytes(sample)
                        if sample_prefix.startswith(codecs.BOM_UTF8):
                            sample_prefix = sample_prefix[len(codecs.BOM_UTF8):]
                        prefix_text = sample_prefix.decode('utf-8', errors='ignore').lstrip()
                        opening = '{' if suffix == '.jsonl' else None
                        if opening is not None:
                            if not prefix_text.startswith(opening):
                                entries.append(_reject(path, 'FORMAT_MISMATCH',
                                    'JSONL content must start with an object', format=fmt, sha256=sha, size=size))
                                continue
                        elif not prefix_text.startswith(('{', '[')):
                            entries.append(_reject(path, 'FORMAT_MISMATCH',
                                'JSON content must start with an object or array', format=fmt, sha256=sha, size=size))
                            continue
                    expected = {'.pdf':'pdf', '.zip':'zip', '.docx':'zip', '.epub':'zip', '.odt':'zip', '.txt':'text', '.xml':'text', '.fb2':'text', '.json':'text', '.jsonl':'text', '.csv':'text', '.tsv':'text', '.html':'text', '.htm':'text', '.xhtml':'text'}.get(suffix)
                    if expected and fmt != expected:
                        entries.append(_reject(path, 'FORMAT_MISMATCH', 'Extension conflicts with content', format=fmt, sha256=sha, size=size))
                        continue
                    try:
                        stream.seek(0)
                        if fmt == 'zip':
                            _zip(stream, request)
                        elif fmt == 'pdf':
                            _pdf(stream, request)
                        elif fmt == 'text' and (suffix in {'.xml', '.xhtml', '.fb2'} or bytes(sample).lstrip().startswith(b'<?xml')):
                            _xml(stream, request,
                                 expected_root='FictionBook' if suffix == '.fb2' else None)
                    except (ValueError, expat.ExpatError) as exc:
                        recognized = isinstance(exc, ValueError) and str(exc).startswith(
                            ('ZIP_', 'XML_', 'PDF_', 'DOCUMENT_', 'RESOURCE_LIMIT', 'DEPENDENCY_MISSING'))
                        if fmt == 'pdf':
                            code = str(exc) if recognized else 'DOCUMENT_CORRUPTED'
                        else:
                            code = str(exc) if recognized else 'XML_INVALID'
                        if fmt == 'pdf':
                            try:
                                final = os.fstat(stream.fileno())
                            except OSError:
                                entries.append(_reject(path, 'FILE_UNREADABLE',
                                    'Cannot verify file after failed preflight',
                                    format=fmt, sha256=sha, size=size))
                                continue
                            if (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (
                                    final.st_size, final.st_mtime_ns, final.st_ctime_ns):
                                entries.append(_reject(path, 'FILE_CHANGED',
                                    'File changed during preflight', size=size))
                                continue
                            if code == 'DOCUMENT_CORRUPTED' and request.pdf_repair:
                                entries.append(InventoryEntry(
                                    path, 'repair_pending', 'pdf', sha, size,
                                    diagnostics=_diag(code, 'Preflight failed')))
                                continue
                        entries.append(_reject(path, code, 'Preflight failed', format=fmt, sha256=sha, size=size))
                        continue
                    final = os.fstat(stream.fileno())
                    if (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (final.st_size, final.st_mtime_ns, final.st_ctime_ns):
                        entries.append(_reject(path, 'FILE_CHANGED', 'File changed during preflight', size=size))
                        continue
                    if fmt == 'binary':
                        entries.append(_reject(path, 'FORMAT_UNKNOWN', 'Unknown binary content', format=fmt, sha256=sha, size=size))
                        continue
                    representative = seen.setdefault(sha, path)
                    entries.append(InventoryEntry(path, 'admissible' if representative == path else 'alias', fmt, sha, size, representative))
            except OSError as exc:
                code = 'FILE_DISAPPEARED' if isinstance(exc, FileNotFoundError) else 'FILE_UNREADABLE'
                entries.append(_reject(path, code, 'Cannot safely access path'))
    try:
        walk(root)
    finally:
        os.close(root)
    ordered = sorted(entries, key=lambda item: item.path)
    representatives: dict[str, str] = {}
    result = []
    for entry in ordered:
        if entry.state in ('admissible', 'alias'):
            representative = representatives.setdefault(entry.sha256, entry.path)
            entry = replace(entry, state='admissible' if entry.path == representative else 'alias', representative=representative)
        result.append(entry)
    return tuple(result)


def dispatch(entry: InventoryEntry, registry: ExtractorRegistry, name: str, source: Source,
             *, fmt: str | None = None):
    """Entrega explícita de bytes autorizados o derivados con linaje verificado."""
    selected_format = entry.format if fmt is None else fmt
    if entry.state == 'admissible':
        if not isinstance(source, Source) or entry.sha256 != source.record.source_sha256:
            raise ValueError('entry is not admissible or source hash differs')
    elif entry.state == 'repair_pending':
        from ..extractors.pdf_repair import DerivedSource, validate_repair_lineage
        if (selected_format != 'pdf' or entry.sha256 is None
                or not isinstance(source, DerivedSource)):
            raise ValueError('repair_pending entry requires derived PDF source')
        if entry.sha256 != source.record.source_sha256:
            raise ValueError('repair_pending source hash differs from inventory')
        validate_repair_lineage(source.record.source_sha256, source.content,
                                source.derivation)
    else:
        raise ValueError('entry is not admissible or repair_pending')
    return DispatchResult(entry.path, 'sent', registry.extract(name, selected_format, source))
