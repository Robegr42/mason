from __future__ import annotations

import unittest

from mason.contracts import (
    ContractError,
    DocumentRevision,
    EvidenceSpan,
    PermissionPurpose,
    PermissionStatus,
    SourcePermission,
    SourceRecord,
    SourceStatus,
    SpanCoverage,
    canonical_json_bytes,
    canonical_json_text,
    canonical_sha256,
    exact_text_sha256,
    parse_json,
    parse_json_object,
)
from tests.contracts.fixtures import (
    DERIVED_SHA,
    DOCUMENT_ID,
    DOC_REVISION_ID,
    EXCERPT,
    PROJECT_ID,
    SOURCE_ID,
    SOURCE_REVISION,
    SOURCE_SHA,
    make_document_revision,
    make_evidence_span,
    make_source_permission,
    make_source_record,
)


class ContractRoundTripTests(unittest.TestCase):
    def _round_trip(self, entity: object) -> tuple[str, str]:
        raw = canonical_json_text(entity.to_dict())  # type: ignore[attr-defined]
        restored = type(entity).from_dict(parse_json_object(raw))  # type: ignore[attr-defined]
        self.assertEqual(restored, entity)
        self.assertEqual(canonical_json_text(restored.to_dict()), raw)
        self.assertEqual(canonical_sha256(restored.to_dict()), canonical_sha256(entity.to_dict()))
        return raw, canonical_sha256(entity.to_dict())

    def test_round_trip_permission(self) -> None:
        permission = make_source_permission()
        raw, _ = self._round_trip(permission)
        self.assertIn('"schema_version":"1.0"', raw)
        self.assertIn('"record_type":"source_permission"', raw)
        self.assertIn('"allow_remote_processing":false', raw)

    def test_round_trip_source_record(self) -> None:
        record = make_source_record()
        raw, _ = self._round_trip(record)
        self.assertIn('"permissions":[{', raw)
        self.assertEqual(record.permissions[0].purpose, PermissionPurpose.CONSTITUTIONAL_SOURCES)

    def test_round_trip_document_revision(self) -> None:
        revision = make_document_revision()
        raw, _ = self._round_trip(revision)
        self.assertIn('"ir_schema_version":"1.0"', raw)

    def test_round_trip_span_with_and_without_excerpt(self) -> None:
        with_excerpt = make_evidence_span(with_excerpt=True)
        self._round_trip(with_excerpt)
        self.assertEqual(with_excerpt.offset_end - with_excerpt.offset_start, len(EXCERPT))
        self.assertEqual(with_excerpt.excerpt, EXCERPT)
        self.assertEqual(with_excerpt.coverage, SpanCoverage.FULL_BLOCK)

        structural_only = make_evidence_span(with_excerpt=False)
        self._round_trip(structural_only)
        self.assertIsNone(structural_only.excerpt)
        self.assertEqual(structural_only.coverage, SpanCoverage.UNKNOWN)

    def test_key_order_does_not_change_canonical_bytes_or_digest(self) -> None:
        record = make_source_record()
        mapping = record.to_dict()
        reordered = dict(reversed(list(mapping.items())))
        restored = SourceRecord.from_dict(reordered)
        self.assertEqual(restored, record)
        self.assertEqual(canonical_json_bytes(mapping), canonical_json_bytes(restored.to_dict()))
        self.assertEqual(canonical_sha256(mapping), canonical_sha256(restored.to_dict()))

    def test_semantic_change_and_list_order_change_digest(self) -> None:
        record = make_source_record()
        mapping = record.to_dict()
        changed = dict(mapping)
        changed["title"] = "Otro título"
        self.assertNotEqual(
            canonical_sha256(mapping),
            canonical_sha256(changed),
        )
        swapped = dict(mapping)
        swapped["permissions"] = list(reversed(mapping["permissions"]))
        self.assertNotEqual(
            canonical_sha256(mapping),
            canonical_sha256(SourceRecord.from_dict(swapped).to_dict()),
        )
        self.assertNotEqual(
            canonical_json_text({"items": [1, 2]}),
            canonical_json_text({"items": [2, 1]}),
        )

    def test_unicode_text_is_preserved_and_not_normalized(self) -> None:
        composed = "caf\u00e9"
        decomposed = "cafe\u0301"
        self.assertNotEqual(composed, decomposed)
        base = make_source_record()
        first = SourceRecord.from_dict({**base.to_dict(), "title": composed})
        second = SourceRecord.from_dict({**base.to_dict(), "title": decomposed})
        self.assertEqual(first.title, composed)
        self.assertEqual(second.title, decomposed)
        self.assertNotEqual(canonical_sha256(first.to_dict()), canonical_sha256(second.to_dict()))
        raw = canonical_json_text(first.to_dict())
        self.assertIn(composed, raw)
        restored = SourceRecord.from_dict(parse_json_object(raw))
        self.assertEqual(restored.title, composed)


