"""Local opt-in exclusion rules. Never return matching text."""
from dataclasses import dataclass
import re

from mason.contracts import ContractError

_EMAIL = re.compile(r"[\w.+%-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}\b")
_SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----|"
    r"\b(?:api[_-]?key|password|access[_-]?token|client[_-]?secret)"
    r"""["']?\s*[:=]\s*["']?[^\s"']{8,}""", re.I)


@dataclass(frozen=True, slots=True)
class PrivacyPolicy:
    exclude_emails: bool = True
    exclude_secrets: bool = True
    allowed_licenses: tuple[str, ...] = ()

    def __post_init__(self):
        if (type(self.exclude_emails) is not bool or type(self.exclude_secrets) is not bool
                or type(self.allowed_licenses) is not tuple or len(self.allowed_licenses) > 128
                or any(type(x) is not str or not x.strip() or len(x) > 1000
                       for x in self.allowed_licenses)):
            raise ContractError("CONFIG_INVALID", "Invalid privacy policy")

    def permits_license(self, license_id):
        return not self.allowed_licenses or license_id in self.allowed_licenses

    def check(self, text):
        if self.exclude_secrets and _SECRET.search(text):
            return "POSSIBLE_SECRET"
        if self.exclude_emails and "@" in text and _EMAIL.search(text):
            return "POSSIBLE_EMAIL"
        return None

    def effective_dict(self):
        return {"policy_version": "local-exclusions-1",
                "exclude_emails": self.exclude_emails,
                "exclude_secrets": self.exclude_secrets,
                "allowed_licenses": list(self.allowed_licenses)}
