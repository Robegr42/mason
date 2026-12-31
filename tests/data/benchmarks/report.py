"""Compare the same authorized bytes. Detailed rows are local only."""
from collections import Counter
from dataclasses import asdict
from time import perf_counter

from mason.data import PdfExtractor
from .engines import POLICIES, comparisons, engine
from .metrics import aggregate, regressions, score
from .references import (MAX_BLOCKS, MAX_BYTES, MAX_CHARS, digest, load,
                         manifest_digest, validate)


def evaluate(version, refs, resolve, read, *, split="test", backends=False):
    refs = sorted(refs, key=lambda r: r.key)
    validate(refs)
    if not version or split not in ("tune", "dev", "test"):
        raise ValueError("invalid version or split")
    selected = [r for r in refs if r.split == split]
    extra = comparisons() if backends else {}
    policies = {**POLICIES, **extra}
    config = {"pdf": {k: asdict(PdfExtractor(**v)) for k, v in policies.items()},
              "max_chars": MAX_CHARS, "max_bytes": MAX_BYTES, "max_blocks": MAX_BLOCKS,
              "extractors": {r.fmt: asdict(engine(r.fmt, "layout"))
                             for r in selected if r.fmt != "pdf"}}
    details, excluded = {}, {}
    elapsed = Counter()
    for ref in selected:
        source, reason = load(ref, resolve, read)
        if reason:
            excluded[ref.key] = reason
            continue
        row = {}
        for mode in policies:
            if mode in extra and ref.fmt != "pdf":
                continue
            extractor = (PdfExtractor(**extra[mode]) if mode in extra else engine(ref.fmt, mode))
            start = perf_counter()
            result = extractor.extract(source)
            elapsed[mode] += perf_counter() - start
            counts = score(ref, result)
            baseline = "structure" if mode in extra else "layout"
            row[mode] = {"counts": counts, "state": result.state.value,
                         "codes": [d.code for d in result.diagnostics],
                         "worse": regressions(row[baseline]["counts"], counts) if mode != baseline else []}
            if mode in extra:
                decisions = Counter()
                failures = Counter()
                for d in result.diagnostics:
                    fallback = d.details.get("coverage", {}).get("fallback", {})
                    for page in fallback.get("attempted_pages", ()):
                        decisions[page["reason"]] += 1
                        for attempt in page["attempts"][1:]:
                            if attempt["status"] in ("missing", "failed"):
                                failures[attempt["reason"] or "unknown"] += 1
                row[mode]["selector_reasons"] = dict(decisions)
                row[mode]["backend_errors"] = dict(failures)
        details[ref.key] = row

    def summary(items):
        rows = [details[r.key] for r in items if r.key in details]
        return {"evaluated": [len(rows), len(items)],
                "metrics": {m: aggregate(row[m]["counts"] for row in rows if m in row)
                            for m in policies},
                "regressed_cases": {m: sum(bool(row[m]["worse"]) for row in rows if m in row)
                                    for m in policies}}

    categories = {}
    for attr in ("fmt", "profile", "language"):
        categories[attr] = {
            val: summary([r for r in selected if getattr(r, attr) == val])
            for val in sorted({getattr(r, attr) for r in selected})}
    return {"schema": "curation-eval-1", "dataset": version, "split": split,
            "dataset_sha256": manifest_digest(version, refs), "config": config,
            "config_sha256": digest(config), "summary": summary(selected),
            "categories": categories, "cases": details, "excluded": excluded,
            "seconds": dict(elapsed)}


def shared(report):
    """No labels, hashes, paths, per-case codes or timings from private material."""
    return {"schema": report["schema"], "config_sha256": report["config_sha256"],
            "summary": report["summary"], "excluded": dict(Counter(report["excluded"].values()))}