class ContractCanonicalTests(unittest.TestCase):
    def test_canonical_format_is_compact_sorted_and_utf8(self) -> None:
        raw = canonical_json_text({"b": "á", "a": [1, True, None]})
        self.assertEqual(raw, '{"a":[1,true,null],"b":"á"}')
        self.assertEqual(canonical_json_bytes({"b": "á", "a": 1}), b'{"a":1,"b":"\xc3\xa1"}')

    def test_reject_non_finite_and_unsupported_types(self) -> None:
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ContractError) as ctx:
                canonical_json_text({"x": value})
            self.assertEqual(ctx.exception.code, "NON_FINITE_NUMBER")
        for value in ({1, 2}, b"bytes", object()):
            with self.assertRaises(ContractError) as ctx:
                canonical_json_text({"x": value})
            self.assertEqual(ctx.exception.code, "UNSUPPORTED_JSON_TYPE")
        with self.assertRaises(ContractError) as ctx:
            canonical_json_text({1: "x"})
        self.assertEqual(ctx.exception.code, "INVALID_JSON_KEY")

    def test_reject_lone_surrogate_text(self) -> None:
        with self.assertRaises(ContractError) as ctx:
            canonical_json_text({"x": "\ud800"})
        self.assertEqual(ctx.exception.code, "INVALID_UNICODE")
        with self.assertRaises(ContractError) as ctx:
            exact_text_sha256("\ud800")
        self.assertEqual(ctx.exception.code, "INVALID_UNICODE")

    def test_strict_json_parser_rejects_ambiguous_input(self) -> None:
        for raw, expected_code in (
            ('{"a": 1, "a": 2}', "DUPLICATE_JSON_KEY"),
            ('{"a": NaN}', "INVALID_JSON_CONSTANT"),
            ('{"a": Infinity}', "INVALID_JSON_CONSTANT"),
            ("{not json}", "INVALID_JSON"),
            ("[]", "JSON_ROOT_NOT_OBJECT"),
        ):
            with self.assertRaises(ContractError) as ctx:
                parse_json_object(raw)
            self.assertEqual(ctx.exception.code, expected_code)
        with self.assertRaises(ContractError) as ctx:
            parse_json(b"\xff\xfe")
        self.assertEqual(ctx.exception.code, "INVALID_UTF8")


