from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError, replace
from mason.contracts.canonical import canonical_json_bytes
from mason.constitution.releases.models import ConstitutionRelease, RatificationRecord


class ReleaseModelsTests(unittest.TestCase):
    def release(self):
        return ConstitutionRelease(release_id='r1', project_id='p', version='1.0.0', parent_release_id=None,
            draft_id='d', content_sha256='0'*64, report_sha256='1'*64, ratification_id='rat1',
            snapshot_json=canonical_json_bytes({'project_id':'p', 'revisions':[]}), changelog='Primera versión',
            change_classification='major')

    def test_release_roundtrip_snapshot_is_detached_and_version_is_human_declared(self):
        release = self.release()
        snapshot = release.snapshot
        snapshot['revisions'].append({'principle_id':'unexpected'})
        self.assertEqual(release.snapshot['revisions'], [])
        self.assertEqual(release.digest_sha256, self.release().digest_sha256)
        with self.assertRaises(FrozenInstanceError):
            release.version = '2.0.0'
        for version in ('01.0.0', '1.0', '1.0.0-01'):
            with self.assertRaises(ValueError): replace(release, version=version)

    def test_invalid_snapshots_and_ratification_metadata_fail(self):
        with self.assertRaises(ValueError): replace(self.release(), snapshot_json=b'{ "project_id": "p" }')
        with self.assertRaises(ValueError): replace(self.release(), snapshot_json=canonical_json_bytes({'project_id':'q'}))
        record = RatificationRecord(record_id='rat1', project_id='p', draft_id='d', actor_id='a', actor_role='ratifier',
            timestamp_utc='2026-12-25T00:00:00Z', reason='ratificada', content_sha256='0'*64,
            report_sha256='1'*64, policy_sha256='2'*64, expected_revision=3)
        self.assertEqual(len(record.digest_sha256), 64)
        with self.assertRaises(ValueError): replace(record, timestamp_utc='not a timestamp')
