"""Conservative comparison regions. Never edit or detach a snapshot."""
import re

from mason.contracts import exact_text_sha256

_LEGAL = re.compile(r"\b(?:artículo|article|cláusula|section|deberá|shall|excepto|salvo)\b", re.I)
_KINDS = (("quote", ("quote", "citation")), ("verse", ("poem", "verse", "song")),
          ("formula", ("math", "equation", "formula")), ("code", ("code", "preformatted")),
          ("legal", ("legal", "clause")))


def _classify(kind, text):
    for label, markers in _KINDS:
        if any(marker in kind for marker in markers):
            return label
    if text.startswith((">", "«", '"', "“", "‘")):
        return "quote"
    if text.startswith(("```", "~~~", "    ", "def ", "class ")) or "`" in text:
        return "code"
    if "$" in text or "=" in text or "\\[" in text:
        return "formula"
    if _LEGAL.search(text):
        return "legal"
    return "review"


def regions(document, *, limit=128):
    """One bounded index of exact line intervals per document, including repeats."""
    found = {}
    count = 0
    truncated = False

    def leaves(block, kinds):
        kinds = kinds + "/" + block.kind.lower()
        if not block.children:
            yield block, kinds
        for child in block.children:
            yield from leaves(child, kinds)

    for root in document.blocks:
        for block, kinds in leaves(root, ""):
            text = block.text or ""
            for match in re.finditer(r"[^\r\n]+", text):
                line = match.group()
                if len(line.strip()) < 8:
                    continue
                if count == limit:
                    truncated = True
                    break
                count += 1
                found.setdefault(line, []).append({
                    "block_id": block.block_id, "start": match.start(), "end": match.end(),
                    "sha256": exact_text_sha256(line), "protection": _classify(kinds, line),
                })
            if truncated:
                break
        if truncated:
            break
    for positions in found.values():
        if len(positions) > 1:
            for region in positions:
                if region["protection"] == "review":
                    region["protection"] = "refrain"
    return found, truncated


def shared(left, right, *, limit=8):
    """Compare the underlying strings. Return anchors, never text."""
    lines = sorted(set(left).intersection(right), key=exact_text_sha256)
    return [{"left": left[line][0], "right": right[line][0],
             "left_count": len(left[line]), "right_count": len(right[line])}
            for line in lines[:limit]], len(lines)
