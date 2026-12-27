import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mason.contracts import (ContractError, PermissionPurpose, PermissionStatus,
                             SourcePermission, SourceRecord, SourceStatus,
                             sha256_bytes)
from mason.data import (DIAGNOSTICS_REPORT_REL, DOCUMENT_IR_MANIFEST_REL,
                        DOCUMENTS_REPORT_REL, RUN_REPORT_REL,
                        TRAINING_CORPUS_MANIFEST_REL, OutputConfig, SnapshotStore,
                        SplitAssignment, iter_jsonl_records, load_config_data,
                        load_config_yaml, load_document_ir_manifest,
                        load_report_entries, load_training_corpus_manifest,
                        run_pipeline, run_pipeline_yaml,
                        verify_document_ir_manifest, verify_run,
                        verify_training_corpus_manifest)


def config_text(*, training_enabled=True, compression="gzip",
                allow_partial=False, max_record_bytes=32 * 1024 * 1024):
    return f'''schema_version: "1.1"
project:
  id: "proj1"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: ["*.txt"]
data_curation:
  extraction:
    allow_partial_documents: {str(allow_partial).lower()}
  views:
    document_ir:
      enabled: true
    training_corpus:
      enabled: {str(training_enabled).lower()}
      output:
        format: "jsonl"
        text_format: "plain"
        compression: "{compression}"
        include_metadata: true
        max_record_bytes: {max_record_bytes}
'''


def make_source(raw, *, document_id, source_id=None, project_id="proj1",
                permissions=None, status=SourceStatus.ACCEPTED, language=None):
    if permissions is None:
        permissions = (SourcePermission(purpose=PermissionPurpose.TRAINING,
                                        status=PermissionStatus.ALLOWED),)
    return SourceRecord(
        project_id=project_id,
        source_id=source_id or f"s-{document_id}",
        source_revision="v1",
        source_type="text",
        source_sha256=sha256_bytes(raw),
        document_id=document_id,
        language=language,
        permissions=permissions,
        status=status,
    )


