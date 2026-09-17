"""Knowledge Graph Service (P2-T15, ARCHITECTURE.md §3.11, Enhancement 6).

Pipeline: knowledge items → injected LLM NER (entities) → injected
relation extractor (edges) → NetworkX graph (degree, betweenness-style
centrality, connected-component clusters) → §3.11 ``GraphResponse``
shape that serializes to D3-compatible JSON.

``POST /graph/regenerate`` is Tier 1 per §5 (CPU-intensive rebuild);
this module is the pure rebuild engine the endpoint wraps.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import networkx as nx

__all__ = [
    "EntityMention",
    "ExtractedEntity",
    "ExtractedRelation",
    "GraphBuildError",
    "GraphCluster",
    "GraphEdge",
    "GraphNode",
    "GraphService",
    "KnowledgeGraph",
    "KnowledgeItem",
    "build_graph",
    "compute_clusters",
]


class GraphBuildError(RuntimeError):
    """The knowledge graph could not be built from the corpus."""


@dataclass(frozen=True, slots=True)
class KnowledgeItem:
    """Minimal item surface the graph engine needs from the KB."""

    id: uuid.UUID
    title: str
    body: str
    domain: str = "general"


@dataclass(frozen=True, slots=True)
class ExtractedEntity:
    name: str
    entity_type: str


@dataclass(frozen=True, slots=True)
class ExtractedRelation:
    subject: str
    relation: str
    obj: str
    weight: float = 1.0


@dataclass(frozen=True, slots=True)
class EntityMention:
    item_id: uuid.UUID
    count: int


@dataclass(slots=True)
class GraphNode:
    id: uuid.UUID
    label: str
    type: str
    degree: int = 0
    centrality: float = 0.0
    mentions: list[EntityMention] = field(default_factory=list)

    @property
    def linked_items_count(self) -> int:
        return len({m.item_id for m in self.mentions})

    @property
    def source_item_ids(self) -> list[uuid.UUID]:
        return [m.item_id for m in self.mentions]


@dataclass(slots=True)
class GraphEdge:
    source: uuid.UUID
    target: uuid.UUID
    rel_type: str
    weight: float = 1.0


@dataclass(slots=True)
class GraphCluster:
    id: int
    node_ids: list[uuid.UUID] = field(default_factory=list)


@dataclass(slots=True)
class KnowledgeGraph:
    """In-memory graph with §3.11 response semantics."""

    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    clusters: list[GraphCluster] = field(default_factory=list)

    def to_d3_json(self) -> dict[str, Any]:
        """D3 force-layout-compatible payload (nodes/edges/clusters)."""
        cluster_of: dict[uuid.UUID, int] = {}
        for cluster in self.clusters:
            for nid in cluster.node_ids:
                cluster_of[nid] = cluster.id
        return {
            "nodes": [
                {
                    "id": str(n.id),
                    "label": n.label,
                    "type": n.type,
                    "centrality": round(n.centrality, 6),
                    "degree": n.degree,
                    "linked_items_count": n.linked_items_count,
                    "cluster": cluster_of.get(n.id, -1),
                }
                for n in self.nodes
            ],
            "edges": [
                {
                    "source": str(e.source),
                    "target": str(e.target),
                    "rel_type": e.rel_type,
                    "weight": e.weight,
                }
                for e in self.edges
            ],
            "clusters": [
                {"id": c.id, "node_ids": [str(x) for x in c.node_ids]}
                for c in self.clusters
            ],
        }

    def filter_from(self, root_label: str, *, depth: int = 2) -> KnowledgeGraph:
        """BFS-pruned subgraph around ``root_label`` (endpoint ``depth`` param)."""
        label_to_node = {n.label: n for n in self.nodes}
        root = label_to_node.get(root_label)
        if root is None:
            return KnowledgeGraph()
        adjacency: dict[uuid.UUID, set[uuid.UUID]] = {}
        for edge in self.edges:
            adjacency.setdefault(edge.source, set()).add(edge.target)
            adjacency.setdefault(edge.target, set()).add(edge.source)
        visited: dict[uuid.UUID, int] = {root.id: 0}
        frontier = [root.id]
        while frontier:
            nxt: list[uuid.UUID] = []
            for nid in frontier:
                d = visited[nid]
                if d >= depth:
                    continue
                for nb in adjacency.get(nid, ()):
                    if nb not in visited:
                        visited[nb] = d + 1
                        nxt.append(nb)
            frontier = nxt
        keep = set(visited)
        nodes = [n for n in self.nodes if n.id in keep]
        edges = [
            e for e in self.edges if e.source in keep and e.target in keep
        ]
        return _finalize(nodes, edges)


NerFn = Callable[[str], list[ExtractedEntity]]
RelationFn = Callable[[str, list[ExtractedEntity]], list[ExtractedRelation]]


def compute_clusters(
    node_ids: list[uuid.UUID],
    edges: list[GraphEdge],
) -> list[GraphCluster]:
    """Connected components over the undirected projection."""
    graph = nx.Graph()
    graph.add_nodes_from(node_ids)
    graph.add_edges_from((e.source, e.target) for e in edges)
    clusters: list[GraphCluster] = []
    for i, component in enumerate(
        sorted(nx.connected_components(graph), key=lambda c: -len(c))
    ):
        clusters.append(
            GraphCluster(id=i, node_ids=sorted(component, key=str))
        )
    return clusters


def _finalize(
    nodes: list[GraphNode], edges: list[GraphEdge]
) -> KnowledgeGraph:
    """Compute degree/centrality/clusters and return the final graph."""
    nx_graph = nx.Graph()
    nx_graph.add_nodes_from(n.id for n in nodes)
    nx_graph.add_edges_from((e.source, e.target) for e in edges)

    by_id = {n.id: n for n in nodes}
    for nid in nx_graph.nodes:
        by_id[nid].degree = nx_graph.degree(nid)

    if nodes:
        centrality = nx.degree_centrality(nx_graph)
        for nid, value in centrality.items():
            by_id[nid].centrality = value

    clusters = compute_clusters([n.id for n in nodes], edges)
    return KnowledgeGraph(nodes=nodes, edges=edges, clusters=clusters)


def build_graph(
    *,
    items: Iterable[KnowledgeItem],
    ner_fn: NerFn,
    relation_fn: RelationFn,
) -> KnowledgeGraph:
    """Convenience one-shot pipeline (service-free use)."""
    return GraphService(ner_fn=ner_fn, relation_fn=relation_fn).build(list(items))


class GraphService:
    """Entity/relation extraction + NetworkX analytics over KB items."""

    def __init__(self, *, ner_fn: NerFn, relation_fn: RelationFn) -> None:
        self._ner_fn = ner_fn
        self._relation_fn = relation_fn

    def build(self, items: list[KnowledgeItem]) -> KnowledgeGraph:
        if not items:
            raise GraphBuildError("corpus is empty; nothing to graph")

        # ── entity pass (dedup by casefolded name) ───────────────────
        name_key: dict[str, str] = {}  # casefold -> canonical display name
        node_of: dict[str, GraphNode] = {}
        for item in items:
            try:
                entities = self._ner_fn(f"{item.title}\n{item.body}")
            except Exception as exc:
                raise GraphBuildError(f"NER backend failed: {exc}") from exc
            for entity in entities:
                key = entity.name.casefold()
                if key not in name_key:
                    name_key[key] = entity.name
                    node_of[key] = GraphNode(
                        id=uuid.uuid4(), label=entity.name, type=entity.entity_type
                    )
                node_of[key].mentions.append(EntityMention(item_id=item.id, count=1))

        # ── relation pass (dedup, max-weight merge, drop bad edges) ──
        label_to_node = {n.label: n for n in node_of.values()}
        edge_map: dict[tuple[uuid.UUID, uuid.UUID, str], GraphEdge] = {}
        relations: list[ExtractedRelation] = []
        for item in items:
            entities = [
                ExtractedEntity(name=n.label, entity_type=n.type)
                for n in node_of.values()
            ]
            relations.extend(self._relation_fn(f"{item.title}\n{item.body}", entities))
        for rel in relations:
            subject = label_to_node.get(rel.subject)
            target = label_to_node.get(rel.obj)
            if subject is None or target is None or subject.id == target.id:
                continue  # unknown entity or self-loop → dropped
            weight = max(0.0, min(1.0, rel.weight))
            edge_key = (subject.id, target.id, rel.relation)
            existing = edge_map.get(edge_key)
            if existing is None or weight > existing.weight:
                edge_map[edge_key] = GraphEdge(
                    source=subject.id,
                    target=target.id,
                    rel_type=rel.relation,
                    weight=weight,
                )

        nodes = list(node_of.values())
        edges = list(edge_map.values())
        return _finalize(nodes, edges)
