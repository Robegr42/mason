"""Opt-in, local policy decisions. Receipts never contain matching text."""
from collections import Counter
from dataclasses import dataclass
import re

from mason.contracts import ContractError, PermissionPurpose, canonical_sha256
from mason.contracts.validation import require_hash, require_id

_PURPOSES = tuple(p.value for p in PermissionPurpose)
VERSION = "local-exclusions-2"
ACTIONS = ("pass", "flag", "quarantine", "reject")
LICENSE_MODES = ("allowlist", "review_unknown", "reject_unknown", "report_only")
_CODES = {"email": "POSSIBLE_EMAIL", "secret": "POSSIBLE_SECRET",
          "ssn": "POSSIBLE_SSN", "repetition": "REPEATED_LINES"}
_EMAIL = re.compile(r"[\w.+%-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}\b")
_SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----|"
    r"\b(?:api[_-]?key|password|access[_-]?token|client[_-]?secret)"
    r"""["']?\s*[:=]\s*["']?[^\s"']{8,}""", re.I)
_SSN = re.compile(r"\b(?:ssn|social security number|seguro social)\s*[:=]?\s*"
                  r"\d{3}[- ]?\d{2}[- ]?\d{4}\b", re.I)


def detect(text, enabled):
    """Return rule names only. Limit repetition sampling to 128 lines."""
    if "secret" in enabled and _SECRET.search(text):
        yield "secret"
    if "email" in enabled and "@" in text and _EMAIL.search(text):
        yield "email"
    if "ssn" in enabled and _SSN.search(text):
        yield "ssn"
    if "repetition" in enabled:
        lines = [line.strip() for line in text[:65536].splitlines()[:128] if line.strip()]
        if len(lines) >= 8 and max(Counter(lines).values()) * 4 >= len(lines) * 3:
            yield "repetition"


@dataclass(frozen=True, slots=True)
class Review:
    id: str
    reviewer: str
    decision: str

    def __post_init__(self):
        require_hash(self.id, "review id")
        require_id(self.reviewer, "reviewer")
        if self.decision not in ("allow", "deny"):
            raise ContractError("CONFIG_INVALID", "Invalid privacy review")

    def to_dict(self):
        return {"id": self.id, "reviewer": self.reviewer, "decision": self.decision}


@dataclass(frozen=True, slots=True)
class PrivacyPolicy:
    exclude_emails: bool = True
    exclude_secrets: bool = True
    allowed_licenses: tuple[str, ...] = ()
    license_mode: str | None = None
    actions: tuple[tuple[str, str], ...] = ()
    reviews: tuple[Review, ...] = ()
    withhold_on_flag: tuple[str, ...] = ()

    def __post_init__(self):
        if (type(self.exclude_emails) is not bool or type(self.exclude_secrets) is not bool
                or type(self.allowed_licenses) is not tuple or len(self.allowed_licenses) > 128
                or any(type(x) is not str or not x.strip() or len(x) > 1000
                       for x in self.allowed_licenses)
                or self.license_mode not in (None, *LICENSE_MODES)
                or (self.license_mode == "allowlist" and not self.allowed_licenses)
                or type(self.actions) is not tuple
                or any(type(pair) is not tuple or len(pair) != 2 or
                       type(pair[0]) is not str or pair[0] not in _CODES or
                       pair[1] not in ACTIONS for pair in self.actions)
                or len(dict(self.actions)) != len(self.actions)
                or type(self.withhold_on_flag) is not tuple
                or any(p not in _PURPOSES for p in self.withhold_on_flag)
                or len(set(self.withhold_on_flag)) != len(self.withhold_on_flag)
                or type(self.reviews) is not tuple
                or any(not isinstance(r, Review) for r in self.reviews)
                or len({r.id for r in self.reviews}) != len(self.reviews)):
            raise ContractError("CONFIG_INVALID", "Invalid privacy policy")

    def license_action(self, license_id):
        if self.allowed_licenses and license_id in self.allowed_licenses:
            return "pass"
        if self.license_mode == "report_only":
            return "flag" if self.allowed_licenses or not license_id else "pass"
        if self.allowed_licenses and license_id:
            return "reject"
        if not license_id:
            if self.license_mode == "review_unknown":
                return "quarantine"
            if self.allowed_licenses or self.license_mode == "reject_unknown":
                return "reject"
        return "pass"

    def permits_license(self, license_id):
        return self.license_action(license_id) in ("pass", "flag")

    def rules(self):
        return {"email": "reject" if self.exclude_emails else "pass",
                "secret": "reject" if self.exclude_secrets else "pass",
                **dict(self.actions)}

    def check(self, text):
        rules = self.rules()
        return next((_CODES[name] for name in detect(text, rules)
                     if rules[name] in ("reject", "quarantine")), None)

    def effective_dict(self):
        return {"policy_version": VERSION, "actions": self.rules(),
                "allowed_licenses": sorted(self.allowed_licenses),
                "license_mode": self.license_mode,
                "withhold_on_flag": sorted(self.withhold_on_flag),
                "reviews": [r.to_dict() for r in sorted(self.reviews, key=lambda r: r.id)]}

    def assess(self, source, texts, *, stage, context):
        findings = {}
        if stage == "source":
            action = self.license_action(source.license)
            if action != "pass":
                findings["LICENSE_NOT_ALLOWED" if action == "reject" else
                         "LICENSE_UNVERIFIED"] = action
        rules = self.rules()
        enabled = {key for key, action in rules.items() if action != "pass"}
        try:
            for value in texts:
                if value:
                    for rule in detect(value, enabled):
                        findings[_CODES[rule]] = rules[rule]
        except Exception:
            # Do not expose detector error details or let a failed scan pass.
            findings["PRIVACY_UNAVAILABLE"] = "reject"
        ordered = sorted(findings, key=lambda k: (-ACTIONS.index(findings[k]), k))
        action = findings[ordered[0]] if ordered else "pass"
        details = {"version": VERSION, "stage": stage, "action": action,
                   "reasons": ordered, "rules": findings}
        if action == "quarantine":
            key = canonical_sha256({"source": source.to_dict(), "context": context,
                                    "decision": details})
            details["review_id"] = key
            review = next((r for r in self.reviews if r.id == key), None)
            if review:
                details["review"] = review.to_dict()
                details["action"] = "flag" if review.decision == "allow" else "reject"
        details["withheld"] = (sorted(self.withhold_on_flag)
                               if details["action"] == "flag" and "review" not in details else [])
        return details


