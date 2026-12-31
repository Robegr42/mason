from dataclasses import replace
import json
from unittest.mock import patch

from mason.contracts import (ContractError, PermissionPurpose, PermissionStatus, SourcePermission,
                             SourceStatus, sha256_bytes)
from mason.data import (SplitAssignment, load_config_yaml, run_pipeline, verify_run,
                        load_report_entries, verify_training_corpus_manifest)
from mason.data.decontamination import register_catalog
from mason.data.reports.view_manifests import load_view_manifest
from mason.data.views import KnowledgeReader
from mason.constitution.sources.curated import ManifestReader, SourceError
from tests.data.curation_case import CurationCase
from tests.data.test_pipeline_txt import config_text, make_source


def permissions(*purposes):
    return tuple(SourcePermission(purpose=PermissionPurpose(p), status=PermissionStatus.ALLOWED)
                 for p in purposes)


class ViewTests(CurationCase):
    def setUp(self):
        super().setUp()
        self.registry = {}
        self.sources = {}

    def add(self, doc, text, *uses, source_id=None):
        data = text.encode()
        name = doc + ".txt"
        (self.docs / name).write_bytes(data)
        src = make_source(data, document_id=doc, source_id=source_id, permissions=permissions(*uses))
        self.registry[src.source_id] = src
        self.sources[name] = src

    def publish(self, *, train=False, options="", splits=None, run="views"):
        cfg = self.root / "config.yaml"
        yaml = config_text(training_enabled=train).replace(
            "  views:", options + "  views:\n    knowledge: {enabled: true}\n"
            "    constitutional_sources: {enabled: true}")
        cfg.write_text(yaml)
        config = load_config_yaml(cfg, authorized_root=self.root)
        result = run_pipeline(config, run_id=run, sources=self.sources, splits=splits)
        self.base = result.run_dir
        self.report = verify_run(self.base, self.storage)
        self.refs = {i.snapshot.document_id: i.snapshot for i in result.document_ir_manifest.documents}
        self.reader = KnowledgeReader(self.base, self.storage, self.report, "proj1", self.resolve)
        self.constitution = ManifestReader(self.base, self.storage, self.report, "proj1", self.resolve)
        return result

    def resolve(self, project, source_id, revision):
        return self.registry[source_id]

    def ids(self, purpose):
        value = load_view_manifest(self.base / f"artifacts/{purpose}/manifest.json",
                                   project_id="proj1", purpose=purpose)
        return [d["snapshot"]["document_id"] for d in value["documents"]]

    def context(self, doc):
        rev = self.refs[doc].revision_id
        block, size = self.reader.blocks(doc, rev)[0]
        return self.reader.read(doc, rev, block, 0, size)

    def test_opposite_binary_copies_and_typed_training_import(self):
        for name, use in (("a", "training"), ("b", "constitutional_sources"), ("c", "knowledge")):
            self.add(name, "Texto idéntico", use)
        self.add("d", "Solo evaluación", "evaluation")
        result = self.publish(train=True, options="  identity_index: true\n  execution: {}\n")
        self.assertEqual(self.report.schema_version, "1.3")
        self.assertEqual(self.ids("knowledge"), ["c"])
        self.assertEqual(self.ids("constitutional_sources"), ["b"])
        self.assertEqual(self.report.counts["accepted"], 1)
        self.assertEqual(len(self.refs), 4)
        self.assertEqual(self.context("c").text, "Texto idéntico")
        with self.assertRaises(ContractError):
            self.context("a")
        with self.assertRaises(SourceError):
            self.constitution.get_document("proj1", "c", self.refs["c"].revision_id)
        with self.assertRaises(ContractError):
            verify_training_corpus_manifest(self.base / "artifacts/knowledge/manifest.json", self.storage)
        training = self.base / "artifacts/training_corpus/manifest.json"
        self.assertEqual(verify_training_corpus_manifest(training, self.storage),
                         result.training_corpus_manifest)
        with self.assertRaises(ContractError):
            load_view_manifest(training, project_id="proj1", purpose="knowledge")

    def test_context_unicode_bounds_and_current_authorization(self):
        self.add("one", "Árbol 🌱 y paz", "knowledge", "constitutional_sources")
        self.add("two", "segundo", "constitutional_sources")
        self.publish(options="  execution: {}\n")
        self.assertEqual(len(self.ids("constitutional_sources")), 2)
        self.assertFalse((self.base / "artifacts/training_corpus").exists())
        rev = self.refs["one"].revision_id
        block, size = self.reader.blocks("one", rev)[0]
        ctx = self.reader.read("one", rev, block, 6, 7)
        self.assertEqual(ctx.text, "🌱")
        self.assertEqual(ctx.span.excerpt_sha256, sha256_bytes("🌱".encode()))
        self.assertIsNone(ctx.split)
        for start, end in [(-1, 2), (0, 4097), (0, size + 1), (2, 2), (True, 2)]:
            with self.assertRaises(ContractError):
                self.reader.read("one", rev, block, start, end)
        for doc in ("one", "two"):
            self.assertTrue(self.constitution.get_document("proj1", doc, self.refs[doc].revision_id))
        with self.assertRaises(ContractError):
            self.reader.blocks("one", self.refs["two"].revision_id)
        with self.assertRaises(ContractError):
            KnowledgeReader(self.base, self.storage, self.report, "other", self.resolve)
        with self.assertRaises(SourceError):
            self.constitution.get_document("other", "one", rev)
        source = self.registry["s-one"]
        for change in ({"permissions": ()}, {"status": SourceStatus.REJECTED},
                       {"source_revision": "v2"}, {"project_id": "other"}, {"license": "changed"}):
            self.registry["s-one"] = replace(source, **change)
            with patch("mason.data.sources.SnapshotStore.read", side_effect=AssertionError):
                with self.assertRaises(ContractError) as err:
                    self.reader.blocks("one", rev)
                self.assertNotIn("Árbol", str(err.exception))
                with self.assertRaises(SourceError):
                    self.constitution.get_document("proj1", "one", rev)

    def test_group_lineage_and_consumer_gate(self):
        for doc in ("train", "second", "test", "null"):
            self.add(doc, "Original " + doc, "knowledge", "training")
        self.add("only", "Knowledge only", "knowledge")
        self.publish(train=True, splits={name + ".txt": SplitAssignment(
            "test" if name == "test" else "train") for name in ("train", "second", "test", "only")})
        train, second, test, null, only = map(self.context, ("train", "second", "test", "null", "only"))
        self.assertEqual(len(self.reader.lineage([train, second], for_training=True).groups), 2)
        mixed = self.reader.lineage([test, train])
        self.assertEqual(mixed.splits, {"test", "train"})
        self.assertEqual(set(mixed.groups), {test.split_group_id, train.split_group_id})
        for parents in ([test], [test, train], [null], [only], [replace(test, split="train")], []):
            with self.assertRaises(ContractError):
                self.reader.lineage(parents, for_training=True)

    def test_privacy_catalog_and_ambiguous_bindings(self):
        digest = register_catalog(self.storage, "proj1", "v1", ["reservado"], authorized=True)
        self.add("a", "reservado", "knowledge")
        self.add("b", "persona@example.com", "knowledge", "constitutional_sources")
        self.add("c", "obra uno", "knowledge", source_id="ambiguous")
        self.add("d", "obra dos", "knowledge", source_id="ambiguous")
        self.publish(options=f"""  split_policy: {{catalog_sha256: {digest}}}
  privacy:
    actions: {{email: flag}}
    withhold_on_flag: [knowledge]
""")
        self.assertEqual(self.ids("knowledge"), [])
        self.assertEqual(self.ids("constitutional_sources"), ["b"])
        rows = load_report_entries(self.base / "reports/documents.jsonl")
        reasons = [d["details"]["reasons"]["knowledge"] for row in rows
                   for d in row["diagnostics"] if d["code"] == "VIEW_ELIGIBILITY"]
        self.assertEqual(reasons, ["PROTECTED_CONTENT", "VIEW_PRIVACY_WITHHELD",
                                   "VIEW_AMBIGUOUS_SOURCE", "VIEW_AMBIGUOUS_SOURCE"])

    def test_altered_view_rejected_even_with_rehashed_report(self):
        self.add("one", "contexto privado", "knowledge")
        self.publish()
        view = self.base / "artifacts/knowledge/manifest.json"
        value = json.loads(view.read_bytes())
        value["documents"][0]["split_group_id"] = "f" * 64
        view.write_text(json.dumps(value))
        report = self.base / "reports/run.json"
        raw = json.loads(report.read_bytes())
        raw["purpose_views"]["manifests"]["knowledge"]["file_sha256"] = sha256_bytes(view.read_bytes())
        report.write_text(json.dumps(raw))
        with self.assertRaises(ContractError):
            verify_run(self.base, self.storage)
        with self.assertRaises(ContractError):
            self.context("one")

    def test_historical_manifest_has_no_access(self):
        self.add("one", "histórico", "knowledge")
        result, _ = self.execute({}, sources=self.sources)
        self.assertIsNone(result.report.purpose_views)
        with self.assertRaises(ContractError):
            KnowledgeReader(result.run_dir, self.storage, result.report, "proj1", self.resolve)

    def test_partial_or_multiple_source_provenance_requires_review(self):
        from mason.data.reports.view_manifests import complete
        from tests.data.test_document_ir import fixture
        doc, _ = fixture()
        self.assertTrue(complete(doc))
        self.assertFalse(complete(fixture(partial=True)[0]))
        first = doc.blocks[0]
        extra = replace(first.provenance[0], source_id="another")
        block = replace(first, provenance=(*first.provenance, extra))
        self.assertFalse(complete(replace(doc, blocks=(block, *doc.blocks[1:]))))

    def test_training_requires_published_view_and_rechecks_parents(self):
        self.add("a", "contexto", "training", "knowledge")
        self.publish(splits={"a.txt": SplitAssignment("train")})
        ctx = self.context("a")
        with self.assertRaises(ContractError):
            self.reader.lineage([ctx], for_training=True)
        self.registry.clear()
        with self.assertRaises(ContractError):
            self.reader.lineage([ctx])

    def test_strict_config_and_resolver_errors_do_not_echo_private_data(self):
        self.add("a", "privado", "knowledge")
        cfg = self.root / "invalid.yaml"
        for value in ('{enabled: "yes"}', '{enabled: true, remote: true}'):
            cfg.write_text(config_text().replace("  views:", "  views:\n    knowledge: " + value))
            with self.assertRaises(ContractError):
                load_config_yaml(cfg, authorized_root=self.root)
        self.publish()

        def failed(*_):
            raise RuntimeError("privado")

        reader = KnowledgeReader(self.base, self.storage, self.report, "proj1", failed)
        with self.assertRaises(ContractError) as err:
            reader.blocks("a", self.refs["a"].revision_id)
        self.assertNotIn("privado", str(err.exception))
        self.assertIsNone(err.exception.__context__)
