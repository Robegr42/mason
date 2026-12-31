"""Replayable exact exclusions and group assignments for training manifests."""
from dataclasses import dataclass

from mason.contracts import ContractError, canonical_sha256
from mason.contracts.validation import require_hash, require_id
from .decontamination import inspect_text, load_catalog

NAMES = ("train", "validation", "test")
SCHEMA = "1.2"


def _invalid():
    raise ContractError("INVALID_SPLIT_POLICY", "Invalid partition policy or evidence")


@dataclass(frozen=True)
class SplitPolicy:
    catalog_sha256: str | None = None
    seed: str | None = None
    percentages: tuple[int, ...] | None = None

    def __post_init__(self):
        if self.catalog_sha256 is not None:
            require_hash(self.catalog_sha256, "catalog_sha256")
        if self.seed is not None:
            require_id(self.seed, "seed")
        if (self.seed is None) != (self.percentages is None):
            _invalid()
        if self.percentages is not None:
            if (type(self.percentages) is not tuple or len(self.percentages) != 3
                    or any(type(n) is not int or n < 0 for n in self.percentages)
                    or sum(self.percentages) != 100):
                _invalid()

    @classmethod
    def parse(cls, data):
        if type(data) is not dict or set(data) - {"catalog_sha256", "seed", "percentages"}:
            _invalid()
        if any(v is None for v in data.values()):
            _invalid()
        values = data.get("percentages")
        if values is not None and (type(values) is not dict or set(values) != set(NAMES)):
            _invalid()
        return cls(data.get("catalog_sha256"), data.get("seed"),
                   tuple(values[k] for k in NAMES) if values else None)

    def to_dict(self):
        result = {}
        if self.catalog_sha256:
            result["catalog_sha256"] = self.catalog_sha256
        if self.seed:
            result.update(seed=self.seed, percentages=dict(zip(NAMES, self.percentages)))
        return result

    def catalog(self, root, project):
        if self.catalog_sha256:
            return load_catalog(root, project, self.catalog_sha256)

    def choose(self, group):
        if not self.seed:
            return None
        bucket = int(canonical_sha256([self.seed, group]), 16) % 100
        for name, weight in zip(NAMES, self.percentages):
            if bucket < weight:
                return name
            bucket -= weight


def inputs_for(rows, sources, splits, snapshots, project):
    inputs = []
    for row in rows:
        path = row["path"]
        src = sources.get(path)
        if src is None or src.project_id != project or not src.document_id:
            continue
        assignment = splits.get(path)
        ref = snapshots.get(path)
        inputs.append({
            "document": canonical_sha256(src.document_id),
            "source": canonical_sha256(src.source_id),
            "bytes": src.source_sha256,
            "revision": ref.revision_id if ref else None,
            "group": canonical_sha256(assignment.split_group_id)
                     if assignment and assignment.split_group_id else None,
            "parents": sorted(canonical_sha256(k) for k in assignment.parents) if assignment else [],
            "reserved": bool(assignment and assignment.reserved),
            "explicit": assignment.split if assignment else None,
        })
    return sorted(inputs, key=canonical_sha256)


