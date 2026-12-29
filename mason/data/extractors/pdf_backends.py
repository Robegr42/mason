"""Isolated, text-layer-only PDF fallback adapters.

Each attempt runs in a bounded child process. The parent already verified the
PDF signature, encryption and page count with the primary parser.
"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version

BACKENDS = ("pypdfium2", "pdfminer.six")
POLICY = "pdf-fallback-1"
TIMEOUT_SECONDS = 8
MAX_PAGE_CHARS = 1_000_000


@dataclass(frozen=True, slots=True)
class PageAttempt:
    backend: str
    version: str | None
    page: int
    mode: str
    status: str
    text: str = ""
    reason: str | None = None

    def report(self) -> dict[str, object]:
        return {
            "backend": self.backend, "version": self.version,
            "page": self.page, "mode": self.mode, "status": self.status,
            "characters": len(self.text), "reason": self.reason,
        }


def backend_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def attempt(raw: bytes, backend: str, page: int, max_chars: int) -> PageAttempt:
    if backend not in BACKENDS:
        raise ValueError("unknown PDF backend")
    installed = backend_version(backend)
    if installed is None:
        return PageAttempt(backend, None, page, "text_layer", "missing",
                           reason="dependency_missing")
    max_chars = min(max_chars, MAX_PAGE_CHARS)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "mason.data.extractors.pdf_backends",
             backend, str(page - 1), str(max_chars), str(len(raw))],
            input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return PageAttempt(backend, installed, page, "text_layer", "failed",
                           reason="timeout")
    if result.returncode or len(result.stdout) > max_chars * 4 + 1024:
        return PageAttempt(backend, installed, page, "text_layer", "failed",
                           reason="process_failed")
    try:
        payload = json.loads(result.stdout)
        if payload["status"] == "text":
            content = payload["text"]
            if not isinstance(content, str) or len(content) > max_chars:
                raise ValueError("output limit")
            return PageAttempt(backend, installed, page, "text_layer", "text",
                               content.strip())
        return PageAttempt(backend, installed, page, "text_layer",
                           payload["status"], reason=payload.get("reason"))
    except (ValueError, KeyError, TypeError):
        return PageAttempt(backend, installed, page, "text_layer", "failed",
                           reason="invalid_response")


def _child() -> None:
    import resource
    from io import BytesIO

    backend, index_s, limit_s, input_limit_s = sys.argv[1:]
    index, limit, input_limit = int(index_s), int(limit_s), int(input_limit_s)
    resource.setrlimit(resource.RLIMIT_CPU, (6, 7))
    resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    raw = sys.stdin.buffer.read(input_limit + 1)
    if len(raw) > input_limit:
        raise ValueError("input limit")
    try:
        if backend == "pypdfium2":
            import pypdfium2
            with pypdfium2.PdfDocument(raw) as document:
                page = document[index]
                try:
                    textpage = page.get_textpage()
                    try:
                        content = textpage.get_text_range()
                    finally:
                        textpage.close()
                finally:
                    page.close()
        elif backend == "pdfminer.six":
            from pdfminer.high_level import extract_pages
            from pdfminer.layout import LTTextContainer
            layout = next(extract_pages(BytesIO(raw), page_numbers={index},
                                        maxpages=index + 1))
            content = "".join(item.get_text() for item in layout
                              if isinstance(item, LTTextContainer))
        else:
            raise ValueError("unknown backend")
        payload = ({"status": "failed", "reason": "output_limit"}
                   if len(content) > limit else
                   {"status": "text" if content.strip() else "empty",
                    "text": content if content.strip() else ""})
    except Exception as exc:  # parser boundary; no document text in report
        payload = {"status": "failed", "reason": type(exc).__name__}
    sys.stdout.write(json.dumps(payload, ensure_ascii=True))


if __name__ == "__main__":
    _child()
