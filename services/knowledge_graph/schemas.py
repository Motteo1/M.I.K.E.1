"""§3.11 Knowledge Graph (Enhancement 6) API schemas."""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic

from pydantic import BaseModel, Field

__all__ = ["GraphCluster", "GraphEdge", "GraphNode", "GraphResponse"]


class GraphNode(BaseModel):
    id: uuid.UUID
    label: str
    type: str
    centrality: float = Field(ge=0.0, le=1.0)
    linked_items_count: int = Field(ge=0)


class GraphEdge(BaseModel):
    source: uuid.UUID
    target: uuid.UUID
    rel_type: str
    weight: float = Field(ge=0.0, le=1.0)


class GraphCluster(BaseModel):
    id: str
    label: str
    node_ids: list[uuid.UUID] = Field(default_factory=list)


class GraphResponse(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    clusters: list[GraphCluster] = Field(default_factory=list)
