"""Bounded opt-in structural PDF repair on a private temporary copy.

The original bytes and ``SourceRecord`` identity are never changed.  Only a
fixed qpdf CLI argv is executed inside a private temporary directory with
resource limits and a hard timeout; failures are recorded as a structured
receipt without PDF bytes or extracted text.  The repaired bytes are returned
in memory to the existing pipeline and are not retained after extraction.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
from io import BytesIO
import os
import re
import shutil
import signal
import subprocess
import tempfile
from types import MappingProxyType

from mason.contracts import ContractError, canonical_sha256, sha256_bytes

from mason.data.document import Source, freeze_mapping, thaw_json

RECEIPT_SCHEMA_VERSION = "1.0"
POLICY_VERSION = "pdf-structural-repair-1"
BACKEND = "qpdf"
BACKEND_POLICY = "qpdf-cli-fixed-argv-1"
SUPPORTED_BACKENDS = ("qpdf",)
DEFERRED_BACKENDS = ("pikepdf",)

REPAIR_TIMEOUT_SECONDS = 8.0
REPAIR_VERSION_TIMEOUT_SECONDS = 2.0
REPAIR_CPU_SECONDS = 6
REPAIR_MEMORY_BYTES = 1024 ** 3
DEFAULT_MAX_OUTPUT_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_PAGES = 1000
DEFAULT_MAX_STREAM_BYTES = 16 * 1024 * 1024
MAX_VERSION_OUTPUT_BYTES = 4096

_SAFE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_SAFE_REASON = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_VERSION = re.compile(r"qpdf version\s+([^\s]+)")


@dataclass(frozen=True, slots=True)
class RepairLimits:
    max_input_bytes: int
    max_output_bytes: int
    max_pages: int
    max_stream_bytes: int
    timeout_seconds: float | None = None
    cpu_seconds: int | None = None
    memory_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.timeout_seconds is None:
            object.__setattr__(self, "timeout_seconds",
                               float(REPAIR_TIMEOUT_SECONDS))
        if self.cpu_seconds is None:
            object.__setattr__(self, "cpu_seconds", REPAIR_CPU_SECONDS)
        if self.memory_bytes is None:
            object.__setattr__(self, "memory_bytes", REPAIR_MEMORY_BYTES)
        for name in ("max_input_bytes", "max_output_bytes", "max_pages",
                     "max_stream_bytes", "cpu_seconds", "memory_bytes"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if (type(self.timeout_seconds) not in (int, float)
                or isinstance(self.timeout_seconds, bool)
                or self.timeout_seconds <= 0):
            raise ValueError("timeout_seconds must be positive")

    def to_dict(self) -> dict[str, object]:
        return {
            "max_input_bytes": self.max_input_bytes,
            "max_output_bytes": self.max_output_bytes,
            "max_pages": self.max_pages,
            "max_stream_bytes": self.max_stream_bytes,
            "timeout_seconds": float(self.timeout_seconds),
            "cpu_seconds": self.cpu_seconds,
            "memory_bytes": self.memory_bytes,
        }


@dataclass(frozen=True, slots=True)
class RepairOutcome:
    status: str
    reason: str | None
    receipt: Mapping[str, object]
    receipt_sha256: str
    content: bytes | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.status not in ("repaired", "abstained"):
            raise ValueError("invalid repair status")
        if self.status == "repaired":
            if (self.reason is not None or not isinstance(self.content, bytes)
                    or not self.content):
                raise ValueError("repaired outcome requires content")
        elif self.content is not None or self.reason is None:
            raise ValueError("abstained outcome cannot contain content")
        if not isinstance(self.receipt, Mapping):
            raise ValueError("receipt must be a mapping")

    @property
    def repaired(self) -> bool:
        return self.status == "repaired"


@dataclass(frozen=True, slots=True)
class DerivedSource:
    """Explicit repaired bytes bound to the original Source identity."""

    original: Source
    content: bytes = field(repr=False)
    derivation: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.original, Source):
            raise ContractError("INVALID_SOURCE", "expected original Source")
        if type(self.content) is not bytes or not self.content:
            raise ContractError("INVALID_SOURCE", "derived content must be bytes")
        if not isinstance(self.derivation, Mapping):
            raise ContractError("INVALID_SOURCE", "derivation must be a mapping")
        object.__setattr__(self, "derivation",
                           freeze_mapping(self.derivation, "derivation"))

    @property
    def record(self):
        return self.original.record


def _safe_code(value: object, default: str = "UNKNOWN") -> str:
    if isinstance(value, str) and _SAFE_CODE.fullmatch(value):
        return value
    return default


def limits() -> dict[str, object]:
    """Return versioned fixed repair policy limits for digests/docs."""
    return {
        "policy_version": POLICY_VERSION,
        "backend": BACKEND,
        "backend_policy": BACKEND_POLICY,
        "supported_backends": list(SUPPORTED_BACKENDS),
        "deferred_backends": list(DEFERRED_BACKENDS),
        "timeout_seconds": float(REPAIR_TIMEOUT_SECONDS),
        "version_timeout_seconds": float(REPAIR_VERSION_TIMEOUT_SECONDS),
        "cpu_seconds": REPAIR_CPU_SECONDS,
        "memory_bytes": REPAIR_MEMORY_BYTES,
        "max_version_output_bytes": MAX_VERSION_OUTPUT_BYTES,
    }


def _limits_dict(limits: RepairLimits) -> dict[str, object]:
    return limits.to_dict()


def _child_limits_factory(limits: RepairLimits):
    def apply() -> None:
        try:
            import resource
        except ImportError:
            return
        resource.setrlimit(resource.RLIMIT_CPU,
                           (limits.cpu_seconds, limits.cpu_seconds + 1))
        resource.setrlimit(resource.RLIMIT_AS,
                           (limits.memory_bytes, limits.memory_bytes))
        resource.setrlimit(resource.RLIMIT_FSIZE,
                           (limits.max_output_bytes + 1,
                            limits.max_output_bytes + 1))
    return apply


def _terminate_process(process: subprocess.Popen) -> None:
    try:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except OSError:
            pass
    try:
        process.wait(timeout=1)
    except (subprocess.TimeoutExpired, OSError):
        pass


def qpdf_executable() -> str | None:
    try:
        return shutil.which("qpdf")
    except (OSError, ValueError):
        return None


def _version_child_limits() -> None:
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (2, 3))
        resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024,
                                               256 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_FSIZE,
                           (MAX_VERSION_OUTPUT_BYTES + 1,
                            MAX_VERSION_OUTPUT_BYTES + 1))
    except Exception:
        pass


def qpdf_version(executable: str) -> str | None:
    """Return a bounded qpdf version string without exposing process output."""
    process = None
    try:
        with tempfile.TemporaryFile() as output_file:
            process = subprocess.Popen(
                [executable, "--version"],
                stdin=subprocess.DEVNULL,
                stdout=output_file,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                preexec_fn=_version_child_limits,
            )
            try:
                returncode = process.wait(timeout=REPAIR_VERSION_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                _terminate_process(process)
                return None
            if returncode != 0:
                return None
            output_file.seek(0)
            raw = output_file.read(MAX_VERSION_OUTPUT_BYTES + 1)
            if len(raw) > MAX_VERSION_OUTPUT_BYTES:
                return None
    except Exception:
        if process is not None:
            _terminate_process(process)
        return None
    match = _VERSION.search(raw.decode("ascii", "ignore"))
    if match is None:
        return None
    version = match.group(1).strip()
    if not version or len(version) > 64 or not re.fullmatch(r"[A-Za-z0-9._+-]+", version):
        return None
    return version

def _execute_qpdf(executable: str, input_path: str, output_path: str,
                  limits: RepairLimits) -> tuple[int | None, str | None]:
    """Fixed-argv execution with private cwd, resource limits and hard kill."""
    argv = [executable, "--warning-exit-0", input_path, output_path]
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=os.path.dirname(input_path),
            env={"PATH": os.environ.get("PATH", ""),
                 "LC_ALL": "C", "LANG": "C"},
            start_new_session=True,
            preexec_fn=_child_limits_factory(limits),
        )
    except Exception:
        return None, "process_failed"
    try:
        returncode = process.wait(timeout=limits.timeout_seconds)
    except subprocess.TimeoutExpired:
        _terminate_process(process)
        return None, "timeout"
    except Exception:
        _terminate_process(process)
        return None, "process_failed"
    if returncode != 0:
        return returncode, "process_failed"
    return returncode, None


def _probe_raw_page_objects(raw: bytes, max_pages: int) -> int | None:
    """Bounded fallback page-object count when pypdf cannot rebuild xref."""
    pattern = re.compile(rb"(?:^|[\r\n])\s*\d+\s+\d+\s+obj\b")
    count = 0
    for match in pattern.finditer(raw):
        start = match.end()
        end = raw.find(b"endobj", start, start + 65536)
        if end < 0:
            continue
        body = raw[start:end]
        stream = body.find(b"stream")
        if stream >= 0:
            body = body[:stream]
        if re.search(rb"/Type\s*/Page(?![A-Za-z])", body):
            count += 1
            if count > max_pages:
                return None
    return count if count > 0 else None


def _probe_original_pages(raw: bytes, limits: RepairLimits) -> tuple[int | None, str | None]:
    """Bounded lenient page-count probe used only to check repair relation."""
    try:
        import pypdf
        from pypdf.errors import DependencyError, LimitReachedError
        from mason.data.extractors.pdf import (_limits, ROOT_OBJECT_RECOVERY_LIMIT,
                                               _xref_limit)
    except ModuleNotFoundError:
        return None, "dependency_missing"
    try:
        with pypdf.apply_configuration(**_limits(limits.max_pages,
                                                 limits.max_stream_bytes)):
            reader = pypdf.PdfReader(
                BytesIO(raw), strict=False,
                root_object_recovery_limit=ROOT_OBJECT_RECOVERY_LIMIT,
                xref_stream_maximum_entries=_xref_limit(limits.max_pages),
            )
            try:
                if reader.is_encrypted:
                    return None, "encrypted"
                pages = reader.get_num_pages()
                if type(pages) is not int or pages < 1:
                    fallback = _probe_raw_page_objects(raw, limits.max_pages)
                    if fallback is not None:
                        return fallback, None
                    return None, "page_count_unavailable"
                if pages > limits.max_pages:
                    return None, "page_limit"
                return pages, None
            finally:
                reader.close()
    except (LimitReachedError, DependencyError, RecursionError, MemoryError):
        return None, "probe_limit"
    except Exception:
        fallback = _probe_raw_page_objects(raw, limits.max_pages)
        if fallback is not None:
            return fallback, None
        return None, "page_count_unavailable"


def _read_temp_output(path: str, max_bytes: int) -> tuple[bytes | None, str | None]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, "output_missing"
    except OSError:
        return None, "output_unreadable"
    try:
        import stat
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            return None, "output_invalid"
        if before.st_size == 0:
            return None, "output_empty"
        if before.st_size > max_bytes:
            return None, "output_too_large"
        data = bytearray()
        with os.fdopen(fd, "rb", closefd=False) as stream:
            while True:
                chunk = stream.read(min(65536, max_bytes + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > max_bytes:
                    return None, "output_too_large"
        after = os.fstat(fd)
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            return None, "output_changed"
        if len(data) != after.st_size:
            return None, "output_changed"
        return bytes(data), None
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _base_receipt(limits: RepairLimits, original_sha256: str,
                  original_size: int, *, initial_code: str) -> dict[str, object]:
    return {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "status": "abstained",
        "reason": None,
        "backend": BACKEND,
        "backend_policy": BACKEND_POLICY,
        "backend_version": None,
        "initial_diagnostic": {"code": _safe_code(initial_code),
                               "message": "PDF preflight failed"},
        "original": {"sha256": original_sha256, "size": original_size},
        "repaired": None,
        "attempt": {"number": 1, "executed": False, "exit_code": None,
                    "process_reason": None},
        "preflight": {"state": "not_run", "code": None, "pages": None,
                      "original_pages": None},
        "temporary_cleaned": False,
        "limits": _limits_dict(limits),
    }


def _finish(receipt: dict[str, object], *, content: bytes | None = None
            ) -> RepairOutcome:
    digest = canonical_sha256(receipt)
    frozen = freeze_mapping(receipt, "receipt")
    status = str(receipt["status"])
    reason = receipt["reason"]
    return RepairOutcome(
        status=status,
        reason=str(reason) if reason is not None else None,
        receipt=frozen,
        receipt_sha256=digest,
        content=content if status == "repaired" else None,
    )


def _abstain(receipt: dict[str, object], reason: str) -> RepairOutcome:
    receipt["status"] = "abstained"
    receipt["reason"] = reason
    receipt["temporary_cleaned"] = True
    return _finish(receipt)


def repair_pdf(raw: bytes, *, initial_code: str = "DOCUMENT_CORRUPTED",
               limits: RepairLimits | None = None) -> RepairOutcome:
    """Attempt one bounded qpdf repair on a private temporary copy."""
    if type(raw) is not bytes:
        raise ValueError("raw PDF bytes are required")
    if limits is None:
        limits = repair_limits_for(
            max_bytes=DEFAULT_MAX_BYTES,
            max_file_bytes=DEFAULT_MAX_OUTPUT_BYTES,
            max_pages=DEFAULT_MAX_PAGES,
            max_stream_bytes=DEFAULT_MAX_STREAM_BYTES,
        )
    if not isinstance(limits, RepairLimits):
        raise ValueError("RepairLimits are required")
    original_sha = sha256_bytes(raw)
    receipt = _base_receipt(limits, original_sha, len(raw),
                            initial_code=initial_code)
    if _safe_code(initial_code) != "DOCUMENT_CORRUPTED":
        return _abstain(receipt, "not_eligible_initial_diagnostic")
    if not raw.startswith(b"%PDF-"):
        return _abstain(receipt, "format_mismatch")
    if len(raw) > limits.max_input_bytes:
        return _abstain(receipt, "document_too_large")

    # Reconfirm strict eligibility in the repair boundary itself.  A valid,
    # encrypted, oversized or non-corrupt document is never repaired here.
    try:
        from mason.data.extractors.pdf import PdfInspectionError, preflight_pdf
    except Exception:
        return _abstain(receipt, "dependency_missing")
    try:
        preflight_pdf(BytesIO(raw), max_pages=limits.max_pages,
                      max_stream_bytes=limits.max_stream_bytes)
    except PdfInspectionError as exc:
        receipt["initial_diagnostic"]["code"] = _safe_code(exc.code)
        if exc.code != "DOCUMENT_CORRUPTED":
            reason = {
                "DOCUMENT_ENCRYPTED": "input_encrypted",
                "DOCUMENT_TOO_LARGE": "input_too_large",
                "RESOURCE_LIMIT": "input_resource_limit",
                "DEPENDENCY_MISSING": "dependency_missing",
                "FORMAT_MISMATCH": "format_mismatch",
            }.get(exc.code, "input_not_eligible")
            return _abstain(receipt, reason)
    except Exception:
        return _abstain(receipt, "input_preflight_failed")
    else:
        return _abstain(receipt, "input_not_corrupted")

    executable = qpdf_executable()
    if executable is None:
        return _abstain(receipt, "dependency_missing")
    original_pages, _probe_reason = _probe_original_pages(raw, limits)
    receipt["preflight"]["original_pages"] = original_pages
    if original_pages is None:
        return _abstain(receipt, "original_page_count_unavailable")
    version = qpdf_version(executable)
    receipt["backend_version"] = version or "unknown"

    temp_root = tempfile.mkdtemp(prefix="mason-pdf-repair-")
    cleaned = False
    result_status = "abstained"
    result_reason: str | None = "repair_failed"
    result_content: bytes | None = None
    try:
        os.chmod(temp_root, 0o700)
        input_path = os.path.join(temp_root, "input.pdf")
        output_path = os.path.join(temp_root, "output.pdf")
        with open(input_path, "xb") as stream:
            stream.write(raw)
        receipt["attempt"]["executed"] = True
        exit_code, process_reason = _execute_qpdf(
            executable, input_path, output_path, limits)
        receipt["attempt"]["exit_code"] = exit_code
        receipt["attempt"]["process_reason"] = process_reason
        if process_reason is not None:
            result_reason = process_reason
        else:
            output, output_issue = _read_temp_output(
                output_path, limits.max_output_bytes)
            if output is None:
                result_reason = output_issue or "output_unreadable"
            elif not output.startswith(b"%PDF-"):
                result_reason = "output_format_mismatch"
            else:
                repaired_sha = sha256_bytes(output)
                if repaired_sha == original_sha:
                    receipt["repaired"] = {"sha256": repaired_sha,
                                           "size": len(output)}
                    result_reason = "unchanged_output"
                else:
                    receipt["repaired"] = {"sha256": repaired_sha,
                                           "size": len(output)}
                    try:
                        pages = preflight_pdf(
                            BytesIO(output), max_pages=limits.max_pages,
                            max_stream_bytes=limits.max_stream_bytes,
                        )
                    except PdfInspectionError as exc:
                        receipt["preflight"] = {
                            "state": "failed",
                            "code": _safe_code(exc.code),
                            "pages": None,
                            "original_pages": original_pages,
                        }
                        result_reason = "output_preflight_failed"
                    except Exception:
                        receipt["preflight"] = {
                            "state": "failed", "code": "PREFLIGHT_ERROR",
                            "pages": None,
                            "original_pages": original_pages,
                        }
                        result_reason = "output_preflight_failed"
                    else:
                        receipt["preflight"] = {
                            "state": "passed", "code": None,
                            "pages": pages,
                            "original_pages": original_pages,
                        }
                        if pages != original_pages:
                            result_reason = "page_count_changed"
                        elif pages < 1:
                            result_reason = "empty_output"
                        else:
                            result_status = "repaired"
                            result_reason = None
                            result_content = output
    except OSError:
        result_reason = "temporary_io_failed"
    finally:
        try:
            shutil.rmtree(temp_root, ignore_errors=False)
            cleaned = not os.path.exists(temp_root)
        except OSError:
            try:
                shutil.rmtree(temp_root, ignore_errors=True)
            except OSError:
                pass
            cleaned = not os.path.exists(temp_root)
    receipt["temporary_cleaned"] = cleaned
    if result_status == "repaired" and not cleaned:
        result_status = "abstained"
        result_reason = "temporary_cleanup_failed"
        result_content = None
    if result_status == "repaired":
        receipt["status"] = "repaired"
        receipt["reason"] = None
        return _finish(receipt, content=result_content)
    receipt["repaired"] = receipt["repaired"] if cleaned else None
    receipt["status"] = "abstained"
    receipt["reason"] = result_reason
    return _finish(receipt)

def repair_limits_for(*, max_bytes: int = DEFAULT_MAX_BYTES,
                      max_file_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
                      max_pages: int = DEFAULT_MAX_PAGES,
                      max_stream_bytes: int = DEFAULT_MAX_STREAM_BYTES
                      ) -> RepairLimits:
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    if type(max_file_bytes) is not int or max_file_bytes < 1:
        raise ValueError("max_file_bytes must be a positive integer")
    return RepairLimits(
        max_input_bytes=max_bytes,
        max_output_bytes=min(max_bytes, max_file_bytes),
        max_pages=max_pages,
        max_stream_bytes=max_stream_bytes,
    )


def _validate_receipt_shape(receipt: object) -> dict[str, object]:
    if not isinstance(receipt, Mapping):
        raise ContractError("INVALID_MANIFEST", "repair receipt must be an object")
    data = thaw_json(receipt)
    required = {
        "schema_version", "policy_version", "status", "reason", "backend",
        "backend_policy", "backend_version", "initial_diagnostic",
        "original", "repaired", "attempt", "preflight", "temporary_cleaned",
        "limits",
    }
    if type(data) is not dict or set(data) != required:
        raise ContractError("INVALID_MANIFEST", "repair receipt has invalid fields")
    if data["schema_version"] != RECEIPT_SCHEMA_VERSION:
        raise ContractError("INVALID_MANIFEST", "unsupported repair receipt schema")
    if data["policy_version"] != POLICY_VERSION:
        raise ContractError("INVALID_MANIFEST", "unexpected repair policy")
    if data["status"] not in ("repaired", "abstained"):
        raise ContractError("INVALID_MANIFEST", "invalid repair receipt status")
    if data["backend"] != BACKEND or data["backend_policy"] != BACKEND_POLICY:
        raise ContractError("INVALID_MANIFEST", "unexpected repair backend")
    original = data["original"]
    if (type(original) is not dict
            or set(original) != {"sha256", "size"}
            or not isinstance(original["sha256"], str)
            or len(original["sha256"]) != 64
            or type(original["size"]) is not int
            or original["size"] < 1):
        raise ContractError("INVALID_MANIFEST", "invalid repair original identity")
    try:
        int(original["sha256"], 16)
    except ValueError as exc:
        raise ContractError("INVALID_MANIFEST", "invalid repair original hash") from exc
    initial = data["initial_diagnostic"]
    if (type(initial) is not dict
            or set(initial) != {"code", "message"}
            or not isinstance(initial["code"], str)
            or not _SAFE_CODE.fullmatch(initial["code"])
            or not isinstance(initial["message"], str)
            or not initial["message"]):
        raise ContractError("INVALID_MANIFEST", "invalid initial diagnostic")
    attempt = data["attempt"]
    if (type(attempt) is not dict
            or set(attempt) != {"number", "executed", "exit_code",
                                "process_reason"}
            or attempt["number"] != 1
            or type(attempt["executed"]) is not bool
            or (attempt["exit_code"] is not None
                and type(attempt["exit_code"]) is not int)
            or (attempt["process_reason"] is not None
                and (not isinstance(attempt["process_reason"], str)
                     or not _SAFE_REASON.fullmatch(
                         attempt["process_reason"])))):
        raise ContractError("INVALID_MANIFEST", "invalid repair attempt record")
    preflight = data["preflight"]
    if (type(preflight) is not dict
            or set(preflight) != {"state", "code", "pages",
                                  "original_pages"}
            or preflight["state"] not in {"not_run", "failed", "passed"}
            or (preflight["code"] is not None
                and (not isinstance(preflight["code"], str)
                     or not _SAFE_CODE.fullmatch(preflight["code"])))
            or (preflight["pages"] is not None
                and type(preflight["pages"]) is not int)
            or (preflight["original_pages"] is not None
                and type(preflight["original_pages"]) is not int)):
        raise ContractError("INVALID_MANIFEST", "invalid repair preflight record")
    if data["status"] == "repaired":
        if data["reason"] is not None:
            raise ContractError("INVALID_MANIFEST", "repaired receipt has a reason")
        if (not isinstance(data["backend_version"], str)
                or not data["backend_version"]):
            raise ContractError("INVALID_MANIFEST", "repaired receipt lacks backend version")
        if (not attempt["executed"] or attempt["exit_code"] != 0
                or attempt["process_reason"] is not None):
            raise ContractError("INVALID_MANIFEST", "repaired receipt lacks successful attempt")
        repaired = data["repaired"]
        if (type(repaired) is not dict
                or set(repaired) != {"sha256", "size"}
                or not isinstance(repaired["sha256"], str)
                or len(repaired["sha256"]) != 64
                or repaired["sha256"] == original["sha256"]
                or type(repaired["size"]) is not int
                or repaired["size"] < 1):
            raise ContractError("INVALID_MANIFEST", "invalid repaired output identity")
        try:
            int(repaired["sha256"], 16)
        except ValueError as exc:
            raise ContractError("INVALID_MANIFEST", "invalid repaired output hash") from exc
        if (preflight["state"] != "passed" or preflight["code"] is not None
                or type(preflight["pages"]) is not int
                or preflight["pages"] != preflight["original_pages"]
                or preflight["pages"] < 1):
            raise ContractError("INVALID_MANIFEST", "repaired receipt lacks preflight")
    else:
        if not isinstance(data["reason"], str) or not _SAFE_REASON.fullmatch(
                data["reason"]):
            raise ContractError("INVALID_MANIFEST", "abstained receipt lacks reason")
        if data["repaired"] is not None:
            repaired = data["repaired"]
            if (type(repaired) is not dict
                    or set(repaired) != {"sha256", "size"}
                    or not isinstance(repaired["sha256"], str)
                    or len(repaired["sha256"]) != 64
                    or type(repaired["size"]) is not int
                    or repaired["size"] < 1):
                raise ContractError("INVALID_MANIFEST", "invalid repaired identity")
            try:
                int(repaired["sha256"], 16)
            except ValueError as exc:
                raise ContractError("INVALID_MANIFEST", "invalid repaired hash") from exc
    if type(data["temporary_cleaned"]) is not bool:
        raise ContractError("INVALID_MANIFEST", "temporary_cleaned must be bool")
    if (data["status"] == "repaired"
            and data["temporary_cleaned"] is not True):
        raise ContractError("INVALID_MANIFEST", "temporary copy was not cleaned")
    limits = data["limits"]
    if type(limits) is not dict or set(limits) != {
            "max_input_bytes", "max_output_bytes", "max_pages",
            "max_stream_bytes", "timeout_seconds", "cpu_seconds",
            "memory_bytes"}:
        raise ContractError("INVALID_MANIFEST", "invalid repair limits")
    for name in ("max_input_bytes", "max_output_bytes", "max_pages",
                 "max_stream_bytes", "cpu_seconds", "memory_bytes"):
        if type(limits[name]) is not int or limits[name] < 1:
            raise ContractError("INVALID_MANIFEST", "invalid repair limit value")
    if (type(limits["timeout_seconds"]) not in (int, float)
            or isinstance(limits["timeout_seconds"], bool)
            or limits["timeout_seconds"] <= 0):
        raise ContractError("INVALID_MANIFEST", "invalid repair timeout limit")
    return data


def receipt_digest(receipt: Mapping[str, object]) -> str:
    return canonical_sha256(thaw_json(receipt))


def validate_repair_lineage(original_sha256: str, repaired_content: bytes,
                            derivation: object) -> tuple[dict[str, object], str]:
    if not isinstance(derivation, Mapping):
        raise ContractError("PDF_REPAIR_INVALID", "missing repair derivation")
    data = thaw_json(derivation)
    if (type(data) is not dict or set(data) != {
            "kind", "receipt", "receipt_sha256"} or data["kind"] != "pdf_repair"):
        raise ContractError("PDF_REPAIR_INVALID", "invalid repair derivation")
    receipt = _validate_receipt_shape(data["receipt"])
    digest = canonical_sha256(receipt)
    if digest != data["receipt_sha256"]:
        raise ContractError("PDF_REPAIR_INVALID", "repair receipt digest differs")
    if receipt["status"] != "repaired":
        raise ContractError("PDF_REPAIR_INVALID", "derivation does not hold repaired output")
    if receipt["original"]["sha256"] != original_sha256:
        raise ContractError("PDF_REPAIR_INVALID", "repair original hash differs")
    if type(repaired_content) is not bytes:
        raise ContractError("PDF_REPAIR_INVALID", "repaired bytes missing")
    if (sha256_bytes(repaired_content) != receipt["repaired"]["sha256"]
            or len(repaired_content) != receipt["repaired"]["size"]):
        raise ContractError("PDF_REPAIR_INVALID", "repaired bytes differ from receipt")
    return receipt, digest


def repair_lineage(receipt: Mapping[str, object],
                   receipt_sha256: str) -> dict[str, object]:
    data = thaw_json(receipt)
    repaired = data["repaired"]
    assert isinstance(repaired, dict)
    return {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "receipt_sha256": receipt_sha256,
        "backend": data["backend"],
        "backend_version": data["backend_version"],
        "original_sha256": data["original"]["sha256"],
        "repaired_sha256": repaired["sha256"],
        "repaired_size": repaired["size"],
    }


def repair_diagnostic_details(receipt: Mapping[str, object],
                              receipt_sha256: str) -> dict[str, object]:
    return {
        "receipt": thaw_json(receipt),
        "receipt_sha256": receipt_sha256,
    }


def validate_repair_diagnostic(details: object, *,
                               source_sha256: str | None = None,
                               require_status: str | None = None
                               ) -> tuple[dict[str, object], str]:
    if not isinstance(details, Mapping):
        raise ContractError("INVALID_MANIFEST", "repair diagnostic lacks details")
    data = thaw_json(details)
    if (type(data) is not dict
            or set(data) != {"receipt", "receipt_sha256"}):
        raise ContractError("INVALID_MANIFEST", "invalid repair diagnostic fields")
    receipt = _validate_receipt_shape(data["receipt"])
    digest = canonical_sha256(receipt)
    if digest != data["receipt_sha256"]:
        raise ContractError("INVALID_MANIFEST", "repair diagnostic digest differs")
    if source_sha256 is not None and receipt["original"]["sha256"] != source_sha256:
        raise ContractError("INVALID_MANIFEST", "repair original hash differs from source")
    if require_status is not None and receipt["status"] != require_status:
        raise ContractError("INVALID_MANIFEST", "repair receipt status does not match")
    return receipt, digest


def validate_document_repair(document) -> None:
    """Verify repair lineage embedded in a DocumentIR snapshot."""
    repairs = [item for item in document.diagnostics
               if item.code == "PDF_STRUCTURAL_REPAIR"]
    if not repairs:
        for block in document.blocks:
            for leaf in block.leaves():
                for provenance in leaf.provenance:
                    if "source_repair" in provenance.attributes:
                        raise ContractError(
                            "INVALID_MANIFEST",
                            "block has repair lineage without repair diagnostic")
        return
    if len(repairs) != 1:
        raise ContractError("INVALID_MANIFEST", "duplicate repair diagnostic")
    receipt, digest = validate_repair_diagnostic(
        repairs[0].details,
        source_sha256=document.revision.source_sha256,
        require_status="repaired")
    expected = repair_lineage(receipt, digest)
    for block in document.blocks:
        for leaf in block.leaves():
            for provenance in leaf.provenance:
                value = provenance.attributes.get("source_repair")
                if not isinstance(value, Mapping):
                    raise ContractError("INVALID_MANIFEST",
                                        "repaired block lacks provenance lineage")
                if thaw_json(value) != expected:
                    raise ContractError("INVALID_MANIFEST",
                                        "repair provenance lineage differs")


def validate_report_repair_diagnostics(diagnostics: object, *,
                                       source_sha256: str | None = None,
                                       require_status: str | None = None
                                       ) -> list[tuple[dict[str, object], str]]:
    if type(diagnostics) is not list:
        raise ContractError("INVALID_MANIFEST", "diagnostics must be a list")
    results: list[tuple[dict[str, object], str]] = []
    for item in diagnostics:
        if not isinstance(item, Mapping) or item.get("code") != "PDF_STRUCTURAL_REPAIR":
            continue
        results.append(validate_repair_diagnostic(
            item.get("details"), source_sha256=source_sha256,
            require_status=require_status))
    return results
