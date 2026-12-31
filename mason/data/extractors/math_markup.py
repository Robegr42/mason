"""Small, bounded literal token readers; no mathematical interpretation."""
from __future__ import annotations

MATHML_NAMESPACE = "http://www.w3.org/1998/Math/MathML"
OMML_NAMESPACE = "http://schemas.openxmlformats.org/officeDocument/2006/math"
MAX_TOKENS = 128
MAX_CHARS = 4_096


def mathml_tokens(element) -> tuple[str, list[dict[str, str]]] | None:
    """Read only MathML math/mrow with direct mi/mn/mo/mtext tokens."""
    tokens: list[dict[str, str]] = []

    def walk(node, depth: int) -> bool:
        if depth > 8 or len(tokens) > MAX_TOKENS:
            return False
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in {"math", "mrow"}:
            if node.text and node.text.strip():
                return False
            for child in node:
                if not walk(child, depth + 1) or (child.tail and child.tail.strip()):
                    return False
            return True
        if tag not in {"mi", "mn", "mo", "mtext"} or len(node):
            return False
        value = node.text or ""
        if not value or len(value) > MAX_CHARS or len(tokens) >= MAX_TOKENS:
            return False
        tokens.append({"kind": tag, "text": value})
        return True

    if element.tag != "{" + MATHML_NAMESPACE + "}math" or not walk(element, 0):
        return None
    text = "".join(item["text"] for item in tokens)
    return (text, tokens) if text and len(text) <= MAX_CHARS else None


def mathml_dom_tokens(element) -> tuple[str, list[dict[str, str]]] | None:
    """Apply the same token subset to the bounded HTML/XHTML DOM."""
    tokens: list[dict[str, str]] = []

    def walk(node, depth: int) -> bool:
        if depth > 8 or len(tokens) > MAX_TOKENS:
            return False
        if node.tag in {"math", "mrow"}:
            for child in node.children:
                if isinstance(child, str):
                    if child.strip():
                        return False
                elif not walk(child, depth + 1):
                    return False
            return True
        if node.tag not in {"mi", "mn", "mo", "mtext"} or len(node.children) != 1:
            return False
        value = node.children[0]
        if not isinstance(value, str) or not value or len(tokens) >= MAX_TOKENS:
            return False
        tokens.append({"kind": node.tag, "text": value})
        return True

    if element.tag != "math" or not walk(element, 0):
        return None
    text = "".join(item["text"] for item in tokens)
    return (text, tokens) if text and len(text) <= MAX_CHARS else None


def omml_tokens(element) -> tuple[str, list[dict[str, str]]] | None:
    """Read only OMML oMath/r/t; refuse fractions and other constructs."""
    tokens: list[dict[str, str]] = []
    prefix = "{" + OMML_NAMESPACE + "}"

    def walk(node, depth: int) -> bool:
        if depth > 8 or len(tokens) > MAX_TOKENS:
            return False
        if node.tag in {prefix + "oMathPara", prefix + "oMath", prefix + "r"}:
            if node.text and node.text.strip():
                return False
            for child in node:
                if not walk(child, depth + 1) or (child.tail and child.tail.strip()):
                    return False
            return True
        if node.tag != prefix + "t" or len(node):
            return False
        value = node.text or ""
        if not value or len(tokens) >= MAX_TOKENS:
            return False
        tokens.append({"kind": "t", "text": value})
        return True

    if element.tag not in {prefix + "oMath", prefix + "oMathPara"} or not walk(element, 0):
        return None
    text = "".join(item["text"] for item in tokens)
    return (text, tokens) if text and len(text) <= MAX_CHARS else None
