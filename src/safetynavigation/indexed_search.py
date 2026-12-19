"""Indexed A* for the ordered, non-negative walking traversal graph."""

from heapq import heappop, heappush
from itertools import count
from math import inf

from networkx import NetworkXNoPath


class IndexedTopology:
    """Record graph insertion order once, including zero-cost traversal exits."""

    def __init__(self, graph):
        self.nodes = tuple(graph)
        self.indices = {node: index for index, node in enumerate(self.nodes)}
        self.uses = tuple(graph.nodes[node].get("use") for node in self.nodes)
        self.adjacency = tuple(
            tuple(
                (self.indices[neighbor], edge["length"]) for neighbor, edge in graph[node].items()
            )
            for node in self.nodes
        )


class IndexedSearch:
    """Request-local heuristic cache shared by the distinct weighted searches."""

    def __init__(self, topology, start, end, heuristic):
        self.topology = topology
        self.start = topology.indices[start]
        self.end = topology.indices[end]
        self.heuristic = heuristic
        self.estimates = [None] * len(topology.nodes)

    def path(self, multiplier):
        topology = self.topology
        end = self.end
        estimates = self.estimates
        costs = [inf] * len(topology.nodes)
        parents = [-2] * len(topology.nodes)
        order = count()
        queue = [(0, next(order), self.start, 0, -1)]

        while queue:
            _, _, node, distance, parent = heappop(queue)
            if node == end:
                path = [topology.nodes[node]]
                while parent != -1:
                    path.append(topology.nodes[parent])
                    parent = parents[parent]
                return path[::-1]

            # Match NetworkX A* ordering, including the source's unset cost and
            # first-discovered tie winner. Some expanded arcs have zero length.
            if parents[node] == -1 or (parents[node] != -2 and costs[node] < distance):
                continue
            parents[node] = parent

            for neighbor, length in topology.adjacency[node]:
                candidate = distance + (length * multiplier(neighbor) if length else length)
                if costs[neighbor] <= candidate:
                    continue
                estimate = estimates[neighbor]
                if estimate is None:
                    estimate = self.heuristic(topology.nodes[neighbor], topology.nodes[end])
                    estimates[neighbor] = estimate
                costs[neighbor] = candidate
                heappush(queue, (candidate + estimate, next(order), neighbor, candidate, node))

        raise NetworkXNoPath
