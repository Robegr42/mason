"""Canonical, read-only graph projection over exact principle revisions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from mason.contracts.canonical import canonical_sha256

from ..core.fields import require_hash, require_id, require_text
from ..core.models import RelationKind, RelationStatus, Scope


def _record(value: object, record_type: str, fields: set[str]) -> dict[str, object]:
    if type(value) is not dict or set(value) != fields | {"record_type", "schema_version"}:
        raise ValueError(f"invalid {record_type} fields")
    if value["record_type"] != record_type or value["schema_version"] != "1.0":
        raise ValueError(f"unsupported {record_type}")
    return value


def _ids(value: object, name: str) -> tuple[str, ...]:
    if type(value) is not list:
        raise ValueError(f"{name} must be an array")
    result = tuple(value)
    for item in result:
        require_id(item, name)
    if len(result) != len(set(result)):
        raise ValueError(f"duplicate {name}")
    return result


@dataclass(frozen=True, kw_only=True, slots=True)
class GraphSourceRef:
    source_id: str
    source_revision: str
    source_digest_sha256: str
    span_id: str
    span_digest_sha256: str
    schema_version: str = "1.0"
    RECORD_TYPE: ClassVar[str] = "graph_source_ref"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ValueError("unsupported graph source ref")
        for name in ("source_id", "source_revision", "span_id"):
            require_id(getattr(self, name), name)
        for name in ("source_digest_sha256", "span_digest_sha256"):
            require_hash(getattr(self, name), name)

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "source_id": self.source_id, "source_revision": self.source_revision,
                "source_digest_sha256": self.source_digest_sha256,
                "span_id": self.span_id, "span_digest_sha256": self.span_digest_sha256}

    @classmethod
    def from_dict(cls, value: object) -> GraphSourceRef:
        data = _record(value, cls.RECORD_TYPE, {"source_id", "source_revision",
            "source_digest_sha256", "span_id", "span_digest_sha256"})
        return cls(source_id=data["source_id"], source_revision=data["source_revision"],
                   source_digest_sha256=data["source_digest_sha256"], span_id=data["span_id"],
                   span_digest_sha256=data["span_digest_sha256"])  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class GraphNode:
    principle_id: str
    revision_id: str
    revision_digest_sha256: str
    parent_revision_id: str | None
    scope: Scope
    conditions: tuple[str, ...]
    exceptions: tuple[str, ...]
    source_refs: tuple[GraphSourceRef, ...]
    current: bool
    review_status: str
    schema_version: str = "1.0"
    RECORD_TYPE: ClassVar[str] = "graph_node"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or type(self.current) is not bool:
            raise ValueError("invalid graph node version or current flag")
        for name in ("principle_id", "revision_id"):
            require_id(getattr(self, name), name)
        require_hash(self.revision_digest_sha256, "revision_digest_sha256")
        if self.parent_revision_id is not None:
            require_id(self.parent_revision_id, "parent_revision_id")
        if not isinstance(self.scope, Scope):
            raise ValueError("scope must be Scope")
        for name in ("conditions", "exceptions"):
            values = getattr(self, name)
            if type(values) is not tuple:
                raise ValueError(f"{name} must be tuple")
            for item in values:
                require_text(item, name)
        if type(self.source_refs) is not tuple or any(not isinstance(item, GraphSourceRef) for item in self.source_refs):
            raise ValueError("invalid source_refs")
        if len({item.span_id for item in self.source_refs}) != len(self.source_refs):
            raise ValueError("duplicate source ref span")
        require_text(self.review_status, "review_status")

    @property
    def source_ids(self) -> tuple[str, ...]:
        return tuple(sorted({item.source_id for item in self.source_refs}))

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "principle_id": self.principle_id, "revision_id": self.revision_id,
                "revision_digest_sha256": self.revision_digest_sha256,
                "parent_revision_id": self.parent_revision_id, "scope": self.scope.to_dict(),
                "conditions": list(self.conditions), "exceptions": list(self.exceptions),
                "source_refs": [item.to_dict() for item in self.source_refs], "current": self.current,
                "review_status": self.review_status}

    @classmethod
    def from_dict(cls, value: object) -> GraphNode:
        data = _record(value, cls.RECORD_TYPE, {"principle_id", "revision_id", "revision_digest_sha256",
                "parent_revision_id", "scope", "conditions", "exceptions", "source_refs", "current", "review_status"})
        for name in ("conditions", "exceptions"):
            if type(data[name]) is not list:
                raise ValueError(f"{name} must be an array")
        if type(data["source_refs"]) is not list:
            raise ValueError("source_refs must be an array")
        return cls(principle_id=data["principle_id"], revision_id=data["revision_id"],
                   revision_digest_sha256=data["revision_digest_sha256"],
                   parent_revision_id=data["parent_revision_id"], scope=Scope.from_dict(data["scope"]),
                   conditions=tuple(data["conditions"]), exceptions=tuple(data["exceptions"]),
                   source_refs=tuple(GraphSourceRef.from_dict(item) for item in data["source_refs"]),
                   current=data["current"],
                   review_status=data["review_status"])  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class GraphEdge:
    relation_id: str
    relation_digest_sha256: str
    from_revision_id: str
    to_revision_id: str
    kind: RelationKind
    status: RelationStatus
    scope: Scope | None
    condition: str | None
    current: bool
    authority_verified: bool
    schema_version: str = "1.0"
    RECORD_TYPE: ClassVar[str] = "graph_edge"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or type(self.current) is not bool or type(self.authority_verified) is not bool:
            raise ValueError("invalid graph edge flags")
        for name in ("relation_id", "from_revision_id", "to_revision_id"):
            require_id(getattr(self, name), name)
        require_hash(self.relation_digest_sha256, "relation_digest_sha256")
        if not isinstance(self.kind, RelationKind) or not isinstance(self.status, RelationStatus):
            raise ValueError("invalid graph edge kind or status")
        if self.scope is not None and not isinstance(self.scope, Scope):
            raise ValueError("invalid graph edge scope")
        if self.condition is not None:
            require_text(self.condition, "condition")

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "relation_id": self.relation_id, "relation_digest_sha256": self.relation_digest_sha256,
                "from_revision_id": self.from_revision_id, "to_revision_id": self.to_revision_id,
                "kind": self.kind.value, "status": self.status.value,
                "scope": self.scope.to_dict() if self.scope else None, "condition": self.condition,
                "current": self.current, "authority_verified": self.authority_verified}

    @classmethod
    def from_dict(cls, value: object) -> GraphEdge:
        data = _record(value, cls.RECORD_TYPE, {"relation_id", "relation_digest_sha256",
                "from_revision_id", "to_revision_id", "kind", "status", "scope", "condition",
                "current", "authority_verified"})
        return cls(relation_id=data["relation_id"], relation_digest_sha256=data["relation_digest_sha256"],
                   from_revision_id=data["from_revision_id"], to_revision_id=data["to_revision_id"],
                   kind=RelationKind(data["kind"]), status=RelationStatus(data["status"]),
                   scope=None if data["scope"] is None else Scope.from_dict(data["scope"]),
                   condition=data["condition"], current=data["current"],
                   authority_verified=data["authority_verified"])  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class GraphIssue:
    code: str
    revision_ids: tuple[str, ...] = ()
    relation_ids: tuple[str, ...] = ()
    schema_version: str = "1.0"
    RECORD_TYPE: ClassVar[str] = "graph_issue"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0":
            raise ValueError("unsupported graph issue")
        require_text(self.code, "code")
        if type(self.revision_ids) is not tuple or type(self.relation_ids) is not tuple:
            raise ValueError("issue references must be tuples")
        for item in self.revision_ids + self.relation_ids:
            require_id(item, "issue reference")

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "code": self.code, "revision_ids": list(self.revision_ids),
                "relation_ids": list(self.relation_ids)}

    @classmethod
    def from_dict(cls, value: object) -> GraphIssue:
        data = _record(value, cls.RECORD_TYPE, {"code", "revision_ids", "relation_ids"})
        return cls(code=data["code"], revision_ids=_ids(data["revision_ids"], "revision_ids"),
                   relation_ids=_ids(data["relation_ids"], "relation_ids"))  # type: ignore[arg-type]


@dataclass(frozen=True, kw_only=True, slots=True)
class GraphSnapshot:
    project_id: str
    project_state_digest_sha256: str
    nodes: tuple[GraphNode, ...]
    edges: tuple[GraphEdge, ...]
    issues: tuple[GraphIssue, ...]
    algorithm_version: str = "1.0"
    schema_version: str = "1.0"
    RECORD_TYPE: ClassVar[str] = "constitution_graph"

    def __post_init__(self) -> None:
        if self.schema_version != "1.0" or self.algorithm_version != "1.0":
            raise ValueError("unsupported graph version")
        require_id(self.project_id, "project_id")
        require_hash(self.project_state_digest_sha256, "project_state_digest_sha256")
        for name, cls, key in (("nodes", GraphNode, "revision_id"), ("edges", GraphEdge, "relation_id")):
            values = getattr(self, name)
            if type(values) is not tuple or any(not isinstance(item, cls) for item in values):
                raise ValueError(f"invalid {name}")
            ids = [getattr(item, key) for item in values]
            if ids != sorted(set(ids)):
                raise ValueError(f"{name} must have unique sorted IDs")
        if type(self.issues) is not tuple or any(not isinstance(item, GraphIssue) for item in self.issues):
            raise ValueError("invalid issues")
        node_ids = {item.revision_id for item in self.nodes}
        for edge in self.edges:
            if edge.from_revision_id not in node_ids or edge.to_revision_id not in node_ids:
                raise ValueError("graph edge has missing endpoint")

    def to_dict(self) -> dict[str, object]:
        return {"record_type": self.RECORD_TYPE, "schema_version": self.schema_version,
                "algorithm_version": self.algorithm_version, "project_id": self.project_id,
                "project_state_digest_sha256": self.project_state_digest_sha256,
                "nodes": [item.to_dict() for item in self.nodes],
                "edges": [item.to_dict() for item in self.edges],
                "issues": [item.to_dict() for item in self.issues]}

    @property
    def digest_sha256(self) -> str:
        return canonical_sha256(self.to_dict())

    @classmethod
    def from_dict(cls, value: object) -> GraphSnapshot:
        data = _record(value, cls.RECORD_TYPE, {"algorithm_version", "project_id",
                "project_state_digest_sha256", "nodes", "edges", "issues"})
        for name in ("nodes", "edges", "issues"):
            if type(data[name]) is not list:
                raise ValueError(f"{name} must be an array")
        return cls(project_id=data["project_id"], project_state_digest_sha256=data["project_state_digest_sha256"],
                   algorithm_version=data["algorithm_version"],
                   nodes=tuple(GraphNode.from_dict(item) for item in data["nodes"]),
                   edges=tuple(GraphEdge.from_dict(item) for item in data["edges"]),
                   issues=tuple(GraphIssue.from_dict(item) for item in data["issues"]))  # type: ignore[arg-type]
