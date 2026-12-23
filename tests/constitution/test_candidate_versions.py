from dataclasses import replace
import unittest

from mason.constitution.core.models import Candidate
from mason.contracts.canonical import canonical_sha256
from tests.constitution.fixtures import make_candidate


class CandidateVersionTests(unittest.TestCase):
    def test_legacy_round_trip_preserves_canonical_digest(self):
        candidate = make_candidate()
        original = candidate.to_dict()
        self.assertNotIn("conditions", original)
        restored = Candidate.from_dict(original)
        self.assertEqual(canonical_sha256(original), canonical_sha256(restored.to_dict()))

    def test_new_fields_round_trip(self):
        candidate = replace(make_candidate(), schema_version="1.1", suggested_scope="servicio", conditions=("si corresponde",), exceptions=("salvo emergencia",), doubts=("revisar alcance",))
        self.assertEqual(Candidate.from_dict(candidate.to_dict()), candidate)

    def test_unknown_version_and_legacy_extra_fields_rejected(self):
        data = make_candidate().to_dict()
        for changed in ({**data, "schema_version": "9.0"}, {**data, "conditions": []}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                Candidate.from_dict(changed)

    def test_sqlite_round_trip_and_snapshot(self):
        import tempfile
        from pathlib import Path
        from mason.constitution.persistence import EntityBatch, SQLiteStore
        from tests.constitution.fixtures import PROJECT_ID, make_project
        candidate = replace(make_candidate(), schema_version="1.1", exceptions=("salvo emergencia",))
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "test.sqlite3")
            self.addCleanup(store.close)
            state = store.create_project(make_project())
            store.commit(PROJECT_ID, EntityBatch(candidates=(candidate,)), expected_revision=state.revision)
            self.assertEqual(store.get_candidate(PROJECT_ID, candidate.candidate_id), candidate)
            self.assertEqual(store.load_snapshot(PROJECT_ID).candidates, (candidate,))
            store.close()
            reopened = SQLiteStore(Path(directory) / "test.sqlite3")
            self.assertEqual(reopened.load_snapshot(PROJECT_ID).candidates, (candidate,))
            reopened.close()
