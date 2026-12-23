"""Validación de respuestas estructuradas antes de crear objetos (CAI-04).

No convierte la respuesta en ``Candidate`` ni entidades normativas. La
verificación documental completa pertenece a CAI-03/05; aquí se comprueba
JSON estricto, schema, tamaños, enums, referencias a spans permitidos y
coincidencia exacta de la cita con el excerpt/hash del span.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import TypeAlias

from mason.contracts import EvidenceSpan, exact_text_sha256
from mason.contracts.canonical import canonical_json_text, parse_json
from mason.contracts.errors import ContractError

from .errors import ProviderError, ProviderErrorCode

JsonValue: TypeAlias = (
    None
    | bool
    | int
    | float
    | str
    | list["JsonValue"]
    | dict[str, "JsonValue"]
)

_ALLOWED_SCHEMA_KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "const",
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "minimum",
        "maximum",
        "pattern",
        "description",
        "title",
        "$schema",
        "$id",
    }
)
_ALLOWED_TYPES = frozenset(
    {"object", "array", "string", "integer", "number", "boolean", "null"}
)
_MAX_NESTING = 64


class _SchemaViolation(Exception):
    def __init__(
        self,
        path: str,
        keyword: str,
        message: str,
        *,
        missing_field: str | None = None,
    ) -> None:
        self.path = path
        self.keyword = keyword
        self.message = message
        self.missing_field = missing_field
        super().__init__(message)


def _violation(
    path: str,
    keyword: str,
    message: str,
    *,
    missing_field: str | None = None,
) -> _SchemaViolation:
    return _SchemaViolation(
        path,
        keyword,
        message,
        missing_field=missing_field,
    )


def _json_equal(left: object, right: object) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if type(left) in (int, float) and type(right) in (int, float):
        return float(left) == float(right)
    if type(left) is not type(right):
        return False
    if type(left) is list:
        return len(left) == len(right) and all(  # type: ignore[arg-type]
            _json_equal(a, b) for a, b in zip(left, right)  # type: ignore[arg-type]
        )
    if type(left) is dict:
        return left.keys() == right.keys() and all(  # type: ignore[union-attr]
            _json_equal(left[key], right[key]) for key in left  # type: ignore[index]
        )
    return left == right


def _type_matches(value: object, expected: str) -> bool:
    if expected == "object":
        return type(value) is dict
    if expected == "array":
        return type(value) is list
    if expected == "string":
        return type(value) is str
    if expected == "integer":
        return type(value) is int
    if expected == "number":
        return type(value) in (int, float) and math.isfinite(float(value))
    if expected == "boolean":
        return type(value) is bool
    if expected == "null":
        return value is None
    return False


def _check_schema(schema: object, path: str) -> dict[str, object]:
    if type(schema) is not dict:
        raise _violation(path, "schema", "schema node must be a JSON object")
    unknown = sorted(set(schema) - _ALLOWED_SCHEMA_KEYWORDS)
    if unknown:
        raise _violation(
            path,
            "schema",
            "schema contains unsupported keywords: " + ", ".join(unknown[:5]),
        )
    if "type" in schema:
        expected = schema["type"]
        if type(expected) is str:
            if expected not in _ALLOWED_TYPES:
                raise _violation(path, "type", "schema has an unsupported type")
        elif type(expected) is list and expected:
            for item in expected:
                if type(item) is not str or item not in _ALLOWED_TYPES:
                    raise _violation(path, "type", "schema has an invalid type list")
        else:
            raise _violation(path, "type", "schema type must be a type or type list")
    return schema


def _validate_instance(
    value: object,
    schema: object,
    path: str,
    depth: int,
) -> None:
    node = _check_schema(schema, path)
    if depth > _MAX_NESTING:
        raise _violation(path, "maxDepth", "response nesting exceeds maximum depth")

    if "type" in node:
        expected = node["type"]
        types = (expected,) if type(expected) is str else expected
        if not any(_type_matches(value, item) for item in types):  # type: ignore[arg-type]
            raise _violation(path, "type", "value does not match the required JSON type")

    if "enum" in node:
        allowed = node["enum"]
        if type(allowed) is not list or not allowed:
            raise _violation(path, "enum", "schema enum must be a non-empty array")
        if not any(_json_equal(value, item) for item in allowed):
            raise _violation(path, "enum", "value is not in the allowed enum")

    if "const" in node and not _json_equal(value, node["const"]):
        raise _violation(path, "const", "value does not match the required constant")

    if type(value) is dict:
        properties = node.get("properties", {})
        if type(properties) is not dict:
            raise _violation(path, "properties", "schema properties must be an object")
        for key in properties:
            if type(key) is not str:
                raise _violation(path, "properties", "schema property names must be strings")
        required = node.get("required", [])
        if type(required) is not list or any(type(item) is not str for item in required):
            raise _violation(path, "required", "schema required must be an array of strings")
        for field_name in required:
            if field_name not in value:
                raise _violation(
                    path,
                    "required",
                    f"missing required field {field_name!r}",
                    missing_field=field_name,
                )
        additional = node.get("additionalProperties", True)
        if type(additional) is not bool:
            raise _violation(
                path,
                "additionalProperties",
                "schema additionalProperties must be boolean",
            )
        for key, item in value.items():
            if key in properties:
                child_path = f"{path}.{key}"
                _validate_instance(item, properties[key], child_path, depth + 1)
            elif not additional:
                # Do not echo arbitrary model field names in logs/diagnostics.
                raise _violation(
                    path,
                    "additionalProperties",
                    "object contains a field not allowed by schema",
                )
            else:
                _validate_instance(item, {}, f"{path}.{{additional}}", depth + 1)

    if type(value) is list:
        min_items = node.get("minItems", 0)
        max_items = node.get("maxItems")
        if type(min_items) is not int or min_items < 0:
            raise _violation(path, "minItems", "schema minItems must be a non-negative integer")
        if len(value) < min_items:
            raise _violation(path, "minItems", "array has fewer items than allowed")
        if max_items is not None:
            if type(max_items) is not int or max_items < 0:
                raise _violation(
                    path,
                    "maxItems",
                    "schema maxItems must be a non-negative integer",
                )
            if len(value) > max_items:
                raise _violation(path, "maxItems", "array has more items than allowed")
        if "items" in node:
            items_schema = node["items"]
            if type(items_schema) is not dict:
                raise _violation(path, "items", "schema items must be an object")
            for index, item in enumerate(value):
                _validate_instance(
                    item,
                    items_schema,
                    f"{path}[{index}]",
                    depth + 1,
                )

    if type(value) is str:
        min_length = node.get("minLength", 0)
        max_length = node.get("maxLength")
        if type(min_length) is not int or min_length < 0:
            raise _violation(
                path,
                "minLength",
                "schema minLength must be a non-negative integer",
            )
        if len(value) < min_length:
            raise _violation(path, "minLength", "string is shorter than allowed")
        if max_length is not None:
            if type(max_length) is not int or max_length < 0:
                raise _violation(
                    path,
                    "maxLength",
                    "schema maxLength must be a non-negative integer",
                )
            if len(value) > max_length:
                raise _violation(path, "maxLength", "string is longer than allowed")
        if "pattern" in node:
            pattern = node["pattern"]
            if type(pattern) is not str:
                raise _violation(path, "pattern", "schema pattern must be a string")
            try:
                matched = re.search(pattern, value)
            except re.error as exc:
                raise _violation(path, "pattern", "schema pattern is invalid") from exc
            if matched is None:
                raise _violation(path, "pattern", "string does not match the required pattern")

    if type(value) in (int, float) and not isinstance(value, bool):
        if not math.isfinite(float(value)):
            raise _violation(path, "type", "number must be finite")
        minimum = node.get("minimum")
        maximum = node.get("maximum")
        if minimum is not None:
            if type(minimum) not in (int, float) or isinstance(minimum, bool):
                raise _violation(path, "minimum", "schema minimum must be a number")
            if value < minimum:
                raise _violation(path, "minimum", "number is below the allowed minimum")
        if maximum is not None:
            if type(maximum) not in (int, float) or isinstance(maximum, bool):
                raise _violation(path, "maximum", "schema maximum must be a number")
            if value > maximum:
                raise _violation(path, "maximum", "number exceeds the allowed maximum")


def _error_from_violation(violation: _SchemaViolation) -> ProviderError:
    code = ProviderErrorCode.INVALID_SCHEMA
    if violation.missing_field in ("citations", "excerpt", "span_id"):
        code = ProviderErrorCode.MISSING_EVIDENCE
    elif violation.path.endswith(".citations") and violation.keyword in {
        "minItems",
        "minLength",
        "required",
        "type",
    }:
        code = ProviderErrorCode.MISSING_EVIDENCE
    elif violation.keyword in {"minLength", "required"} and ".citations[" in violation.path:
        if violation.path.endswith(".excerpt") or violation.path.endswith(".span_id") or violation.missing_field in {"excerpt", "span_id"}:
            code = ProviderErrorCode.MISSING_EVIDENCE
    message = f"response schema violation at {violation.path}: {violation.message}"
    return ProviderError(code, message)


def _parse_raw_json(raw_text: str, max_bytes: int) -> object:
    if type(raw_text) is not str:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "provider response must be text",
        )
    try:
        raw_bytes = raw_text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "provider response is not valid UTF-8",
        ) from exc
    if max_bytes is not None and len(raw_bytes) > max_bytes:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "provider response exceeds maximum size",
        )
    try:
        return parse_json(raw_text)
    except ContractError as exc:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            f"provider response is not strict JSON ({exc.code})",
        ) from exc


def _validate_evidence(payload: object, spans: Sequence[EvidenceSpan]) -> None:
    if type(payload) is not dict:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "extraction response root must be a JSON object",
        )
    candidates = payload.get("candidates")
    if type(candidates) is not list:
        return
    spans_by_id: dict[str, EvidenceSpan] = {}
    for span in spans:
        if not isinstance(span, EvidenceSpan):
            raise ProviderError(
                ProviderErrorCode.INVALID_SPAN,
                "evidence context must contain EvidenceSpan instances",
            )
        spans_by_id[span.span_id] = span
    for candidate_index, candidate in enumerate(candidates):
        if type(candidate) is not dict:
            continue
        citations = candidate.get("citations")
        if type(citations) is not list or not citations:
            raise ProviderError(
                ProviderErrorCode.MISSING_EVIDENCE,
                f"candidate {candidate_index} requires at least one evidence citation",
            )
        for citation_index, citation in enumerate(citations):
            if type(citation) is not dict:
                continue
            span_id = citation.get("span_id")
            excerpt = citation.get("excerpt")
            if type(excerpt) is not str or not excerpt.strip():
                raise ProviderError(
                    ProviderErrorCode.MISSING_EVIDENCE,
                    (
                        f"candidate {candidate_index} citation {citation_index} "
                        "is missing an exact excerpt"
                    ),
                )
            span = spans_by_id.get(span_id) if type(span_id) is str else None
            if span is None:
                raise ProviderError(
                    ProviderErrorCode.INVALID_SPAN,
                    (
                        f"candidate {candidate_index} citation {citation_index} "
                        "references an unknown evidence span"
                    ),
                )
            if span.excerpt is not None and excerpt != span.excerpt:
                raise ProviderError(
                    ProviderErrorCode.INVALID_SPAN,
                    (
                        f"candidate {candidate_index} citation {citation_index} "
                        "does not match the evidence span excerpt"
                    ),
                )
            try:
                excerpt_sha256 = exact_text_sha256(excerpt)
            except ContractError as exc:
                raise ProviderError(
                    ProviderErrorCode.INVALID_SPAN,
                    (
                        f"candidate {candidate_index} citation {citation_index} "
                        "contains invalid Unicode text"
                    ),
                ) from exc
            if excerpt_sha256 != span.excerpt_sha256:
                raise ProviderError(
                    ProviderErrorCode.INVALID_SPAN,
                    (
                        f"candidate {candidate_index} citation {citation_index} "
                        "does not match the evidence span hash"
                    ),
                )


def validate_payload(
    payload: object,
    response_schema: dict[str, object],
    *,
    spans: Sequence[EvidenceSpan] | None = None,
    require_span_evidence: bool = False,
) -> object:
    try:
        _validate_instance(payload, response_schema, "$", 0)
    except _SchemaViolation as exc:
        raise _error_from_violation(exc) from exc
    try:
        canonical_json_text(payload)
    except ContractError as exc:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "response contains invalid Unicode or non-canonical JSON values",
        ) from exc
    if require_span_evidence:
        _validate_evidence(payload, spans if spans is not None else ())
    return payload


def validate_structured_response(
    raw_text: str,
    response_schema: dict[str, object],
    *,
    max_bytes: int = 200_000,
) -> object:
    payload = _parse_raw_json(raw_text, max_bytes)
    return validate_payload(payload, response_schema)


def validate_extraction_response(
    raw_text: str,
    response_schema: dict[str, object],
    spans: Sequence[EvidenceSpan],
    *,
    max_bytes: int = 200_000,
) -> dict[str, object]:
    payload = _parse_raw_json(raw_text, max_bytes)
    validate_payload(
        payload,
        response_schema,
        spans=spans,
        require_span_evidence=True,
    )
    if type(payload) is not dict:
        raise ProviderError(
            ProviderErrorCode.INVALID_SCHEMA,
            "extraction response root must be a JSON object",
        )
    return payload
