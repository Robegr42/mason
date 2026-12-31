from dataclasses import replace
from unittest.mock import patch

from mason.contracts import ContractError
from tests.data.curation_case import CurationCase, make_source


def receipt(row):
    from mason.data.privacy import ACTIONS
    return max((d["details"] for d in row["diagnostics"] if d["code"] == "PRIVACY_DECISION"),
               key=lambda info: ACTIONS.index(info["action"]))


class PrivacyTests(CurationCase):
    def test_multiple_actions_no_sensitive_output(self):
        raw = b"contact@example.invalid " + b"password=" + b"x" * 12
        name = "private@example.invalid.txt"
        _, rows = self.execute({name: raw},
            "  privacy:\n    actions: {email: flag, secret: quarantine}\n"
            "  checkpoints: true\n  identity_index: true\n")
        self.assertEqual(rows[0]["status"], "rejected")
        info = receipt(rows[0])
        self.assertEqual(info["action"], "quarantine")
        self.assertEqual(set(info["reasons"]), {"POSSIBLE_EMAIL", "POSSIBLE_SECRET"})
        self.assertIsNone(rows[0]["revision_id"])
        for path in self.storage.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"example.invalid", path.read_bytes())
                self.assertNotIn(b"x" * 12, path.read_bytes())

    def test_unknown_license_and_explicit_review(self):
        files = {"item.txt": b"Some public prose."}
        cfg = "  privacy:\n    license_mode: review_unknown\n"
        _, rows = self.execute(files, cfg)
        info = receipt(rows[0])
        self.assertEqual(info["action"], "quarantine")
        cfg += f'    reviews:\n      - {{id: "{info["review_id"]}", reviewer: editor, decision: allow}}\n'
        _, approved = self.execute(files, cfg, run="approved")
        self.assertEqual(approved[0]["status"], "accepted")
        _, changed = self.execute({"item.txt": b"New edition"}, cfg, run="other")
        self.assertEqual(changed[0]["status"], "rejected")
        source = replace(make_source(files["item.txt"], document_id="doc-0"), permissions=())
        _, denied = self.execute(files, cfg, run="denied", sources={"item.txt": source})
        self.assertNotEqual(denied[0]["status"], "accepted")

    def test_flag_and_rejection_precedence(self):
        files = {"plain.txt": b"Legitimate discussion about passwords."}
        _, rows = self.execute(files, "  privacy:\n    license_mode: report_only\n")
        self.assertEqual(receipt(rows[0])["action"], "flag")
        self.assertEqual(rows[0]["status"], "accepted")
        with self.assertRaises(ContractError):
            self.execute(files, "  privacy:\n    actions: {email: typo}\n", run="invalid")

    def test_source_metadata_and_failed_detector(self):
        files = {"item.txt": b"Ordinary text"}
        record = replace(make_source(files["item.txt"], document_id="doc"), title="a@example.invalid")
        _, rows = self.execute(files, "  privacy: {}\n", sources={"item.txt": record})
        self.assertEqual(rows[0]["reason_code"], "POSSIBLE_EMAIL")
        with patch("mason.data.privacy.detect", side_effect=RuntimeError("private detail")):
            _, rows = self.execute(files, "  privacy: {}\n", run="failed")
        self.assertEqual(rows[0]["reason_code"], "PRIVACY_UNAVAILABLE")
        self.assertNotIn("private detail", str(rows))

    def test_cross_leaf_detection_and_summary(self):
        from mason.data.privacy import PrivacyPolicy, privacy_summary
        from mason.data.pipelines.filters import document_values
        from tests.data.test_document_ir import fixture
        doc, source = fixture()
        leaves = tuple(replace(b, text=t) for b, t in zip(doc.blocks, ("user@", "example.invalid")))
        from types import SimpleNamespace
        doc = SimpleNamespace(blocks=leaves, leaves=lambda: leaves, diagnostics=())
        result = PrivacyPolicy().assess(source, document_values(doc, doc, "user@ example.invalid"),
                                        stage="content", context={})
        self.assertEqual(result["action"], "reject")
        _, rows = self.execute({"a.txt": b"ordinary", "b.txt": b"a@example.invalid"},
                                "  privacy:\n    license_mode: report_only\n")
        totals = privacy_summary(rows)
        self.assertEqual(totals["action"], {"flag": 1, "reject": 1})
        self.assertEqual(totals["reason"]["LICENSE_UNVERIFIED"], 2)

    def test_flag_can_withhold_one_purpose_without_granting_others(self):
        from mason.contracts import PermissionPurpose, PermissionStatus, SourcePermission
        from mason.data.identity_index import IdentityIndex
        data = b"author@example.invalid"
        source = make_source(data, document_id="doc", permissions=tuple(
            SourcePermission(purpose=p, status=PermissionStatus.ALLOWED)
            for p in (PermissionPurpose.TRAINING, PermissionPurpose.KNOWLEDGE)))
        _, rows = self.execute({"a.txt": data},
            "  identity_index: true\n  privacy:\n    actions: {email: flag}\n"
            "    withhold_on_flag: [training]\n", sources={"a.txt": source})
        self.assertEqual(rows[0]["reason_code"], "PRIVACY_VIEW_WITHHELD")
        index = IdentityIndex(self.storage, "proj1")
        self.assertEqual(index.representatives("sample", "training"), ())
        self.assertEqual(index.representatives("sample", "knowledge"), ("doc",))
        self.assertEqual(index.representatives("sample", "evaluation"), ())

    def test_rule_precedence_and_review_invalidation(self):
        files = {"plain.txt": b"contact@example.invalid " + b"password=" + b"x"*12}
        cfg = "  privacy:\n    actions: {email: quarantine, secret: reject}\n"
        _, rows = self.execute(files, cfg)
        self.assertEqual(receipt(rows[0])["action"], "reject")
        self.assertNotIn("review_id", receipt(rows[0]))
        self.assertEqual(rows[0]["reason_code"], "POSSIBLE_SECRET")
        files = {"plain.txt": b"user@example.invalid"}
        _, pending = self.execute(files, cfg, run="review")
        key = receipt(pending[0])["review_id"]
        cfg += f'    reviews: [{{id: "{key}", reviewer: editor, decision: allow}}]\n'
        _, approved = self.execute(files, cfg, run="yes")
        self.assertEqual(approved[0]["status"], "accepted")
        _, invalid = self.execute(files, cfg.replace("secret: reject", "secret: flag"), run="changed")
        self.assertEqual(invalid[0]["status"], "rejected")

    def test_invalid_policies(self):
        for cfg in ("license_mode: allowlist", "license_mode: ignore",
                    "actions: {secret: allow}", "withhold_on_flag: [unrecognized]",
                    "exclude_emails: true\n    actions: {email: flag}",
                    "reviews: [{id: bad, reviewer: editor, decision: allow}]"):
            with self.subTest(cfg=cfg), self.assertRaises(ContractError):
                self.execute({"a.txt": b"Example"}, f"  privacy:\n    {cfg}\n")

    def test_repetition_flag_and_reviewer_cannot_grant_permission(self):
        files = {"a.txt": b"Repeated line\n"*9}
        source = replace(make_source(files["a.txt"], document_id="a"), permissions=())
        cfg = "  privacy:\n    actions: {repetition: quarantine}\n"
        _, rows = self.execute(files, cfg, sources={"a.txt": source})
        self.assertEqual(rows[0]["reason_code"], "REPEATED_LINES")
        key = receipt(rows[0])["review_id"]
        cfg += f'    reviews: [{{id: "{key}", reviewer: editor, decision: allow}}]\n'
        _, rows = self.execute(files, cfg, run="reviewed", sources={"a.txt": source})
        self.assertEqual(rows[0]["reason_code"], "TRAINING_NOT_AUTHORIZED")
