"""Check exact graph iteration and route parity against the approved Stage E implementation."""

import ast
from hashlib import sha256
from subprocess import check_output
from time import perf_counter
from unittest.mock import patch

from evaluate_stage_f import FIXTURE, OUT, load, read, request_for, write

from safetynavigation import routing
from safetynavigation.api.routes import POLICY


def previous_method():
    source = check_output(["git", "show", "41c0928:src/safetynavigation/routing.py"], text=True)
    tree = ast.parse(source)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "WalkingNetwork")
    method = next(
        n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_expanded_graph"
    )
    scope = vars(routing).copy()
    exec(compile(ast.Module(body=[method], type_ignores=[]), "<approved Stage E>", "exec"), scope)
    return scope[method.name]


def graph_signature(graph):
    # Preserve node and ordered adjacency/predecessor entries plus exact edge attributes.
    result = sha256()
    for node, attrs in graph.nodes(data=True):
        content = (node, attrs, tuple(graph[node].items()), tuple(graph.pred[node].items()))
        result.update(repr(content).encode())
    return result.hexdigest()


def benchmark():
    runtime, router, network = load()
    old = previous_method()
    new = routing.WalkingNetwork._expanded_graph
    pair = read(FIXTURE)["pairs"][0]
    query = request_for(runtime, pair["positions"], 30)
    full = tuple(network.snap(p) for p in pair["positions"])
    base = network._route(
        network.expanded_topology,
        routing.nx.dijkstra_path(
            network.expanded_topology, full[0].node, full[1].node, weight="length"
        ),
        full[0],
    )

    def relative_position(edge, fraction):
        line = network.lines[edge.segment_id]
        point = line.interpolate(line.length * fraction)
        return network.unproject(point.x, point.y)

    positions = [relative_position(base.uses[0], 0.33), relative_position(base.uses[-1], 0.69)]
    split = tuple(network.snap(p) for p in positions)
    assert all(isinstance(p.node, str) for p in split)
    same = tuple(network.snap(relative_position(base.uses[0], p)) for p in (0.34, 0.71))
    seg = base.uses[0].segment_id
    limits = {seg: {network.lines[seg].length * 0.61}}
    settings = {
        "no_splits": ((), {}),
        "one_endpoint_split": ((split[0], full[1]), {}),
        "two_endpoint_splits": (split, {}),
        "reversed": (split[::-1], {}),
        "same_edge": (same, {}),
        "explicit_restriction": (split, limits),
    }
    cases = {}
    for label, (snaps, restrictions) in settings.items():
        pair_of_graphs = [
            graph_signature(method(network, snaps, restriction_offsets=restrictions))
            for method in (old, new)
        ]
        assert pair_of_graphs[0] == pair_of_graphs[1], label
        cases[label] = pair_of_graphs[0]

    req = request_for(runtime, positions, 30)
    timings = {"previous_ms": [], "current_ms": []}
    for rotation in range(7):
        options = [("previous_ms", old), ("current_ms", new)]
        if rotation % 2:
            options.reverse()
        measured = []
        for label, method in options:
            with patch.object(routing.WalkingNetwork, "_expanded_graph", method):
                t = perf_counter()
                measure = router.compare(req, POLICY)
                timings[label].append(1000 * (perf_counter() - t))
                measured.append(measure)
        assert measured[0] == measured[1]
    assert router.compare(query, POLICY) == router.compare(query, POLICY)
    return {
        "exact_graph_signatures": cases,
        "partial_distance_m": measured[0].routes[0].distance_m,
        **timings,
    }


if __name__ == "__main__":
    write(OUT / "topology.json", benchmark())
