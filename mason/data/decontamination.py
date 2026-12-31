"""Restricted, content-addressed local evaluation fingerprints."""
from collections import deque
from pathlib import Path
import re
import unicodedata

from mason.contracts import ContractError, canonical_sha256
from mason.contracts.validation import require_hash, require_id

POLICY = "plain-nfc-lines-12-1"
MAX_UNITS = 250_000
MAX_CHARS = 4_000_000


def _invalid():
    raise ContractError("INVALID_CATALOG", "Missing, incompatible or unauthorized catalog")


def _units(text):
    if not isinstance(text, str) or len(text) > MAX_CHARS:
        _invalid()
    text = unicodedata.normalize("NFC", text.removeprefix("\ufeff").replace(
        "\r\n", "\n").replace("\r", "\n").rstrip("\n"))
    if not text.strip():
        _invalid()
    yield "document", text
    for line in text.split("\n"):
        if line.strip():
            yield "paragraph", line
    window = deque(maxlen=12)
    for token in re.finditer(r"\S+", text):
        window.append(token.group())
        if len(window) == 12:
            yield "sequence", " ".join(window)


def _fingerprint(project, kind, value):
    return canonical_sha256([project, POLICY, kind, value])


def _location(root, project, digest):
    require_id(project, "project_id")
    require_hash(digest, "catalog_sha256")
    path = Path(root).absolute() / "sources" / "projects" / project / "protected" / (digest + ".json")
    if path.resolve() != path:
        _invalid()
    return path


def register_catalog(storage_root, project_id, version, texts, *, authorized: bool, similarity=None):
    """Run only on authorized evaluation inputs in the restricted environment."""
    from .reports.io import write_json_atomic

    require_id(version, "version")
    require_id(project_id, "project_id")
    if authorized is not True or isinstance(texts, (str, bytes)):
        _invalid()
    if similarity is not None:
        from .similarity import SimilarityPolicy
        if not isinstance(similarity, SimilarityPolicy) or not similarity.compare_catalog:
            _invalid()
    protected = set()
    feature_count = 0
    units = set()
    total = 0
    characters = 0
    for text in texts:
        for kind, value in _units(text):
            total += 1
            characters += len(value)
            if total > MAX_UNITS or characters > 16 * MAX_CHARS:
                _invalid()
            units.add(_fingerprint(project_id, kind, value))
        if similarity is not None:
            from .similarity import features
            feature = features(text, similarity)
            if feature.abstention:
                _invalid()
            # A protected paragraph can occur inside a larger, unrelated work.
            for unit in (text, *text.splitlines()):
                region = feature if unit == text else features(unit, similarity)
                if region.abstention:
                    continue
                values = tuple(sorted(_protected_units(project_id, region)))
                if values not in protected:
                    protected.add(values)
                    feature_count += len(values)
                    if feature_count > 100000:
                        _invalid()
    if not units:
        _invalid()
    data = {"project": project_id, "version": version, "purpose": "evaluation_exclusion",
            "authorized": True, "policy": POLICY, "units": sorted(units)}
    if similarity is not None:
        data["approximate"] = {"policy": similarity.digest,
                               "documents": [list(values) for values in sorted(protected)]}
    digest = canonical_sha256(data)
    path = _location(storage_root, project_id, digest)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json_atomic(path, data)
    return digest


def _catalog_data(root, project, digest):
    from .reports.io import read_json_object

    path = _location(root, project, digest)
    if not path.is_file() or path.stat().st_size > 28_000_000:
        _invalid()
    data = read_json_object(path)
    units = data.get("units")
    if (canonical_sha256(data) != digest or data.get("project") != project
            or data.get("policy") != POLICY or data.get("authorized") is not True
            or data.get("purpose") != "evaluation_exclusion"
            or type(units) is not list or not 0 < len(units) <= MAX_UNITS):
        _invalid()
    require_id(data.get("version"), "version")
    return data


def load_catalog(root, project, digest):
    data = _catalog_data(root, project, digest)
    return frozenset(require_hash(item, "unit") for item in data["units"])


def inspect_text(project, catalog, text):
    if catalog is None:
        return "disabled"
    if len(text) > MAX_CHARS or not text.strip():
        return "incomplete"
    for n, (kind, value) in enumerate(_units(text)):
        if n >= MAX_UNITS:
            return "incomplete"
        if _fingerprint(project, kind, value) in catalog:
            return kind
    return "checked"


def _protected_units(project, feature):
    return {canonical_sha256([project, "evaluation-shingles-1", feature.profile, list(unit)])
            for unit in feature.units}


class ProtectedSequences:
    """Private inverted index. Never export evaluation sequences or identifiers."""

    def __init__(self, root, project, digest, policy):
        data = _catalog_data(root, project, digest).get("approximate")
        if (not isinstance(data, dict) or data.get("policy") != policy.digest
                or not isinstance(data.get("documents"), list) or not data["documents"]):
            _invalid()
        self.project = project
        self.postings = {}
        self.sizes = []
        total = 0
        for i, units in enumerate(data["documents"]):
            if (not isinstance(units, list) or not units or len(units) > policy.max_shingles
                    or any(type(v) is not str for v in units) or sorted(set(units)) != units):
                _invalid()
            total += len(units)
            if total > 100000:
                _invalid()
            self.sizes.append(len(units))
            for unit in units:
                self.postings.setdefault(require_hash(unit, "protected_unit"), []).append(i)

    def compare(self, feature, policy):
        from collections import Counter
        from .similarity import classify
        hits = Counter()
        for unit in _protected_units(self.project, feature):
            group = self.postings.get(unit, ())
            if len(group) > policy.max_bucket:
                return "incomplete"
            hits.update(group)
            if len(hits) > policy.max_pairs_per_document:
                return "incomplete"
        for i, count in hits.items():
            if classify(count, len(feature.units), self.sizes[i], policy) in ("near", "containment"):
                return "near"
        return "checked"