class ContractValidationTests(unittest.TestCase):
    def test_reject_invalid_identifiers_hashes_and_timestamps(self) -> None:
        with self.assertRaises(ContractError) as ctx:
            make_source_permission().__class__(
                purpose=PermissionPurpose.KNOWLEDGE,
                status=PermissionStatus.ALLOWED,
                decided_at="2026-12-22 10:00:00",
            )
        self.assertEqual(ctx.exception.code, "INVALID_TIMESTAMP")

        with self.assertRaises(ContractError) as ctx:
            SourceRecord(
                project_id=PROJECT_ID,
                source_id="bad id with spaces",
                source_revision=SOURCE_REVISION,
                source_type="text/markdown",
                source_sha256=SOURCE_SHA,
            )
        self.assertEqual(ctx.exception.code, "INVALID_ID")

        with self.assertRaises(ContractError) as ctx:
            DocumentRevision(
                document_id=DOCUMENT_ID,
                revision_id=DOC_REVISION_ID,
                source_id=SOURCE_ID,
                source_revision=SOURCE_REVISION,
                source_sha256=SOURCE_SHA.upper(),
                derived_sha256=DERIVED_SHA,
                extractor_name="mason.text",
                extractor_version="1.0",
            )
        self.assertEqual(ctx.exception.code, "INVALID_HASH")

    def test_reject_invalid_span_offsets_and_local_excerpt_mismatch(self) -> None:
        base = make_evidence_span(with_excerpt=True)
        with self.assertRaises(ContractError) as ctx:
            type(base).from_dict({**base.to_dict(), "offset_end": base.offset_start})
        self.assertEqual(ctx.exception.code, "INVALID_OFFSET")
        with self.assertRaises(ContractError) as ctx:
            type(base).from_dict({**base.to_dict(), "offset_start": -1})
        self.assertEqual(ctx.exception.code, "INVALID_OFFSET")
        with self.assertRaises(ContractError) as ctx:
            type(base).from_dict({**base.to_dict(), "offset_end": True})
        self.assertEqual(ctx.exception.code, "INVALID_TYPE")
        with self.assertRaises(ContractError) as ctx:
            type(base).from_dict({**base.to_dict(), "excerpt": "texto más corto"})
        self.assertEqual(ctx.exception.code, "OFFSET_LENGTH_MISMATCH")
        with self.assertRaises(ContractError) as ctx:
            type(base).from_dict({**base.to_dict(), "excerpt_sha256": "0" * 64})
        self.assertEqual(ctx.exception.code, "EXCERPT_HASH_MISMATCH")
        with self.assertRaises(ContractError) as ctx:
            type(base).from_dict({**base.to_dict(), "page": 0})
        self.assertEqual(ctx.exception.code, "INVALID_OFFSET")

    def test_permission_and_record_consistency(self) -> None:
        with self.assertRaises(ContractError) as ctx:
            make_source_permission(
                status=PermissionStatus.REVIEW_REQUIRED,
                allow_remote_processing=True,
            )
        self.assertEqual(ctx.exception.code, "INVALID_STATE")

        record = make_source_record()
        duplicate = make_source_permission()
        with self.assertRaises(ContractError) as ctx:
            type(record).from_dict(
                {**record.to_dict(), "permissions": [duplicate.to_dict(), duplicate.to_dict()]}
            )
        self.assertEqual(ctx.exception.code, "DUPLICATE_ITEM")

        with self.assertRaises(ContractError) as ctx:
            DocumentRevision(
                document_id=DOCUMENT_ID,
                revision_id=DOC_REVISION_ID,
                source_id=SOURCE_ID,
                source_revision=SOURCE_REVISION,
                source_sha256=SOURCE_SHA,
                derived_sha256=DERIVED_SHA,
                extractor_name="mason.text",
                extractor_version="1.0",
                parent_revision_id=DOC_REVISION_ID,
            )
        self.assertEqual(ctx.exception.code, "INVALID_STATE")

    def test_reject_unknown_schema_unknown_fields_and_missing_fields(self) -> None:
        permission = make_source_permission()
        mapping = permission.to_dict()
        with self.assertRaises(ContractError) as ctx:
            SourcePermission.from_dict({**mapping, "schema_version": "2.0"})
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_SCHEMA_VERSION")
        with self.assertRaises(ContractError) as ctx:
            SourcePermission.from_dict({**mapping, "authority": "binding"})
        self.assertEqual(ctx.exception.code, "UNKNOWN_FIELD")
        partial = dict(mapping)
        partial.pop("purpose")
        with self.assertRaises(ContractError) as ctx:
            SourcePermission.from_dict(partial)
        self.assertEqual(ctx.exception.code, "MISSING_FIELD")
        with self.assertRaises(ContractError) as ctx:
            SourcePermission.from_dict({**mapping, "record_type": "source_record"})
        self.assertEqual(ctx.exception.code, "RECORD_TYPE_MISMATCH")
        with self.assertRaises(ContractError) as ctx:
            SourceRecord.from_dict({**make_source_record().to_dict(), "status": "magic"})
        self.assertEqual(ctx.exception.code, "INVALID_ENUM")

    def test_remote_processing_defaults_to_false(self) -> None:
        permission = SourcePermission(
            purpose=PermissionPurpose.KNOWLEDGE,
            status=PermissionStatus.UNKNOWN,
        )
        self.assertFalse(permission.allow_remote_processing)
        self.assertEqual(permission.status, PermissionStatus.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
