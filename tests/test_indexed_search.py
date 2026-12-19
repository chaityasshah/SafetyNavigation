from types import SimpleNamespace

import networkx as nx
import pytest

from safetynavigation.indexed_search import IndexedSearch, IndexedTopology


@pytest.mark.parametrize("reverse", [False, True])
def test_indexed_search_preserves_weighted_astar_ties(reverse):
    graph = nx.DiGraph()
    tokens = ["west", "east"] if reverse else ["east", "west"]
    for token in tokens:
        graph.add_node(token, use=SimpleNamespace(segment_id=token))
        graph.add_edge("start", token, length=2.0)
        graph.add_edge(token, "junction", length=0.0)
    graph.add_edge("junction", "end", length=1.0)

    def heuristic(node, _target):
        return {"start": 3, "east": 1, "west": 1, "junction": 1, "end": 0}[node]

    topology = IndexedTopology(graph)
    indexed = IndexedSearch(topology, "start", "end", heuristic)
    for penalties in ({}, {"east": 0.5}, {"west": 0.5}, {}):

        def weight(_u, v, edge):
            return edge["length"] * (1 + penalties.get(v, 0))

        expected = nx.astar_path(graph, "start", "end", heuristic=heuristic, weight=weight)
        assert indexed.path(lambda i: 1 + penalties.get(topology.nodes[i], 0)) == expected
