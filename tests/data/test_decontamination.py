from mason.contracts import ContractError
from mason.data.decontamination import register_catalog
from tests.data.curation_case import CurationCase


class CatalogTests(CurationCase):
    def test_exact_document_line_and_window_and_control(self):
        text = "uno dos tres cuatro cinco seis siete ocho nueve diez once doce"
        digest = register_catalog(self.storage, "proj1", "v1", [text], authorized=True)
        options = f"  split_policy:\n    catalog_sha256: {digest}\n  identity_index: true\n"
        files = {"a.txt": text.encode(), "b.txt": text.encode("utf-8-sig"),
                 "c.txt": f"inicio\n\n{text}\n\nfin".encode(),
                 "d.txt": f"prefijo {text} final".encode(), "e.txt": b"texto diferente"}
        result, rows = self.execute(files, options)
        self.assertEqual(result.report.reasons["PROTECTED_CONTENT"], 4)
        self.assertEqual(rows[-1]["status"], "accepted")
        self.assertIsNone(rows[-1]["split"])
        self.assertNotIn(text, str(rows))
        self.assertNotIn(text, str(result.training_corpus_manifest.to_dict()))
        path = next(self.storage.rglob(digest + ".json"))
        self.assertNotIn(text, path.read_text())
        path.write_text("{}")
        from mason.data import verify_run
        with self.assertRaises(ContractError):
            verify_run(result.run_dir, self.storage)

    def test_no_permission_or_missing_catalog(self):
        with self.assertRaises(ContractError):
            register_catalog(self.storage, "proj1", "v1", ["reserved"], authorized=False)
        with self.assertRaises(ContractError):
            self.execute({"a.txt": b"test"}, '  split_policy: {catalog_sha256: "' + "f"*64 + '"}\n')
        self.assertFalse((self.storage / "runs/sample").exists())

    def test_protected_parent_excludes_group_and_preserves_other_views(self):
        from mason.data import SplitAssignment, load_config_yaml, run_pipeline
        from tests.data.test_pipeline_txt import config_text, make_source

        digest = register_catalog(self.storage, "proj1", "v2", ["protected"], authorized=True)
        cfg = self.root / "config.yaml"
        cfg.write_text(config_text().replace(
            "  views:", f"  split_policy: {{catalog_sha256: {digest}}}\n  views:"))
        sources = {}
        for name, text in (("book", b"protected"), ("child", b"related"),
                           ("copy", b"related\n"), ("other", b"independent")):
            path = name + ".txt"
            (self.docs / path).write_bytes(text)
            sources[path] = make_source(text, document_id=name)
        config = load_config_yaml(cfg, authorized_root=self.root)
        result = run_pipeline(config, run_id="linked", sources=sources, splits={
            "child.txt": SplitAssignment(parents=("book",)), "copy.txt": SplitAssignment("train")})
        self.assertEqual(result.report.reasons["PROTECTED_CONTENT"], 3)
        self.assertEqual(len(result.document_ir_manifest.documents), 4)
        self.assertEqual(result.report.splits["unassigned"], 1)