def resolve(policy, inputs, refs, store, project, catalog, similarity=None):
    from .selection import Partitions, canonical_text, content_key

    graph = Partitions()
    evidence = {}
    documents = set()
    parents = set()
    near = {}
    if similarity:
        near = similarity["documents"]
        if similarity["policy"]["mode"] != "group" or set(near) != set(refs):
            _invalid()
        for pair in similarity["pairs"]:
            if pair["link"]:
                graph.check(None, links=(("revision", pair["left"]), ("revision", pair["right"])))
    for item in inputs:
        doc = require_hash(item["document"], "document")
        documents.add(doc)
        rev = item["revision"]
        if (item["explicit"] not in (*NAMES, None) or type(item["reserved"]) is not bool
                or (item["reserved"] and item["explicit"] is not None)
                or type(item["parents"]) is not list or doc in item["parents"]):
            _invalid()
        if item["group"] is not None:
            require_hash(item["group"], "group")
        links = [("document", doc), ("source", require_hash(item["source"], "source"))]
        for parent in item["parents"]:
            parents.add(require_hash(parent, "parent"))
            links.append(("document", parent))
        key = None
        if rev is not None:
            ref = refs.get(rev)
            if (ref is None or rev in evidence or canonical_sha256(ref.document_id) != doc
                    or canonical_sha256(ref.source_id) != item["source"]
                    or ref.source_sha256 != item["bytes"]):
                _invalid()
            document = store.read(ref)
            text = canonical_text(document)
            key = content_key(document)
            match = inspect_text(project, catalog, text)
            if similarity:
                links.append(("revision", rev))
                approximate = near[rev]["catalog"]
                if match in ("checked", "disabled"):
                    if approximate == "near":
                        match = "near"
                    elif approximate == "incomplete":
                        match = "incomplete"
            evidence[rev] = {"match": match,
                             "bytes": len(text.encode()), "content": key}
        graph.check(item["explicit"], group=item["group"], content=key,
                    binary=require_hash(item["bytes"], "bytes"), links=tuple(links))
    if set(evidence) != set(refs) or not parents <= documents:
        _invalid()
    by_doc = {}
    for item in inputs:
        by_doc.setdefault(item["document"], []).append(item)
    for members, explicit in graph.components(("document", doc) for doc in documents):
        group = canonical_sha256([project, members])
        items = [i for doc in members for i in by_doc[doc]]
        revs = [i["revision"] for i in items if i["revision"] is not None]
        matches = {evidence[r]["match"] for r in revs}
        reason = None
        if matches & {"document", "paragraph", "sequence", "near"}:
            reason = "PROTECTED_CONTENT"
        elif "incomplete" in matches or len(revs) != len(items):
            reason = "SPLIT_COVERAGE_INCOMPLETE"
        elif any(i["reserved"] for i in items):
            reason = "SPLIT_RESERVED"
        for i in items:
            if i["revision"] is not None:
                split = (explicit or policy.choose(group)) if policy.seed else i["explicit"]
                evidence[i["revision"]].update(group=group, split=split, exclusion=reason)
    return evidence


def receipt(policy, inputs, decisions, selected, similarity=None):
    summary = {}
    for name in (*NAMES, "unassigned"):
        items = [decisions[r] for r in selected if (decisions[r]["split"] or "unassigned") == name]
        summary[name] = {"documents": len(items), "groups": len({i["group"] for i in items}),
                         "text_bytes": sum(i["bytes"] for i in items)}
        if policy.seed and name in NAMES:
            weight = policy.percentages[NAMES.index(name)]
            summary[name]["deviation_x100"] = len(items) * 100 - len(selected) * weight
    body = {"policy": policy.to_dict(), "inputs": inputs, "decisions": decisions,
            "selected": sorted(selected), "summary": summary,
            "unchecked_inputs": len(inputs) - len(decisions)}
    if similarity:
        body["similarity"] = {"policy": similarity["policy"], "sha256": canonical_sha256(similarity)}
    return {"assignment": "groups-2" if similarity else "groups-1",
            "null_is_train": False, "evidence": body,
            "sha256": canonical_sha256(body)}


def replay(value, refs, store, root, project):
    try:
        body = value["evidence"]
        policy = SplitPolicy.parse(body["policy"])
        similarity = None
        if "similarity" in body:
            from .similarity import SimilarityPolicy, analyze, protected_index
            engine = SimilarityPolicy.parse(body["similarity"]["policy"])
            if engine.mode != "group":
                _invalid()
            protected = protected_index(engine, policy, root, project)
            similarity, _, _ = analyze(refs, store, engine, protected=protected)
        decisions = resolve(policy, body["inputs"], refs, store, project,
                            policy.catalog(root, project), similarity)
        selected = set(body["selected"])
        if any(decisions[r]["exclusion"] for r in selected):
            _invalid()
        expected = receipt(policy, body["inputs"], decisions, selected, similarity)
        if canonical_sha256(value) != canonical_sha256(expected):
            _invalid()
        return {r: decisions[r] for r in selected}
    except (KeyError, TypeError, AttributeError):
        _invalid()


def training_groups(run_dir, storage_root, revisions):
    """Check all input revisions before combining a derivative. Never grants permission."""
    from pathlib import Path
    from .reports import TRAINING_CORPUS_MANIFEST_REL, verify_training_corpus_manifest

    manifest = verify_training_corpus_manifest(Path(run_dir) / TRAINING_CORPUS_MANIFEST_REL,
                                               storage_root)
    if not manifest.partition or isinstance(revisions, str):
        _invalid()
    body = manifest.partition["evidence"]
    selected = set(body["selected"])
    groups = set()
    for rev in revisions:
        if rev not in selected or body["decisions"][rev]["split"] != "train":
            raise ContractError("SPLIT_CONFLICT", "Derivative requires training inputs")
        groups.add(body["decisions"][rev]["group"])
    if not groups:
        _invalid()
    return tuple(sorted(groups))
