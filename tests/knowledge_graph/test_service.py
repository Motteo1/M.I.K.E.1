"""Knowledge Graph Service tests (P2-T15, ARCHITECTURE.md §3.11, Enhancement 6).

Acceptance: "Sample 20-KB dataset → coherent graph; node degree correct".
Entity extraction (NER) and relationship inference are LLM-backed via an
injected callable — tests use deterministic fake extractors, never a real
model.  Centrality/degree/clustering run on NetworkX.  The JSON export is
D3-compatible (nodes/edges/clusters per §3.11 ``GraphResponse``).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from services.knowledge_graph.service import (
    EntityMention,
    ExtractedEntity,
    ExtractedRelation,
    GraphBuildError,
    GraphService,
    KnowledgeItem,
    build_graph,
)


def _item(title: str, body: str, *, kb_id: uuid.UUID | None = None) -> KnowledgeItem:
    return KnowledgeItem(
        id=kb_id or uuid.uuid4(),
        title=title,
        body=body,
        domain="notes",
    )


def _fake_ner(output: list[tuple[str, str]]) -> Any:
    """Deterministic fake LLM NER returning (name, type) pairs."""

    def ner(text: str) -> list[ExtractedEntity]:
        _ = text
        return [ExtractedEntity(name=n, entity_type=t) for n, t in output]

    return ner


def _fake_rez(output: list[tuple[str, str, str, float]]) -> Any:
    """Deterministic fake relation extractor: (subject, relation, object, weight)."""

    def rez(text: str, entities: list[ExtractedEntity]) -> list[ExtractedRelation]:
        _ = text
        names = {e.name for e in entities}
        out = []
        for s, r, o, w in output:
            if s in names and o in names:
                out.append(ExtractedRelation(subject=s, relation=r, obj=o, weight=w))
        return out

    return rez


class TestEntityExtraction:
    def test_entities_deduped_across_items(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("PostgreSQL", "technology")]),
            relation_fn=_fake_rez([]),
        )
        items = [
            _item("DB notes", "PostgreSQL is used here."),
            _item("More notes", "PostgreSQL again."),
        ]
        graph = svc.build(items)
        names = [n.label for n in graph.nodes]
        assert names.count("PostgreSQL") == 1

    def test_entities_carry_source_items(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("Mike", "project")]),
            relation_fn=_fake_rez([]),
        )
        a, b = _item("a", "x"), _item("b", "y")
        graph = svc.build([a, b])
        node = next(n for n in graph.nodes if n.label == "Mike")
        assert set(node.source_item_ids) == {a.id, b.id}

    def test_no_entities_yields_empty_graph(self) -> None:
        svc = GraphService(ner_fn=_fake_ner([]), relation_fn=_fake_rez([]))
        graph = svc.build([_item("empty", "nothing here")])
        assert graph.nodes == []
        assert graph.edges == []

    def test_empty_corpus_raises(self) -> None:
        svc = GraphService(ner_fn=_fake_ner([]), relation_fn=_fake_rez([]))
        with pytest.raises(GraphBuildError):
            svc.build([])

    def test_ner_fn_failure_raises_build_error(self) -> None:
        def broken(text: str) -> list[ExtractedEntity]:
            raise RuntimeError("ollama down")

        svc = GraphService(ner_fn=broken, relation_fn=_fake_rez([]))
        with pytest.raises(GraphBuildError):
            svc.build([_item("a", "b")])


class TestRelationshipInference:
    def test_simple_edge_created(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("Mike", "project"), ("PostgreSQL", "technology")]),
            relation_fn=_fake_rez([("Mike", "uses", "PostgreSQL", 1.0)]),
        )
        graph = svc.build([_item("a", "Mike uses PostgreSQL")])
        assert len(graph.edges) == 1
        edge = graph.edges[0]
        assert edge.rel_type == "uses"
        assert edge.weight == 1.0

    def test_edges_deduped_with_max_weight(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("Mike", "project"), ("Ollama", "technology")]),
            relation_fn=_fake_rez(
                [("Mike", "uses", "Ollama", 0.5), ("Mike", "uses", "Ollama", 0.9)]
            ),
        )
        graph = svc.build([_item("a", "x"), _item("b", "y")])
        assert len(graph.edges) == 1
        assert graph.edges[0].weight == 0.9

    def test_relation_to_unknown_entity_dropped(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("Mike", "project")]),
            relation_fn=_fake_rez([("Mike", "uses", "Ghost", 1.0)]),
        )
        graph = svc.build([_item("a", "x")])
        assert graph.edges == []

    def test_self_loops_dropped(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("Mike", "project")]),
            relation_fn=_fake_rez([("Mike", "related_to", "Mike", 1.0)]),
        )
        graph = svc.build([_item("a", "x")])
        assert graph.edges == []


class TestDegreeAndCentrality:
    def test_node_degree_correct(self) -> None:
        # star: hub connected to 3 spokes
        svc = GraphService(
            ner_fn=_fake_ner(
                [("Hub", "concept"), ("S1", "concept"), ("S2", "concept"), ("S3", "concept")]
            ),
            relation_fn=_fake_rez(
                [
                    ("Hub", "rel", "S1", 1.0),
                    ("Hub", "rel", "S2", 1.0),
                    ("Hub", "rel", "S3", 1.0),
                ]
            ),
        )
        graph = svc.build([_item("a", "x")])
        hub = next(n for n in graph.nodes if n.label == "Hub")
        s1 = next(n for n in graph.nodes if n.label == "S1")
        assert hub.degree == 3
        assert s1.degree == 1

    def test_centrality_ranking_hub_first(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner(
                [("Hub", "concept"), ("S1", "concept"), ("S2", "concept")]
            ),
            relation_fn=_fake_rez(
                [("Hub", "rel", "S1", 1.0), ("Hub", "rel", "S2", 1.0)]
            ),
        )
        graph = svc.build([_item("a", "x")])
        hub = next(n for n in graph.nodes if n.label == "Hub")
        s1 = next(n for n in graph.nodes if n.label == "S1")
        assert hub.centrality > s1.centrality

    def test_centrality_normalized_0_to_1(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("A", "c"), ("B", "c")]),
            relation_fn=_fake_rez([("A", "r", "B", 1.0)]),
        )
        graph = svc.build([_item("a", "x")])
        for node in graph.nodes:
            assert 0.0 <= node.centrality <= 1.0


class TestClusters:
    def test_two_disconnected_pairs_form_two_clusters(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("A", "c"), ("B", "c"), ("C", "c"), ("D", "c")]),
            relation_fn=_fake_rez(
                [("A", "r", "B", 1.0), ("C", "r", "D", 1.0)]
            ),
        )
        graph = svc.build([_item("a", "x")])
        assert len(graph.clusters) == 2

    def test_fully_connected_single_cluster(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("A", "c"), ("B", "c"), ("C", "c")]),
            relation_fn=_fake_rez(
                [("A", "r", "B", 1.0), ("B", "r", "C", 1.0)]
            ),
        )
        graph = svc.build([_item("a", "x")])
        assert len(graph.clusters) == 1

    def test_isolated_nodes_own_cluster(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("Lone", "c")]),
            relation_fn=_fake_rez([]),
        )
        graph = svc.build([_item("a", "x")])
        assert len(graph.clusters) == 1
        assert graph.clusters[0].node_ids == [graph.nodes[0].id]


class TestD3Json:
    def test_graph_response_shape(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("A", "tech"), ("B", "tech")]),
            relation_fn=_fake_rez([("A", "uses", "B", 1.0)]),
        )
        graph = svc.build([_item("a", "x")])
        payload = graph.to_d3_json()
        assert set(payload.keys()) == {"nodes", "edges", "clusters"}
        assert payload["nodes"][0]["label"] == "A"
        assert payload["edges"][0]["rel_type"] == "uses"

    def test_d3_edges_reference_node_ids(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("A", "tech"), ("B", "tech")]),
            relation_fn=_fake_rez([("A", "uses", "B", 1.0)]),
        )
        graph = svc.build([_item("a", "x")])
        payload = graph.to_d3_json()
        node_ids = {n["id"] for n in payload["nodes"]}
        for edge in payload["edges"]:
            assert edge["source"] in node_ids
            assert edge["target"] in node_ids

    def test_d3_node_fields_per_spec(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("A", "tech")]),
            relation_fn=_fake_rez([]),
        )
        graph = svc.build([_item("a", "x")])
        node = graph.to_d3_json()["nodes"][0]
        assert set(node.keys()) == {
            "id",
            "label",
            "type",
            "centrality",
            "degree",
            "linked_items_count",
            "cluster",
        }

    def test_linked_items_count(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("A", "tech")]),
            relation_fn=_fake_rez([]),
        )
        a, b = _item("one", "x"), _item("two", "y")
        graph = svc.build([a, b])
        assert graph.nodes[0].linked_items_count == 2

    def test_json_serializable(self) -> None:
        import json

        svc = GraphService(
            ner_fn=_fake_ner([("A", "tech"), ("B", "tech")]),
            relation_fn=_fake_rez([("A", "uses", "B", 1.0)]),
        )
        graph = svc.build([_item("a", "x")])
        encoded = json.dumps(graph.to_d3_json())
        assert "uses" in encoded


class TestBuildGraphHelper:
    def test_build_graph_convenience(self) -> None:
        graph = build_graph(
            items=[_item("a", "x")],
            ner_fn=_fake_ner([("X", "tool")]),
            relation_fn=_fake_rez([]),
        )
        assert len(graph.nodes) == 1

    def test_depth_filter_prunes(self) -> None:
        svc = GraphService(
            ner_fn=_fake_ner([("A", "c"), ("B", "c"), ("C", "c")]),
            relation_fn=_fake_rez([("A", "r", "B", 1.0), ("B", "r", "C", 1.0)]),
        )
        graph = svc.build([_item("a", "x")])
        pruned = graph.filter_from("A", depth=1)
        labels = {n.label for n in pruned.nodes}
        assert labels == {"A", "B"}


class TestMentionModel:
    def test_mention_records_location(self) -> None:
        mention = EntityMention(item_id=uuid.uuid4(), count=3)
        assert mention.count == 3
