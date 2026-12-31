"""Integer counts only. Missing output never removes a positive from coverage."""
from collections import defaultdict, deque
from itertools import combinations

from mason.contracts import ContractError, EvidenceSpan, PermissionPurpose, exact_text_sha256
from mason.data import ExtractionState, render_document_txt, resolve_span
from tests.data.curation_benchmark import distance
from .references import MAX_BLOCKS, MAX_CHARS


def anchored(ref, doc, block, expected):
    if (block.page, block.locator) != (expected.page, expected.locator):
        return False
    rev = doc.revision
    try:
        span = EvidenceSpan(
            span_id="bench", source_id=rev.source_id, source_revision=rev.source_revision,
            document_id=rev.document_id, revision_id=rev.revision_id,
            derived_sha256=rev.derived_sha256, block_id=block.block_id,
            offset_start=0, offset_end=len(expected.text), page=expected.page,
            locator=expected.locator, excerpt_sha256=exact_text_sha256(expected.text))
        return resolve_span(doc.project_id, ref.source, doc, span,
                            PermissionPurpose.EVALUATION) == expected.text
    except ContractError:
        return False


def score(ref, result):
    positive = ref.rejection is None
    complete = result.state is ExtractionState.COMPLETE
    partial = result.state is ExtractionState.PARTIAL
    expected_failure = (not positive and result.state is ExtractionState.FAILED
                        and result.diagnostics and result.diagnostics[0].code == ref.rejection)
    doc = result.document
    text = render_document_txt(doc).text if doc else ""
    blocks = doc.leaves() if doc else ()
    limited = len(text) > MAX_CHARS or len(blocks) > MAX_BLOCKS
    if limited:
        text, blocks = "", ()
    success = complete and not limited
    metrics = {
        "decision_accuracy": [int(bool(expected_failure) or (positive and success)), 1],
        "false_accept": [int(not positive and complete), int(not positive)],
        "false_reject": [int(positive and not complete and not partial), int(positive)],
        "abstention": [int(partial or limited), 1],
        "over_limit": [int(limited), 1],
        "coverage": [int(positive and success), int(positive)],
    }
    for diagnostic in result.diagnostics:
        if ref.fmt == "pdf" and "coverage" in diagnostic.details:
            coverage = diagnostic.details["coverage"]
            pages = len(coverage["pages"])
            if "fallback" in coverage:
                tried = coverage["fallback"]["attempted_pages"]
                attempts = [a for t in tried for a in t["attempts"][1:]]
                metrics["fallback_pages"] = [sum(len(t["attempts"]) > 1 for t in tried), pages]
                metrics["backend_failures"] = [sum(a["status"] in ("failed", "missing")
                                                   for a in attempts), len(attempts)]
                metrics["selector_abstentions"] = [sum(t["selected"] is None for t in tried), len(tried)]
                metrics["additional_attempts"] = [len(attempts), pages]
            layout = coverage.get("layout")
            if layout:
                metrics["layout_abstention"] = [layout["pages_abstained"], len(layout["pages"])]
    if not positive:
        return metrics

    for prefix, expected, actual in (
        ("literal", ref.text, text),
        ("normalized", " ".join(ref.text.split()), " ".join(text.split())),
    ):
        metrics[prefix + "_cer"] = [distance(expected, actual), len(expected)]
        metrics[prefix + "_wer"] = [distance(expected.split(), actual.split()), len(expected.split())]

    positions = defaultdict(deque)
    for i, block in enumerate(blocks):
        positions[block.text].append(i)
    matched = []
    correct_kind = anchors = 0
    for leaf in ref.leaves:
        if positions[leaf.text]:
            index = positions[leaf.text].popleft()
            matched.append(index)
            block = blocks[index]
            correct_kind += block.kind == leaf.kind
            anchors += anchored(ref, doc, block, leaf)
    count = len(ref.leaves)
    metrics.update({
        "block_recall": [len(matched), count],
        "block_precision": [len(matched), len(blocks)],
        "block_kind": [correct_kind, count],
        "block_order": [sum(i < j for i, j in combinations(matched, 2)), count * (count - 1) // 2],
        "anchor_precision": [anchors, len(blocks)],
        "anchor_recall": [anchors, count],
    })
    if ref.cid:
        recovered = any(d.code == "PDF_CHARACTER_RECOVERY" and
                        any(p["status"] == "recovered" for p in d.details["recovery"]["pages"])
                        for d in result.diagnostics)
        metrics["cid_exact"] = [int(recovered and success and text == ref.text), 1]
    return metrics


def aggregate(rows):
    totals = {}
    for row in rows:
        for name, (hits, total) in row.items():
            pair = totals.setdefault(name, [0, 0])
            pair[0] += hits
            pair[1] += total
    return totals


LOWER = {"false_accept", "false_reject", "abstention", "over_limit", "layout_abstention",
         "literal_cer", "literal_wer", "normalized_cer", "normalized_wer"}


def regressions(base, candidate):
    worse = []
    for name, (old, n) in base.items():
        new, m = candidate.get(name, (0, 0))
        if n and (not m or (new * n - old * m) * (1 if name in LOWER else -1) > 0):
            worse.append(name)
    return sorted(worse)
