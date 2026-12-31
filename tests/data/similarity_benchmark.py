"""Small frozen lexical benchmark. No real user data or model downloads."""
from itertools import combinations
import json
from time import perf_counter
import tracemalloc

from mason.data import PlaintextExtractor, Source
from mason.data.similarity import SimilarityPolicy, analyze, features, verify_pair
from tests.data.similarity_cases import CASES
from tests.data.test_pipeline_txt import make_source


class Sample:
    """In-memory fixture using real TXT extraction and exact snapshot references."""
    project_id = "proj1"

    def __init__(self, texts):
        from mason.data.sources.store import _ref_for
        self.refs = {}
        self.docs = {}
        self.ids = {}
        for name, text in texts.items():
            raw = text.encode()
            source = make_source(raw, document_id=name)
            doc = PlaintextExtractor().extract(Source(source, raw)).document
            ref = _ref_for(doc, doc.snapshot())
            self.docs[ref.revision_id] = doc
            self.ids[name] = ref.revision_id
            self.refs[ref.revision_id] = ref

    def read(self, ref):
        return self.docs[ref.revision_id]


def benchmark(split="test", *, include_duplicates=False):
    cases = [case for case in CASES if case.split == split]
    texts = {case.name + side: getattr(case, side) for case in cases for side in ("left", "right")}
    sample = Sample(texts)
    policy = SimilarityPolicy()
    tracemalloc.start()
    start = perf_counter()
    report, _, _ = analyze(sample.refs, sample, policy)
    seconds = perf_counter() - start
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    pairs = {(p["left"], p["right"]): p for p in report["pairs"]}
    records = {sample.ids[k]: features(v, policy) for k, v in texts.items()}
    exhaustive = set()
    for a, b in combinations(sorted(records), 2):
        if verify_pair(records[a], records[b], policy)["relation"] in ("near", "containment"):
            exhaustive.add((a, b))
    metrics = {}
    duplicates = {"labelled": 0, "positives": 0, "predicted": 0, "tp": 0}
    for case in cases:
        a, b = sorted(sample.ids[case.name + side] for side in ("left", "right"))
        if include_duplicates and case.duplicate is not None:
            predicted = pairs.get((a, b), {}).get("relation") == "near"
            duplicates["labelled"] += 1
            duplicates["positives"] += case.duplicate
            duplicates["predicted"] += predicted
            duplicates["tp"] += predicted and case.duplicate
        profile = records[a].profile
        m = metrics.setdefault(profile, {"labelled": 0, "positives": 0, "retrieved": 0,
                                         "verified": 0, "tp": 0, "fp": 0, "abstained": 0})
        m["labelled"] += 1
        m["positives"] += case.leakage
        m["retrieved"] += case.leakage and (a, b) in pairs
        m["abstained"] += bool(records[a].abstention or records[b].abstention)
        if pairs.get((a, b), {}).get("relation") in ("near", "containment"):
            m["verified"] += 1
            m["tp" if case.leakage else "fp"] += 1
    for m in metrics.values():
        m["precision"] = m["tp"] / m["verified"] if m["verified"] else None
        m["recall"] = m["tp"] / m["positives"] if m["positives"] else None
    return {**({"duplicates": duplicates} if include_duplicates else {}),
            "split": split, "profiles": metrics, "summary": report["summary"],
            "exhaustive": len(exhaustive), "recovered": len(exhaustive.intersection(pairs)),
            "seconds": round(seconds, 4), "peak_python_bytes": peak}


if __name__ == "__main__":
    print(json.dumps([benchmark("dev"), benchmark()], indent=2))