class PipelineTxtTests(unittest.TestCase):
    def assertCode(self, code, fn):
        with self.assertRaises(ContractError) as ctx:
            fn()
        self.assertEqual(ctx.exception.code, code)
        return ctx.exception

    def test_snapshot_store_isolates_projects_in_a_shared_root(self):
        from mason.data import PlaintextExtractor, Source
        raw = b"project private text"
        doc = PlaintextExtractor().extract(Source(make_source(raw, document_id="doc"), raw)).document
        with tempfile.TemporaryDirectory() as tmp:
            owner = SnapshotStore(tmp, project_id="proj1")
            other = SnapshotStore(tmp, project_id="proj2")
            ref = owner.write(doc)
            self.assertEqual(owner.load(ref.revision_id), doc)
            self.assertCode("SOURCE_ACCESS_DENIED", lambda: other.read(ref))
            self.assertCode("SOURCE_REVISION_UNAVAILABLE", lambda: other.load(ref.revision_id))
            self.assertCode("SOURCE_ACCESS_DENIED", lambda: other.write(doc))
            self.assertNotEqual(owner.path_for(ref.revision_id), other.path_for(ref.revision_id))

    def test_legacy_reference_requires_its_project_and_verifies_bytes(self):
        from dataclasses import replace
        from mason.data import PlaintextExtractor, Source
        raw = b"legacy snapshot"
        doc = PlaintextExtractor().extract(Source(make_source(raw, document_id="doc"), raw)).document
        with tempfile.TemporaryDirectory() as tmp:
            owner = SnapshotStore(tmp, project_id="proj1")
            ref = owner.write(doc)
            old_path = Path("sources/revisions") / (ref.revision_id + ".json")
            legacy = replace(ref, path=old_path.as_posix())
            (Path(tmp) / old_path).parent.mkdir(parents=True)
            (Path(tmp) / old_path).write_bytes((Path(tmp) / ref.path).read_bytes())
            self.assertEqual(owner.read(legacy), doc)
            self.assertCode("SOURCE_ACCESS_DENIED", lambda: SnapshotStore(tmp, project_id="proj2").read(legacy))
            (Path(tmp) / old_path).write_bytes(b"changed")
            self.assertCode("SNAPSHOT_HASH_MISMATCH", lambda: owner.read(legacy))

    def test_legacy_manifest_verifies_with_project_scoped_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            raw = b"legacy manifest"
            (root / "docs" / "one.txt").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            result = run_pipeline(config, run_id="legacy", sources={
                "one.txt": make_source(raw, document_id="doc")})
            manifest = result.document_ir_manifest.to_dict()
            ref = manifest["documents"][0]["snapshot"]
            old_path = Path("sources/revisions") / (ref["revision_id"] + ".json")
            (config.project.storage_root / old_path).parent.mkdir(parents=True)
            (config.project.storage_root / old_path).write_bytes(
                (config.project.storage_root / ref["path"]).read_bytes())
            ref["path"] = old_path.as_posix()
            manifest["snapshot_store"] = "sources/revisions"
            manifest_path = root / "legacy-manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            verified = verify_document_ir_manifest(manifest_path, config.project.storage_root)
            self.assertEqual(verified.project_id, "proj1")
            manifest["project_id"] = "proj2"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            self.assertCode("INVALID_MANIFEST", lambda: verify_document_ir_manifest(
                manifest_path, config.project.storage_root))

    def test_snapshot_directory_symlink_is_rejected(self):
        from mason.data import PlaintextExtractor, Source
        raw = b"private"
        doc = PlaintextExtractor().extract(Source(make_source(raw, document_id="doc"), raw)).document
        with tempfile.TemporaryDirectory() as tmp:
            owner = SnapshotStore(tmp, project_id="proj1")
            ref = owner.write(doc)
            other = SnapshotStore(tmp, project_id="proj2")
            other.revisions_dir.parent.mkdir(parents=True)
            other.revisions_dir.symlink_to(owner.revisions_dir, target_is_directory=True)
            self.assertCode("SOURCE_ACCESS_DENIED", lambda: other.load(ref.revision_id))

    def test_snapshot_concurrent_publication_does_not_replace_existing_bytes(self):
        from mason.data import PlaintextExtractor, Source
        raw = b"concurrent snapshot"
        document = PlaintextExtractor().extract(Source(make_source(raw, document_id="doc"), raw)).document
        with tempfile.TemporaryDirectory() as tmp:
            store = SnapshotStore(tmp, project_id="proj1")
            target = store.path_for(document.revision.revision_id)
            original_link = os.link
            original_replace = os.replace
            def competing_link(src, dst, *args, **kwargs):
                Path(dst).write_bytes(b"competing snapshot")
                return original_link(src, dst, *args, **kwargs)
            def competing_replace(src, dst, *args, **kwargs):
                Path(dst).write_bytes(b"competing snapshot")
                return original_replace(src, dst, *args, **kwargs)
            with patch("mason.data.sources.store.os.link", side_effect=competing_link), \
                 patch("mason.data.sources.store.os.replace", side_effect=competing_replace):
                self.assertCode("SNAPSHOT_CONFLICT", lambda: store.write(document))
            self.assertEqual(target.read_bytes(), b"competing snapshot")

    def test_end_to_end_with_external_states_and_explicit_null_split(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            a_raw = b"Alpha text\nsecond line\n"
            c_raw = "Caf\u00e9 \U0001f600\n".encode("utf-8")
            no_perm_raw = b"Private notes\n"
            denied_raw = b"Denied source\n"
            missing_raw = b"Sin registro\n"
            partial_raw = "Roto \ufffd texto\n".encode("utf-8")
            files = {
                "a.txt": a_raw,
                "bad.txt": b"\x00\x01\x02",
                "c.txt": c_raw,
                "denied.txt": denied_raw,
                "dup.txt": a_raw,
                "empty.txt": b"",
                "missing_source.txt": missing_raw,
                "no_perm.txt": no_perm_raw,
                "notes.md": b"Not included\n",
                "partial.txt": partial_raw,
            }
            for name, raw in files.items():
                (docs / name).write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            self.assertEqual(len(config.effective_sha256), 64)

            sources = {
                "a.txt": make_source(a_raw, document_id="doc-a", language="es"),
                "c.txt": make_source(c_raw, document_id="doc-c", language="en"),
                "denied.txt": make_source(
                    denied_raw, document_id="doc-denied",
                    permissions=(SourcePermission(purpose=PermissionPurpose.TRAINING,
                                                  status=PermissionStatus.DENIED),),
                ),
                "empty.txt": make_source(b"", document_id="doc-empty"),
                "no_perm.txt": make_source(
                    no_perm_raw, document_id="doc-no-perm",
                    permissions=(SourcePermission(purpose=PermissionPurpose.KNOWLEDGE,
                                                  status=PermissionStatus.ALLOWED),),
                ),
                "partial.txt": make_source(partial_raw, document_id="doc-partial"),
                "dup.txt": make_source(a_raw, document_id="doc-dup"),
            }
            splits = {
                "a.txt": SplitAssignment(split=None, split_group_id=None),
                "c.txt": SplitAssignment(split="train", split_group_id="group-1"),
                # Un split explícito no debe filtrarse si el documento no se acepta.
                "no_perm.txt": SplitAssignment(split="validation", split_group_id="group-2"),
            }
            result = run_pipeline(config, run_id="run-1", sources=sources, splits=splits)
            report = result.report
            self.assertTrue(report.complete)
            self.assertTrue(report.training_enabled)
            self.assertEqual(report.config_sha256, config.effective_sha256)
            self.assertEqual(report.counts, {
                "discovered": 10, "accepted": 2, "not_assigned": 2,
                "rejected": 4, "error": 0, "omitted": 1, "alias": 1,
            })
            self.assertEqual(report.splits, {
                "train": 1, "validation": 0, "test": 0, "unassigned": 1,
            })
            self.assertEqual(report.reasons, {
                "FORMAT_MISMATCH": 1,
                "EMPTY_TEXT": 1,
                "SOURCE_RECORD_MISSING": 1,
                "PARTIAL_DOCUMENT": 1,
                "TRAINING_NOT_AUTHORIZED": 2,
                "NOT_INCLUDED": 1,
                "SOURCE_ALIAS": 1,
            })
            self.assertEqual(
                report.artifacts["document_ir_manifest"]["path"],
                DOCUMENT_IR_MANIFEST_REL,
            )
            self.assertEqual(
                report.artifacts["training_corpus_manifest"]["path"],
                TRAINING_CORPUS_MANIFEST_REL,
            )

            # Informe por documento: todas las entradas, ordenadas y completas.
            documents_path = result.run_dir / DOCUMENTS_REPORT_REL
            entries = load_report_entries(documents_path)
            self.assertEqual([e["path"] for e in entries], sorted(files))
            by_path = {e["path"]: e for e in entries}
            self.assertEqual(by_path["a.txt"]["status"], "accepted")
            self.assertIsNone(by_path["a.txt"]["split"])
            self.assertIsNone(by_path["a.txt"]["split_group_id"])
            self.assertEqual(by_path["c.txt"]["status"], "accepted")
            self.assertEqual(by_path["c.txt"]["split"], "train")
            self.assertEqual(by_path["c.txt"]["split_group_id"], "group-1")
            self.assertEqual(by_path["bad.txt"]["status"], "rejected")
            self.assertEqual(by_path["bad.txt"]["reason_code"], "FORMAT_MISMATCH")
            self.assertEqual(by_path["dup.txt"]["status"], "alias")
            self.assertEqual(by_path["dup.txt"]["inventory_state"], "alias")
            self.assertEqual(by_path["empty.txt"]["reason_code"], "EMPTY_TEXT")
            self.assertEqual(by_path["missing_source.txt"]["reason_code"],
                             "SOURCE_RECORD_MISSING")
            self.assertEqual(by_path["partial.txt"]["reason_code"], "PARTIAL_DOCUMENT")
            self.assertEqual(by_path["no_perm.txt"]["status"], "not_assigned")
            self.assertEqual(by_path["no_perm.txt"]["reason_code"],
                             "TRAINING_NOT_AUTHORIZED")
            self.assertIsNone(by_path["no_perm.txt"]["split"])
            self.assertIsNotNone(by_path["no_perm.txt"]["revision_id"])
            self.assertEqual(by_path["denied.txt"]["status"], "not_assigned")
            self.assertEqual(by_path["denied.txt"]["reason_code"],
                             "TRAINING_NOT_AUTHORIZED")
            self.assertEqual(by_path["notes.md"]["status"], "omitted")
            self.assertEqual(by_path["notes.md"]["reason_code"], "NOT_INCLUDED")
            for entry in entries:
                if entry["status"] == "accepted":
                    self.assertIsNone(entry["reason_code"])
                else:
                    self.assertIsNotNone(entry["reason_code"])
                    self.assertIn(entry["reason_code"],
                                  [d["code"] for d in entry["diagnostics"]])

            diagnostics_raw = (result.run_dir / DIAGNOSTICS_REPORT_REL).read_text("utf-8")
            diagnostic_rows = [json.loads(line) for line in diagnostics_raw.splitlines()]
            self.assertEqual(len(diagnostic_rows), sum(len(e["diagnostics"]) for e in entries))
            self.assertTrue(all(set(row) == {"schema_version", "path", "diagnostic"}
                                for row in diagnostic_rows))

            # document_ir: snapshots inmutables para aceptados y no asignados.
            doc_manifest = load_document_ir_manifest(
                result.run_dir / DOCUMENT_IR_MANIFEST_REL
            )
            self.assertEqual(doc_manifest, result.document_ir_manifest)
            self.assertEqual([e.path for e in doc_manifest.documents],
                             ["a.txt", "c.txt", "denied.txt", "no_perm.txt"])
            self.assertEqual(doc_manifest.to_dict()["counts"], {
                "snapshots": 4, "complete": 4, "partial": 0,
            })
            store = SnapshotStore(config.project.storage_root, project_id=config.project.id)
            doc_by_path = {e.path: e.snapshot for e in doc_manifest.documents}
            self.assertEqual(
                store.read(doc_by_path["a.txt"]).leaves()[0].text,
                "Alpha text\nsecond line\n",
            )
            self.assertEqual(store.read(doc_by_path["c.txt"]).leaves()[0].text,
                             "Caf\u00e9 \U0001f600\n")
            self.assertEqual(store.read(doc_by_path["no_perm.txt"]).leaves()[0].text,
                             "Private notes\n")
            for snapshot in doc_by_path.values():
                stored = config.project.storage_root / snapshot.path
                self.assertTrue(stored.is_file())
                self.assertEqual(sha256_bytes(stored.read_bytes()), snapshot.file_sha256)
                self.assertEqual(store.read(snapshot).revision.revision_id,
                                 snapshot.revision_id)

            # training_corpus: manifiesto separado, shard y registros exactos.
            training_path = result.run_dir / TRAINING_CORPUS_MANIFEST_REL
            training = load_training_corpus_manifest(training_path)
            self.assertEqual(training, result.training_corpus_manifest)
            training_dict = training.to_dict()
            self.assertEqual(training_dict["purpose"], "training")
            self.assertEqual(training_dict["authorization"], {
                "required_permission": "training",
                "required_status": "allowed",
                "source_status": "accepted",
            })
            self.assertEqual(training_dict["split_policy"], {
                "assignment": "explicit", "unassigned": "null",
                "null_is_train": False, "automatic_splitting": False,
            })
            self.assertEqual(training_dict["counts"]["records"], 2)
            self.assertEqual(training_dict["counts"]["shards"], 1)
            self.assertEqual(training_dict["counts"]["text_bytes"],
                             len(a_raw) + len(c_raw))
            self.assertEqual(training_dict["splits"], report.splits)
            self.assertEqual(len(training.shards), 1)
            shard = training.shards[0]
            shard_path = training_path.parent / shard.path
            shard_bytes = shard_path.read_bytes()
            self.assertEqual(sha256_bytes(shard_bytes), shard.file_sha256)
            self.assertEqual(len(shard_bytes), shard.size_bytes)
            self.assertEqual(training_dict["counts"]["size_bytes"], shard.size_bytes)

            # Cada línea es JSON completo; gzip descomprimido es UTF-8 estricto.
            decompressed = gzip.decompress(shard_bytes)
            self.assertTrue(decompressed.endswith(b"\n"))
            raw_lines = decompressed.splitlines(keepends=True)
            self.assertEqual(len(raw_lines), 2)
            parsed_records = []
            for raw_line in raw_lines:
                self.assertTrue(raw_line.endswith(b"\n"))
                self.assertNotIn(b"\r", raw_line)
                record = json.loads(raw_line[:-1].decode("utf-8"))
                parsed_records.append(record)
                self.assertEqual(set(record), {
                    "schema_version", "id", "text", "text_format",
                    "source_refs", "split_group_id", "split", "metadata",
                })
            self.assertEqual(parsed_records,
                             list(iter_jsonl_records(shard_path)))
            self.assertEqual([r["id"] for r in parsed_records], ["doc-a", "doc-c"])
            rec_a = next(r for r in parsed_records if r["id"] == "doc-a")
            rec_c = next(r for r in parsed_records if r["id"] == "doc-c")
            self.assertEqual(rec_a["text"], "Alpha text\nsecond line\n")
            self.assertEqual(rec_a["text_format"], "plain")
            self.assertIsNone(rec_a["split"])
            self.assertIsNone(rec_a["split_group_id"])
            self.assertEqual(rec_a["metadata"], {
                "source_format": "txt", "status": "accepted", "language": "es",
            })
            self.assertEqual(rec_c["text"], "Caf\u00e9 \U0001f600\n")
            self.assertEqual(rec_c["split"], "train")
            self.assertEqual(rec_c["split_group_id"], "group-1")
            for record, snap in ((rec_a, doc_by_path["a.txt"]),
                                 (rec_c, doc_by_path["c.txt"])):
                ref = record["source_refs"][0]
                self.assertEqual(ref, {
                    "source_id": snap.source_id,
                    "source_revision": snap.source_revision,
                    "document_id": snap.document_id,
                    "revision_id": snap.revision_id,
                    "source_sha256": snap.source_sha256,
                    "derived_sha256": snap.derived_sha256,
                    "snapshot_sha256": snap.snapshot_sha256,
                })
            self.assertNotIn(b"Private notes", decompressed)
            self.assertNotIn(b"Denied source", decompressed)
            self.assertNotIn(b"Roto", decompressed)

            # Verificación de lectura completa y hashes de artefactos.
            self.assertEqual(verify_document_ir_manifest(
                result.run_dir / DOCUMENT_IR_MANIFEST_REL,
                config.project.storage_root,
            ), doc_manifest)
            self.assertEqual(verify_training_corpus_manifest(
                training_path, config.project.storage_root), training)
            verified = verify_run(result.run_dir, config.project.storage_root)
            self.assertEqual(verified, report)
            run_json = json.loads((result.run_dir / RUN_REPORT_REL).read_text("utf-8"))
            for key, ref in report.artifacts.items():
                if ref is None:
                    continue
                raw = (result.run_dir / ref["path"]).read_bytes()
                self.assertEqual(sha256_bytes(raw), ref["file_sha256"], key)

    def test_training_disabled_and_empty_corpus_are_separate_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = b"Solo document_ir\n"
            (docs / "doc.txt").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(training_enabled=False), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            sources = {"doc.txt": make_source(raw, document_id="doc-only")}
            result = run_pipeline_yaml(cfg, run_id="run-disabled",
                                      sources=sources, authorized_root=root)
            self.assertFalse(result.report.training_enabled)
            self.assertTrue(result.report.complete)
            self.assertEqual(result.report.counts["accepted"], 0)
            self.assertEqual(result.report.counts["not_assigned"], 1)
            self.assertEqual(result.report.reasons, {"TRAINING_VIEW_DISABLED": 1})
            self.assertIsNone(result.training_corpus_manifest)
            self.assertIsNone(result.report.artifacts["training_corpus_manifest"])
            self.assertFalse((result.run_dir / TRAINING_CORPUS_MANIFEST_REL).exists())
            self.assertFalse((result.run_dir / "artifacts" / "training_corpus").exists())
            entry = load_report_entries(result.run_dir / DOCUMENTS_REPORT_REL)[0]
            self.assertEqual(entry["status"], "not_assigned")
            self.assertIsNotNone(entry["revision_id"])
            verify_run(result.run_dir, config.project.storage_root)

    def test_training_enabled_without_authorized_documents_has_empty_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = b"Sin permiso de entrenamiento\n"
            (docs / "doc.txt").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(training_enabled=True), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            sources = {"doc.txt": make_source(
                raw, document_id="doc-x",
                permissions=(SourcePermission(purpose=PermissionPurpose.TRAINING,
                                              status=PermissionStatus.REVIEW_REQUIRED),),
            )}
            result = run_pipeline(config, run_id="run-empty", sources=sources)
            self.assertEqual(result.report.counts["accepted"], 0)
            self.assertEqual(result.report.counts["not_assigned"], 1)
            self.assertEqual(result.report.splits, {
                "train": 0, "validation": 0, "test": 0, "unassigned": 0,
            })
            training = load_training_corpus_manifest(
                result.run_dir / TRAINING_CORPUS_MANIFEST_REL
            )
            self.assertEqual(training.shards, ())
            self.assertEqual(training.to_dict()["counts"], {
                "records": 0, "text_bytes": 0, "shards": 0, "size_bytes": 0,
            })
            self.assertFalse((result.run_dir / "artifacts" / "training_corpus"
                              / "corpus-00000.jsonl.gz").exists())
            verify_run(result.run_dir, config.project.storage_root)

    def test_partial_snapshot_is_preserved_but_not_complete_or_exported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = "Texto con reemplazo \ufffd pendiente\n".encode("utf-8")
            (docs / "partial.txt").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(training_enabled=True, allow_partial=True),
                           encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            sources = {"partial.txt": make_source(raw, document_id="doc-partial")}
            result = run_pipeline(config, run_id="run-partial", sources=sources)
            self.assertFalse(result.report.complete)
            self.assertEqual(result.report.counts["accepted"], 0)
            self.assertEqual(result.report.counts["not_assigned"], 1)
            self.assertEqual(result.report.reasons, {"PARTIAL_DOCUMENT": 1})
            entry = load_report_entries(result.run_dir / DOCUMENTS_REPORT_REL)[0]
            self.assertEqual(entry["status"], "not_assigned")
            self.assertEqual(entry["reason_code"], "PARTIAL_DOCUMENT")
            self.assertIsNotNone(entry["snapshot_sha256"])
            doc_manifest = result.document_ir_manifest
            self.assertFalse(doc_manifest.complete)
            self.assertEqual(doc_manifest.to_dict()["counts"], {
                "snapshots": 1, "complete": 0, "partial": 1,
            })
            snapshot = doc_manifest.documents[0].snapshot
            self.assertTrue(snapshot.partial)
            stored = SnapshotStore(config.project.storage_root, project_id=config.project.id).read(snapshot)
            self.assertTrue(stored.partial)
            self.assertIn("REPLACEMENT_CHARACTER", [d.code for d in stored.diagnostics])
            training = load_training_corpus_manifest(
                result.run_dir / TRAINING_CORPUS_MANIFEST_REL
            )
            self.assertFalse(training.complete)
            self.assertEqual(training.shards, ())
            self.assertEqual(training.to_dict()["counts"]["records"], 0)
            verify_run(result.run_dir, config.project.storage_root)

    def test_duplicate_document_id_isolated_and_record_size_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw1 = b"Primero\n"
            raw2 = b"Segundo\n"
            (docs / "a.txt").write_bytes(raw1)
            (docs / "b.txt").write_bytes(raw2)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            sources = {
                "a.txt": make_source(raw1, document_id="doc-dup", source_id="s-a"),
                "b.txt": make_source(raw2, document_id="doc-dup", source_id="s-b"),
            }
            result = run_pipeline(config, run_id="run-dup", sources=sources)
            self.assertEqual(result.report.counts["accepted"], 1)
            self.assertEqual(result.report.counts["rejected"], 1)
            self.assertEqual(result.report.reasons, {"DUPLICATE_DOCUMENT_ID": 1})
            entries = {e["path"]: e for e in load_report_entries(
                result.run_dir / DOCUMENTS_REPORT_REL)}
            self.assertEqual(entries["a.txt"]["status"], "accepted")
            self.assertEqual(entries["b.txt"]["status"], "rejected")
            self.assertEqual(entries["b.txt"]["reason_code"], "DUPLICATE_DOCUMENT_ID")
            self.assertEqual(len(result.document_ir_manifest.documents), 1)
            records = list(iter_jsonl_records(
                result.run_dir / "artifacts" / "training_corpus"
                / "corpus-00000.jsonl.gz"))
            self.assertEqual([(r["id"], r["text"]) for r in records],
                             [("doc-dup", "Primero\n")])
            verify_run(result.run_dir, config.project.storage_root)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = (b"A" * 1000) + b"\n"
            (docs / "large.txt").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(max_record_bytes=120), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            result = run_pipeline(
                config, run_id="run-large",
                sources={"large.txt": make_source(raw, document_id="doc-large")},
            )
            self.assertEqual(result.report.counts["accepted"], 0)
            self.assertEqual(result.report.counts["not_assigned"], 1)
            self.assertEqual(result.report.reasons, {"RECORD_TOO_LARGE": 1})
            entry = load_report_entries(result.run_dir / DOCUMENTS_REPORT_REL)[0]
            self.assertIsNotNone(entry["revision_id"])
            # El snapshot se conserva aunque la vista de entrenamiento lo excluya.
            self.assertEqual(len(result.document_ir_manifest.documents), 1)
            self.assertEqual(result.training_corpus_manifest.shards, ())
            verify_run(result.run_dir, config.project.storage_root)

    def test_gzip_reproducible_and_plain_jsonl_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = "Contenido estable \U0001f600\n".encode("utf-8")
            (docs / "doc.txt").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(compression="gzip"), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            sources = {"doc.txt": make_source(raw, document_id="doc-gzip")}
            first = run_pipeline(config, run_id="run-g1", sources=sources)
            second = run_pipeline(config, run_id="run-g2", sources=sources)
            first_path = (first.run_dir / "artifacts" / "training_corpus"
                          / first.training_corpus_manifest.shards[0].path)
            second_path = (second.run_dir / "artifacts" / "training_corpus"
                           / second.training_corpus_manifest.shards[0].path)
            self.assertEqual(first_path.read_bytes(), second_path.read_bytes())
            self.assertEqual(first.training_corpus_manifest.shards[0].file_sha256,
                             second.training_corpus_manifest.shards[0].file_sha256)
            verify_run(first.run_dir, config.project.storage_root)
            verify_run(second.run_dir, config.project.storage_root)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = b"JSONL sin comprimir\n"
            (docs / "doc.txt").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(compression="none"), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            result = run_pipeline(
                config, run_id="run-plain",
                sources={"doc.txt": make_source(raw, document_id="doc-plain")},
            )
            shard = result.training_corpus_manifest.shards[0]
            self.assertEqual(shard.path, "corpus-00000.jsonl")
            self.assertEqual(shard.compression, "none")
            path = result.run_dir / "artifacts" / "training_corpus" / shard.path
            raw_shard = path.read_bytes()
            self.assertTrue(raw_shard.endswith(b"\n"))
            lines = raw_shard.splitlines(keepends=True)
            self.assertEqual(len(lines), 1)
            record = json.loads(lines[0].decode("utf-8"))
            self.assertEqual(record["text"], "JSONL sin comprimir\n")
            verify_run(result.run_dir, config.project.storage_root)

    def test_exporter_atomicity_and_record_limit(self):
        from mason.data.exporters import JsonlExporter, build_text_record
        from mason.data import SnapshotRef

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            record = build_text_record(
                document_id="doc-x",
                text="Texto\n",
                source_refs=[{
                    "source_id": "s1", "source_revision": "v1",
                    "document_id": "doc-x", "revision_id": "r-" + "a" * 64,
                    "source_sha256": "b" * 64, "derived_sha256": "c" * 64,
                    "snapshot_sha256": "d" * 64,
                }],
                split=None,
            )
            with self.assertRaises(ContractError) as ctx:
                with JsonlExporter(out, compression="gzip",
                                   max_record_bytes=20) as exporter:
                    exporter.write_record(record)
            self.assertEqual(ctx.exception.code, "RECORD_TOO_LARGE")
            self.assertEqual(list(out.iterdir()), [])

            with self.assertRaises(RuntimeError):
                with JsonlExporter(out, compression="gzip") as exporter:
                    exporter.write_record(record)
                    raise RuntimeError("fallo simulado antes de publicar")
            self.assertEqual(list(out.iterdir()), [])

            with JsonlExporter(out, compression="gzip") as exporter:
                exporter.write_record(record)
                artifact = exporter.finalize(publish_empty=False)
            self.assertIsNotNone(artifact)
            self.assertEqual([p.name for p in out.iterdir()], ["corpus-00000.jsonl.gz"])

            empty_out = Path(tmp) / "empty"
            with JsonlExporter(empty_out, compression="gzip") as exporter:
                artifact = exporter.finalize(publish_empty=False)
            self.assertIsNone(artifact)
            self.assertEqual(list(empty_out.iterdir()), [])

    def test_verification_detects_altered_snapshots_shards_and_revisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            raw = b"Alpha text\nsecond line\n"
            (docs / "doc.txt").write_bytes(raw)
            cfg = root / "config.yaml"
            cfg.write_text(config_text(), encoding="utf-8")
            config = load_config_yaml(cfg, authorized_root=root)
            result = run_pipeline(
                config, run_id="run-tamper",
                sources={"doc.txt": make_source(raw, document_id="doc-tamper")},
            )
            verify_run(result.run_dir, config.project.storage_root)

            training_path = result.run_dir / TRAINING_CORPUS_MANIFEST_REL
            shard_artifact = result.training_corpus_manifest.shards[0]
            shard_path = training_path.parent / shard_artifact.path
            original_shard = shard_path.read_bytes()
            shard_path.write_bytes(original_shard + b"tampered")
            err = self.assertCode(
                "SHARD_HASH_MISMATCH",
                lambda: verify_run(result.run_dir, config.project.storage_root),
            )
            self.assertEqual(err.code, "SHARD_HASH_MISMATCH")
            shard_path.write_bytes(original_shard)
            verify_run(result.run_dir, config.project.storage_root)

            snapshot = result.document_ir_manifest.documents[0].snapshot
            snapshot_path = config.project.storage_root / snapshot.path
            original_snapshot = snapshot_path.read_bytes()
            snapshot_path.write_bytes(original_snapshot + b" ")
            self.assertCode(
                "SNAPSHOT_HASH_MISMATCH",
                lambda: verify_run(result.run_dir, config.project.storage_root),
            )
            snapshot_path.write_bytes(original_snapshot)
            verify_run(result.run_dir, config.project.storage_root)

            # Un cambio de texto en el shard con hashes de manifiesto recalculados
            # sigue fallando porque no coincide con el snapshot DocumentIR.
            record = list(iter_jsonl_records(shard_path))[0]
            record["text"] = "Xlpha text\nsecond line\n"
            line = (json.dumps(record, ensure_ascii=False, allow_nan=False,
                               separators=(",", ":")) + "\n").encode("utf-8")
            forged = gzip.compress(line, compresslevel=9, mtime=0)
            shard_path.write_bytes(forged)
            manifest_data = json.loads(training_path.read_text("utf-8"))
            manifest_data["shards"][0]["size_bytes"] = len(forged)
            manifest_data["shards"][0]["file_sha256"] = hashlib.sha256(forged).hexdigest()
            manifest_data["counts"]["size_bytes"] = len(forged)
            training_path.write_text(json.dumps(manifest_data), encoding="utf-8")
            err = self.assertCode(
                "SOURCE_SPAN_MISMATCH",
                lambda: verify_training_corpus_manifest(
                    training_path, config.project.storage_root),
            )
            self.assertEqual(err.code, "SOURCE_SPAN_MISMATCH")

            # El nombre de revisión alterado en el snapshot también falla.
            snapshot_path.write_bytes(original_snapshot)
            snapshot_data = json.loads(original_snapshot)
            snapshot_data["document"]["revision"]["revision_id"] = "r-altered"
            snapshot_path.write_bytes(
                json.dumps(snapshot_data, separators=(",", ":")).encode("utf-8"))
            self.assertCode(
                "SNAPSHOT_HASH_MISMATCH",
                lambda: verify_document_ir_manifest(
                    result.run_dir / DOCUMENT_IR_MANIFEST_REL,
                    config.project.storage_root),
            )

    def test_config_yaml_is_safe_and_strict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            valid = config_text()

            def load(text, *, root=root):
                path = root / "config.yaml"
                path.write_text(text, encoding="utf-8")
                return load_config_yaml(path, authorized_root=root)

            self.assertTrue(load(valid).views.training_corpus_enabled)
            # Claves duplicadas.
            self.assertCode("CONFIG_INVALID", lambda: load(
                valid.replace('  id: "proj1"', '  id: "proj1"\n  id: "proj2"')))
            # Ancla/alias YAML y tags arbitrarios.
            self.assertCode("CONFIG_INVALID", lambda: load(
                valid.replace('  id: "proj1"', '  id: &pid "proj1"')))
            self.assertCode("CONFIG_INVALID", lambda: load(
                valid.replace('  id: "proj1"', '  id: !custom "proj1"')))
            # Campos desconocidos.
            self.assertCode("CONFIG_INVALID", lambda: load(
                valid.replace('  id: "proj1"', '  id: "proj1"\n  extra: true')))
            # OCR/visión prohibidos por clave o valor.
            self.assertCode("OCR_FORBIDDEN", lambda: load(
                valid.replace('data_curation:\n', 'data_curation:\n  ocr: true\n')))
            self.assertCode("OCR_FORBIDDEN", lambda: load(
                valid.replace('  type: "local"', '  type: "ocr"')))
            # Red, permisos automáticos y procesamiento remoto.
            self.assertCode("CONFIG_INVALID", lambda: load(
                valid.replace('data_curation:\n',
                              'data_curation:\n  ingestion:\n    network_access: true\n')))
            self.assertCode("CONFIG_INVALID", lambda: load(
                valid.replace('  views:\n',
                              '  permissions:\n    default: "allowed"\n  views:\n')))
            self.assertCode("CONFIG_INVALID", lambda: load(
                valid.replace('data_curation:\n',
                              'data_curation:\n  permissions:\n    allow_remote_processing: true\n')))
            # Rutas fuera de la raíz autorizada, incluidas absolutas y enlaces.
            self.assertCode("CONFIG_INVALID", lambda: load(
                valid.replace('  path: "docs"', '  path: "../outside"')))
            self.assertCode("CONFIG_INVALID", lambda: load(
                valid.replace('  path: "docs"', '  path: "/etc"')))
            with tempfile.TemporaryDirectory() as outside_tmp:
                outside = Path(outside_tmp)
                link_root = root / "linkroot"
                link_root.mkdir()
                (link_root / "docs").symlink_to(outside, target_is_directory=True)
                def load_link():
                    cfg = link_root / "config.yaml"
                    cfg.write_text(valid, encoding="utf-8")
                    return load_config_yaml(cfg, authorized_root=link_root)
                self.assertCode("CONFIG_INVALID", load_link)
            # API Python equivalente: no concede permisos ni acepta campos extra.
            data = {
                "schema_version": "1.1",
                "project": {"id": "proj1", "storage_root": "storage"},
                "knowledge_source": {"type": "local", "path": "docs"},
                "data_curation": {
                    "views": {
                        "document_ir": {"enabled": True},
                        "training_corpus": {"enabled": False},
                    }
                },
            }
            config = load_config_data(data, base_dir=root, authorized_root=root)
            self.assertFalse(config.views.training_corpus_enabled)
            self.assertFalse(config.permissions.allow_remote_processing)
            self.assertEqual(config.permissions.default, "review_required")
            data_bad = json.loads(json.dumps(data))
            data_bad["data_curation"]["views"]["ocr"] = True
            self.assertCode("OCR_FORBIDDEN", lambda: load_config_data(
                data_bad, base_dir=root, authorized_root=root))
            self.assertCode("INVALID_SPLIT",
                            lambda: SplitAssignment(split="dev"))

    def test_lightweight_import_does_not_load_models_or_cli(self):
        code = (
            "import sys\n"
            "import mason.data as data\n"
            "forbidden = {'torch', 'transformers', 'peft', 'mason.cli', 'mason.constitution'}\n"
            "loaded = forbidden & set(sys.modules)\n"
            "assert not loaded, loaded\n"
            "assert data.run_pipeline and data.load_config_yaml and data.verify_run\n"
            "assert data.JsonlExporter and data.SnapshotStore\n"
            "print('lightweight-ok')\n"
        )
        env = os.environ.copy()
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(Path(__file__).resolve().parents[2]),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("lightweight-ok", completed.stdout)


if __name__ == "__main__":
    unittest.main()
