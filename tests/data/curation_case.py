"""Local fixtures shared by selection and privacy tests."""
from pathlib import Path
import tempfile
import unittest

from mason.data import (load_config_yaml, load_report_entries, run_pipeline,
                        verify_run)
from tests.data.test_pipeline_txt import config_text, make_source


class CurationCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "docs"
        self.docs.mkdir()
        self.storage = self.root / "storage"

    def execute(self, files, options="", *, run="sample", sources=None, yaml=None):
        for path, data in files.items():
            (self.docs / path).write_bytes(data)
        if sources is None:
            sources = {k: make_source(data, document_id=f"doc-{i}")
                       for i, (k, data) in enumerate(files.items())}
        path = self.root / "config.yaml"
        path.write_text((yaml or config_text()).replace("  views:", options + "  views:"))
        config = load_config_yaml(path, authorized_root=self.root)
        result = run_pipeline(config, run_id=run, sources=sources)
        verify_run(result.run_dir, self.storage)
        return result, load_report_entries(result.run_dir / "reports/documents.jsonl")
