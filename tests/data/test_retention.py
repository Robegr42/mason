from datetime import date

from mason.data.retention import simulate_retention
from tests.data.curation_case import CurationCase


class RetentionTests(CurationCase):
    def test_review_only_shared_and_held(self):
        files = {"a.txt": b"Stable"}
        first, _ = self.execute(files)
        second, _ = self.execute(files, run="second")
        rid = first.document_ir_manifest.documents[0].snapshot.revision_id
        now = date(2026, 12, 31)
        runs = {first.run_dir: now, second.run_dir: None}
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        report = simulate_retention(self.storage, "proj1", runs, as_of=now)
        self.assertEqual(report.protected, (rid,))
        self.assertFalse(report.review_candidates)
        runs[second.run_dir] = now
        self.assertEqual(simulate_retention(self.storage, "proj1", runs, as_of=now)
                         .review_candidates, (rid,))
        self.assertEqual(simulate_retention(self.storage, "proj1", runs, as_of=now,
                                            held_revisions=[rid]).protected, (rid,))
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