def privacy_summary(entries):
    """Count each assessed document once, even when multiple rules fired."""
    groups = {name: Counter() for name in ("action", "reason", "stage", "format",
                                          "profile", "language")}
    for row in entries:
        receipts = [d["details"] for d in row["diagnostics"]
                    if d["code"] == "PRIVACY_DECISION"]
        if not receipts:
            continue
        action = max((r["action"] for r in receipts), key=ACTIONS.index)
        groups["action"][action] += 1
        groups["reason"].update({code for r in receipts for code in r["reasons"]})
        for r in receipts:
            groups["stage"][(r["stage"], r["action"])] += 1
        for name in ("format", "profile", "language"):
            groups[name][(receipts[-1][name], action)] += 1
    result = {}
    for name, counts in groups.items():
        if name in ("reason", "action"):
            result[name] = dict(counts)
        else:
            result[name] = {}
            for (group, action), count in counts.items():
                result[name].setdefault(group, {})[action] = count
    return result


def withheld_purposes(row):
    return {p for d in row["diagnostics"] if d["code"] == "PRIVACY_DECISION"
            for p in d["details"]["withheld"]}


def validate_decisions(diagnostics, status, reason):
    """Check precedence and ensure blocked receipts never accompany a snapshot."""
    from mason.data.reports.io import fail
    receipts = [d.get("details", {}) for d in diagnostics if d["code"] == "PRIVACY_DECISION"]
    if not receipts:
        return
    if [r.get("stage") for r in receipts] not in (["source"], ["source", "content"]):
        fail("INVALID_MANIFEST", "Unexpected privacy stages")
    if status in ("accepted", "not_assigned") and len(receipts) != 2:
        fail("INVALID_MANIFEST", "Missing content decision")
    for item in receipts:
        rules = item.get("rules")
        if (item.get("version") != VERSION or type(rules) is not dict or
                not all(type(item.get(k)) is str for k in ("format", "language", "profile")) or
                any(k not in (*_CODES.values(), "LICENSE_NOT_ALLOWED", "LICENSE_UNVERIFIED",
                              "PRIVACY_UNAVAILABLE") or v not in ACTIONS[1:]
                    for k, v in rules.items())):
            fail("INVALID_MANIFEST", "Invalid privacy receipt")
        keys = sorted(rules, key=lambda k: (-ACTIONS.index(rules[k]), k))
        action = rules[keys[0]] if keys else "pass"
        if action == "quarantine":
            require_hash(item.get("review_id"), "review_id")
            if "review" in item:
                review = item["review"]
                if (type(review) is not dict or set(review) != {"id", "reviewer", "decision"}
                        or review["id"] != item["review_id"]):
                    fail("INVALID_MANIFEST", "Invalid review reference")
                action = "flag" if Review(**review).decision == "allow" else "reject"
        elif "review" in item or "review_id" in item:
            fail("INVALID_MANIFEST", "Unexpected privacy review")
        withheld = item.get("withheld")
        if (type(withheld) is not list or any(p not in _PURPOSES for p in withheld)
                or withheld != sorted(set(withheld)) or (withheld and action != "flag")
                or ("training" in withheld and status == "accepted")):
            fail("INVALID_MANIFEST", "Inconsistent purpose restrictions")
        if keys != item.get("reasons") or action != item.get("action"):
            fail("INVALID_MANIFEST", "Inconsistent privacy decision")
        if action in ("reject", "quarantine") and (
                status != "rejected" or item is not receipts[-1] or reason != keys[0]):
            fail("INVALID_MANIFEST", "Blocked document retained")
