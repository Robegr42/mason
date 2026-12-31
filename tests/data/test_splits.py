from dataclasses import replace

from mason.contracts import ContractError
from mason.data import SplitAssignment, load_config_yaml, run_pipeline, verify_run
from mason.data.splits import SplitPolicy, training_groups
from tests.data.curation_case import CurationCase
from tests.data.test_pipeline_txt import config_text, make_source


class GroupTests(CurationCase):
    def setUp(self):
        super().setUp()
        cfg = self.root / "config.yaml"
        cfg.write_text(config_text())
        self.config = replace(load_config_yaml(cfg, authorized_root=self.root),
                              split_policy=SplitPolicy(seed="fixed", percentages=(75, 5, 20)))
        self.sources = {}
        for name in ("book", "fragment", "test", "reserved", "free"):
            path = name + ".txt"
            raw = name.encode()
            (self.docs / path).write_bytes(raw)
            self.sources[path] = make_source(raw, document_id=name)
        self.assignments = {"book.txt": SplitAssignment("train"),
                            "fragment.txt": SplitAssignment(parents=("book",)),
                            "test.txt": SplitAssignment("test"),
                            "reserved.txt": SplitAssignment(reserved=True)}

    def test_replay_and_consumer(self):
        result = run_pipeline(self.config, run_id="r", sources=self.sources, splits=self.assignments)
        verify_run(result.run_dir, self.storage)
        ids = {i.snapshot.document_id: i.snapshot.revision_id for i in result.document_ir_manifest.documents}
        groups = training_groups(result.run_dir, self.storage, [ids["book"], ids["fragment"]])
        self.assertEqual(len(groups), 1)
        for parents in (["test"], ["book", "test"], ["reserved"]):
            with self.assertRaises(ContractError):
                training_groups(result.run_dir, self.storage, [ids[k] for k in parents])
        again = run_pipeline(self.config, run_id="again", sources=dict(reversed(self.sources.items())),
                             splits=self.assignments)
        self.assertEqual(again.training_corpus_manifest.partition,
                         result.training_corpus_manifest.partition)
        from mason.data import TrainingCorpusManifest
        for key in ("seed", "group", "parents"):
            data = result.training_corpus_manifest.to_dict()
            from copy import deepcopy
            value = deepcopy(data)
            evidence = value["split_policy"]["evidence"]
            if key == "seed":
                evidence["policy"][key] = "other"
            else:
                evidence["inputs"][0][key] = "changed"
            with self.assertRaises(ContractError):
                TrainingCorpusManifest.from_dict(value)

    def test_conflicting_parent_and_invalid_weights(self):
        self.assignments["fragment.txt"] = SplitAssignment("test", parents=("book",))
        with self.assertRaisesRegex(ContractError, "conflicting"):
            run_pipeline(self.config, run_id="r", sources=self.sources, splits=self.assignments)
        for weights in [(1, 2, 3), (True, 0, 99), (-1, 0, 101)]:
            with self.assertRaises(ContractError):
                SplitPolicy(seed="x", percentages=weights)
