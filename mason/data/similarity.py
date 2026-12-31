"""Bounded local near-duplicate analysis. No editorial removals."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, fields
from hashlib import sha256
from itertools import combinations
import re
import unicodedata

from mason.contracts import ContractError, canonical_sha256
from . import fragments

ENGINE = "minhash-lines-1"
REPORT_SCHEMA = "1.4"
REPORT_PATH = "reports/similarity.json"
MAX_CHARS = 100_000
MAX_TOTAL_CHARS = 2_000_000
MAX_DOCUMENTS = 5000
MAX_PAIRS = 10000
MAX_BUCKET_VISITS = 100000
MIN_SIGNAL = 8
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_NUMBERS = re.compile(r"\d+(?:[.,]\d+)*")
_NEGATION = re.compile(r"\b(?:no|nunca|jamás|sin|not|never|without|cannot)\b|[不無无未非]")
_CLAUSES = re.compile(r"\b(?:debe|deben|deberá|puede|salvo|excepto|except|must|shall|may)\b")
_PRIME = (1 << 61) - 1


def _invalid():
    raise ContractError("INVALID_SIMILARITY", "Invalid similarity policy or evidence")


@dataclass(frozen=True, slots=True)
class SimilarityPolicy:
    mode: str = "report"
    profile: str = "auto"
    seed: int = 22
    width: int = 3
    permutations: int = 48
    bands: int = 16
    jaccard_permille: int = 800
    containment_permille: int = 900
    max_bucket: int = 64
    max_pairs_per_document: int = 64
    max_shingles: int = 10000
    compare_catalog: bool = False

    def __post_init__(self):
        if (type(self.mode) is not str or type(self.profile) is not str
                or self.mode not in ("report", "group") or self.profile not in ("auto", "word", "character")
                or type(self.compare_catalog) is not bool
                or (self.compare_catalog and self.mode != "group")):
            _invalid()
        for value, minimum, maximum in (
            (self.seed, 0, 2**31 - 1), (self.width, 2, 8), (self.permutations, 4, 128),
            (self.bands, 1, 64), (self.max_bucket, 1, 256), (self.max_pairs_per_document, 1, 256),
            (self.max_shingles, MIN_SIGNAL, 20000), (self.jaccard_permille, 1, 1000),
            (self.containment_permille, 1, 1000),
        ):
            if type(value) is not int or not minimum <= value <= maximum:
                _invalid()
        if self.permutations % self.bands:
            _invalid()

    @classmethod
    def parse(cls, data):
        if type(data) is not dict or set(data) - {f.name for f in fields(cls)}:
            _invalid()
        return cls(**data)

    @property
    def digest(self):
        return canonical_sha256([ENGINE, asdict(self)])


def sequences(text, policy):
    normalized = unicodedata.normalize("NFC", text).casefold()
    profile = policy.profile
    if profile == "auto":
        profile = "character" if _CJK.search(normalized) else "word"
    tokens = (re.findall(r"\w+", normalized) if profile == "word"
              else [c for c in normalized if c.isalnum()])
    n = policy.width
    units = set()
    for i in range(len(tokens) - n + 1):
        units.add(tuple(tokens[i:i+n]))
        if len(units) > policy.max_shingles:
            return profile, set(), "shingle_limit"
    return profile, units, "low_signal" if len(units) < MIN_SIGNAL else None


def _permutations(policy):
    for i in range(policy.permutations):
        raw = sha256(f"{ENGINE}/{policy.seed}/{i}".encode()).digest()
        yield 1 + int.from_bytes(raw[:8]) % (_PRIME - 1), int.from_bytes(raw[8:16]) % _PRIME


def signature(units, policy):
    values = [int.from_bytes(sha256("\0".join(unit).encode()).digest()[:8]) % _PRIME
              for unit in units]
    return tuple(min((a * x + b) % _PRIME for x in values) for a, b in _permutations(policy))


@dataclass
class Features:
    profile: str
    units: set
    markers: dict
    lines: dict
    abstention: str | None


def features(text, policy, lines=None):
    if len(text) > MAX_CHARS:
        return Features(policy.profile, set(), {}, {}, "character_limit")
    profile, units, reason = sequences(text, policy)
    markers = {name: pattern.findall(text.casefold()) for name, pattern in (
        ("numbers", _NUMBERS), ("negation", _NEGATION), ("clauses", _CLAUSES))}
    return Features(profile, units, markers, lines or {}, reason)


def classify(intersection, left, right, policy):
    union = left + right - intersection
    if not union or intersection < MIN_SIGNAL:
        return "below_threshold"
    if 1000 * intersection >= policy.jaccard_permille * union:
        return "near"
    if 1000 * intersection >= policy.containment_permille * min(left, right):
        return "containment"
    return "below_threshold"


def verify_pair(left, right, policy):
    common = len(left.units & right.units) if left.profile == right.profile else 0
    a, b = len(left.units), len(right.units)
    shared, total = fragments.shared(left.lines, right.lines)
    changes = sorted(k for k in left.markers if left.markers[k] != right.markers.get(k))
    result = classify(common, a, b, policy)
    if left.abstention or right.abstention or left.profile != right.profile:
        result = "abstain"
    elif result == "below_threshold" and shared:
        result = "fragment"
    return {"intersection": common, "union": a + b - common, "left_size": a,
            "jaccard": [common, a + b - common] if a + b else None,
            "coverage_left": [common, a] if a else None,
            "coverage_right": [common, b] if b else None,
            "right_size": b, "relation": result, "material_signals": changes,
            "editorial": "review" if changes or shared else "preserve",
            "fragments": shared, "shared_regions": total,
            "link": policy.mode == "group" and result in ("near", "containment")}


def _buckets(features_by_id, signatures, policy):
    buckets = defaultdict(list)
    width = policy.permutations // policy.bands
    for rev, feature in features_by_id.items():
        if rev in signatures:
            sig = signatures[rev]
            for start in range(0, len(sig), width):
                buckets[("lsh", feature.profile, start, sig[start:start+width])].append(rev)
        for positions in feature.lines.values():
            buckets[("line", positions[0]["sha256"])].append(rev)
    return buckets


def candidates(features_by_id, signatures, policy):
    buckets = _buckets(features_by_id, signatures, policy)
    omitted = defaultdict(set)
    pairs = {}
    degree = Counter()
    saturated = 0
    visits = 0
    for key, members in sorted(buckets.items()):
        if len(members) > policy.max_bucket:
            saturated += 1
            for rev in members:
                omitted[rev].add("bucket_limit")
            continue
        if len(members) < 2:
            continue
        if visits + len(members) * (len(members) - 1) // 2 > MAX_BUCKET_VISITS:
            for rev in members:
                omitted[rev].add("probe_limit")
            continue
        for pair in combinations(sorted(members), 2):
            visits += 1
            if pair not in pairs:
                if len(pairs) >= MAX_PAIRS or any(degree[r] >= policy.max_pairs_per_document for r in pair):
                    for rev in pair:
                        omitted[rev].add("pair_limit")
                    continue
                pairs[pair] = set()
                degree.update(pair)
            pairs[pair].add(key[0])
    return pairs, omitted, saturated


def analyze(refs, store, policy, *, cached=None, protected=None):
    """Rebuildable report. Only compact signatures may come from the optional cache."""
    from .selection import canonical_text, content_key

    features_by_id = {}
    signatures = {}
    details = {}
    remaining = MAX_TOTAL_CHARS
    truncated = defaultdict(set)
    hits = 0
    for rev, ref in sorted(refs.items()):
        if ref.project_id != store.project_id or ref.revision_id != rev:
            _invalid()
        info = {"snapshot": ref.snapshot_sha256, "document": ref.document_id,
                "profile": None, "abstention": None, "limits": [], "repeated": [],
                "catalog": "disabled" if protected is None else "incomplete"}
        details[rev] = info
        if ref.partial:
            info["abstention"] = "partial"
            continue
        if len(features_by_id) >= MAX_DOCUMENTS or not remaining:
            truncated[rev].add("run_limit")
            continue
        doc = store.read(ref)
        text = canonical_text(doc)
        if len(text) > min(remaining, MAX_CHARS):
            truncated[rev].add("character_limit" if len(text) > MAX_CHARS else "run_limit")
            continue
        remaining -= len(text)
        lines, limited = fragments.regions(doc)
        if limited:
            truncated[rev].add("region_limit")
        feature = features(text, policy, lines)
        features_by_id[rev] = feature
        info.update(profile=feature.profile, abstention=feature.abstention,
                    content=content_key(doc), units=len(feature.units),
                    repeated=[positions[:2] for positions in lines.values() if len(positions) > 1][:8])
        if feature.abstention:
            if feature.abstention == "shingle_limit":
                truncated[rev].add(feature.abstention)
            continue
        sig = (cached or {}).get(rev)
        if sig is None:
            sig = signature(feature.units, policy)
        else:
            hits += 1
        signatures[rev] = sig
        info["signature_sha256"] = canonical_sha256(list(sig))
        if protected is not None:
            info["catalog"] = protected.compare(feature, policy)
            if info["catalog"] == "incomplete":
                truncated[rev].add("catalog_limit")

    proposed, omitted, saturated = candidates(features_by_id, signatures, policy)
    for rev, reasons in omitted.items():
        truncated[rev].update(reasons)
    for rev, reasons in truncated.items():
        details[rev]["limits"] = sorted(reasons)
    pairs = []
    for (left, right), via in sorted(proposed.items()):
        result = verify_pair(features_by_id[left], features_by_id[right], policy)
        pairs.append({"left": left, "right": right, "via": sorted(via),
                      "same_identity": details[left]["content"] == details[right]["content"],
                      **result})
    summary = {"documents": len(refs), "possible_pairs": len(refs) * (len(refs) - 1) // 2,
               "examined": len(pairs), "saturated_buckets": saturated,
               "truncated_documents": len(truncated),
               "abstentions": sum(bool(d["abstention"]) for d in details.values()),
               "relations": dict(Counter(pair["relation"] for pair in pairs)),
               "catalog_matches": sum(d["catalog"] == "near" for d in details.values())}
    return ({"schema_version": "1.0", "artifact_type": "similarity", "engine": ENGINE,
             "project_id": store.project_id, "policy": asdict(policy), "summary": summary,
             "limits": {"characters": MAX_CHARS, "total_characters": MAX_TOTAL_CHARS,
                        "documents": MAX_DOCUMENTS, "pairs": MAX_PAIRS,
                        "bucket_visits": MAX_BUCKET_VISITS, "min_units": MIN_SIGNAL},
             "coverage": "incomplete" if truncated or summary["abstentions"] else "indexed",
             "documents": details, "pairs": pairs}, signatures, hits)


def protected_index(engine, split_policy, root, project):
    if engine and engine.compare_catalog:
        from .decontamination import ProtectedSequences
        if not split_policy or not split_policy.catalog_sha256:
            _invalid()
        return ProtectedSequences(root, project, split_policy.catalog_sha256, engine)
