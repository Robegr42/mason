"""Privacy gates for ingestion, snapshot creation and reporting."""
from collections.abc import Mapping

from mason.contracts import canonical_sha256
from mason.data.document import Diagnostic, Severity
from mason.data import privacy


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, child in value.items():
            yield key
            yield from _strings(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _strings(child)


def _values(block):
    if block.text:
        yield block.text
    yield block.section
    yield block.locator
    yield from _strings(block.attributes)
    for item in block.provenance:
        yield item.locator
        yield item.section
        yield from _strings(item.attributes)
    for child in block.children:
        yield from _values(child)


def document_values(extracted, document, text):
    yield text
    for doc in (extracted,) if document == extracted else (extracted, document):
        for block in doc.blocks:
            yield from _values(block)
        # Inline tags can split an email or a configured credential marker.
        yield "".join(leaf.text or "" for leaf in doc.leaves())
        for diag in doc.diagnostics:
            yield from _strings(diag.to_dict())


def assess(config, source, fmt, stage, values, revision=None):
    effective = config.effective_dict()
    effective["data_curation"]["privacy"].pop("reviews")
    details = config.privacy.assess(source, values, stage=stage, context={
        "config": canonical_sha256(effective), "format": fmt, "revision": revision})
    details.update(format=fmt, language=source.language or "und",
                   profile=config.quality.profile if config.quality else "general")
    blocked = details["action"] in ("quarantine", "reject")
    diagnostic = Diagnostic("PRIVACY_DECISION", "Local privacy assessment",
                            Severity.WARNING if blocked else Severity.INFO,
                            "privacy", details=details)
    if not blocked:
        return diagnostic, None
    return diagnostic, Diagnostic(details["reasons"][0],
                                  "Source withheld by local privacy policy",
                                  Severity.ERROR, "privacy")


def safe_paths(entries, project_id):
    """Map sensitive file names to opaque report paths, including alias links."""
    result = {}
    for row in entries:
        path = row["path"]
        try:
            sensitive = any(privacy.detect(path, {"secret", "email", "ssn"}))
        except Exception:
            sensitive = True
        if sensitive:
            result[path] = "private-" + canonical_sha256({"project": project_id, "path": path})
    for row in entries:
        path = row["path"]
        row["path"] = result.get(path, path)
        for diag in row["diagnostics"]:
            details = diag.get("details", {})
            if diag["code"] in ("DUPLICATE_CONTENT", "SOURCE_ALIAS"):
                ref = details["representative"]
                details["representative"] = result.get(ref, ref)
            if row["status"] in ("error", "rejected", "omitted") and diag["code"] != "PRIVACY_DECISION":
                # Untrusted exception messages may quote paths or parsed input.
                diag["message"] = "Document unavailable"
                diag.pop("locator", None)
                if diag["code"] != "PDF_STRUCTURAL_REPAIR":
                    diag.pop("details", None)
    entries.sort(key=lambda row: row["path"])
    return result
