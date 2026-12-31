from dataclasses import replace
from unittest.mock import patch

from mason.contracts import (ContractError, PermissionPurpose, PermissionStatus,
                             SourcePermission)
from tests.data.curation_case import CurationCase, make_source

INDEX = "  identity_index: true\n"


class IdentityTests(CurationCase):
    def test_binary_copies_have_independent_purposes(self):
        raw = b"Same bytes"
        files = {"a.txt": raw, "b.txt": raw}
        train = make_source(raw, document_id="train")
        constitution = make_source(raw, document_id="constitution", permissions=(
            SourcePermission(purpose=PermissionPurpose.CONSTITUTIONAL_SOURCES,
                             status=PermissionStatus.ALLOWED),))
        sources = {"a.txt": train, "b.txt": constitution}
        result, rows = self.execute(files, INDEX, sources=sources)
        self.assertEqual(len(result.document_ir_manifest.documents), 2)
        self.assertEqual([r["status"] for r in rows], ["accepted", "not_assigned"])
        from mason.data.identity_index import IdentityIndex
        index = IdentityIndex(self.storage, "proj1")
        self.assertEqual(index.representatives("sample", "training"), ("train",))
        self.assertEqual(index.representatives("sample", "constitutional_sources"), ("constitution",))
        sources["a.txt"] = replace(train, permissions=())
        self.execute(files, INDEX, run="revoked", sources=sources)
        self.assertEqual(index.representatives("revoked", "training"), ())
        self.assertEqual(index.representatives("sample", "training"), ("train",))

    def test_repeat_rebuild_and_isolation(self):
        files = {"a.txt": b"Same", "b.txt": b"\xef\xbb\xbfSame", "c.txt": b"Other"}
        result, rows = self.execute(files, INDEX)
        from mason.data.identity_index import IdentityIndex
        index = IdentityIndex(self.storage, "proj1")
        self.assertEqual(index.representatives("sample", "training"), ("doc-0", "doc-2"))
        self.assertEqual(IdentityIndex(self.storage, "other").representatives("sample", "training"), ())
        index.path.unlink()
        verify = index.rebuild(result.run_dir)
        self.assertEqual(verify, 3)
        self.assertEqual(index.rebuild(result.run_dir), 3)
        repeated, again = self.execute(files, INDEX, run="again")
        self.assertEqual(repeated.identity_hits, 3)
        self.assertEqual(again, rows)

    def test_unequal_text_with_simulated_collision_never_merges(self):
        with patch("mason.data.pipelines.txt.content_key", return_value="a"*64):
            with self.assertRaises(ContractError) as ctx:
                self.execute({"a.txt": b"Amount 100", "b.txt": b"Amount 101"}, INDEX)
        self.assertEqual(ctx.exception.code, "IDENTITY_COLLISION")
        self.assertFalse(list(self.storage.rglob("identities.sqlite3")))

    def test_pdf_txt_and_material_edit(self):
        from tests.data.test_pdf_structure import _ops, build_pdf, make_record, training_permission
        from tests.data.test_pipeline_txt import config_text
        pdf = build_pdf([{"content": _ops((20, 170, "Amount 100"))}])
        files = {"a.pdf": pdf, "b.txt": b"Amount 100", "c.txt": b"Amount 101"}
        sources = {"a.pdf": make_record(pdf, "pdf-doc", training_permission()),
                   "b.txt": make_source(files["b.txt"], document_id="txt-doc"),
                   "c.txt": make_source(files["c.txt"], document_id="edit")}
        yaml = config_text().replace('["*.txt"]', '["*.txt", "*.pdf"]').replace(
            "  extraction:", "  extraction:\n    formats: [txt, pdf]")
        result, rows = self.execute(files, INDEX, sources=sources, yaml=yaml)
        self.assertEqual(result.report.counts["accepted"], 2)
        self.assertEqual(rows[-1]["status"], "accepted")
        self.assertEqual(sum(r["reason_code"] == "DUPLICATE_CONTENT" for r in rows), 1)

    def test_transaction_rollback_concurrency_and_corrupt_receipt(self):
        from concurrent.futures import ThreadPoolExecutor
        from mason.data.identity_index import IdentityIndex, verify_occurrences
        files = {"a.txt": b"First", "b.txt": b"Second"}
        result, rows = self.execute(files, INDEX)
        index = IdentityIndex(self.storage, "proj1")
        with self.assertRaises(KeyboardInterrupt):
            with index._connection() as db:
                db.execute("DELETE FROM decisions")
                raise KeyboardInterrupt
        self.assertEqual(index.representatives("sample", "training"), ("doc-0", "doc-1"))
        index.path.unlink()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(index.rebuild, [result.run_dir]*2)), [2, 2])
        refs = {d.path: d.snapshot for d in result.document_ir_manifest.documents}
        rows[0]["diagnostics"][-1]["details"]["content_sha256"] = "b"*64
        with self.assertRaises(ContractError):
            verify_occurrences(rows, refs, index.store)

    def test_no_training_view_or_cross_run_suppression(self):
        from mason.data.identity_index import IdentityIndex
        from tests.data.test_pipeline_txt import config_text
        files = {"a.txt": b"First"}
        self.execute(files, INDEX, yaml=config_text(training_enabled=False))
        index = IdentityIndex(self.storage, "proj1")
        self.assertEqual(index.representatives("sample", "training"), ())
        _, rows = self.execute(files, INDEX, run="publish")
        self.assertEqual(rows[0]["status"], "accepted")

    def test_same_source_normalized_unicode_newlines_and_spaces(self):
        files = {"a.txt": "Café\r\n".encode(),
                 "b.txt": "Cafe\u0301\n".encode(),
                 "c.txt": "Ca fé".encode()}
        _, rows = self.execute(files, INDEX)
        self.assertEqual([row["status"] for row in rows], ["accepted", "not_assigned", "accepted"])

    def test_failure_after_verification_preserves_rebuild_input(self):
        from mason.data.identity_index import IdentityIndex
        files = {"a.txt": b"Recovery"}
        with patch.object(IdentityIndex, "_commit_verified", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.execute(files, INDEX)
        run = next(self.storage.rglob("sample"))
        self.assertEqual(IdentityIndex(self.storage, "proj1").rebuild(run), 1)

    def test_symlinked_index_is_rejected(self):
        from mason.data.identity_index import IdentityIndex
        index = IdentityIndex(self.storage, "proj1")
        index.path.parent.mkdir(parents=True)
        target = self.root / "outside"
        target.write_bytes(b"untouched")
        index.path.symlink_to(target)
        with self.assertRaises(ContractError):
            self.execute({"a.txt": b"data"}, INDEX)
        self.assertEqual(target.read_bytes(), b"untouched")
