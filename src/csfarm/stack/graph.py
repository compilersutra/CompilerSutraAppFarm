# SPDX-License-Identifier: Apache-2.0
"""Dependency DAG: construction, cycle detection, deterministic topological order."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field

from csfarm.stack.manifest import DependencyNode, StackManifest


class GraphError(ValueError):
    """Invalid dependency graph (missing node, cycle, …)."""


@dataclass(frozen=True)
class GraphNode:
    name: str
    version: str
    role: str = "target_lib"
    catalog_ref: str | None = None
    verified: bool = True


@dataclass
class DependencyGraph:
    """
    Directed acyclic graph of stack dependencies.

    Edge ``A → B`` means *A depends on B* (B must be built before A).
    Topological build order therefore lists prerequisites first.
    """

    nodes: dict[str, GraphNode] = field(default_factory=dict)
    # depends_on[name] = set of prerequisite names
    depends_on: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    application: str | None = None
    application_depends_on: set[str] = field(default_factory=set)

    def add_node(self, node: GraphNode) -> None:
        existing = self.nodes.get(node.name)
        if existing is not None and existing != node:
            raise GraphError(
                f"Duplicate dependency {node.name!r} with conflicting metadata "
                f"({existing} vs {node})"
            )
        self.nodes[node.name] = node
        self.depends_on.setdefault(node.name, set())

    def add_edge(self, dependent: str, prerequisite: str) -> None:
        """Record that ``dependent`` requires ``prerequisite`` to build first."""
        if dependent not in self.nodes:
            raise GraphError(f"Unknown dependent node {dependent!r}")
        if prerequisite not in self.nodes:
            raise GraphError(
                f"Missing dependency {prerequisite!r} (referenced by {dependent!r})"
            )
        self.depends_on[dependent].add(prerequisite)

    def edges(self) -> list[tuple[str, str]]:
        """Return (dependent, prerequisite) pairs, sorted for stability."""
        out: list[tuple[str, str]] = []
        for dep, prereqs in sorted(self.depends_on.items(), key=lambda x: x[0].casefold()):
            for p in sorted(prereqs, key=str.casefold):
                out.append((dep, p))
        return out

    def topological_order(self) -> list[str]:
        """
        Kahn's algorithm with deterministic tie-break (casefold lexicographic).

        Returns dependency names only (not the application). Host tools and
        target libs share the same order; callers filter by role if needed.
        """
        indegree: dict[str, int] = {n: 0 for n in self.nodes}
        # dependents[prereq] = nodes that need prereq
        dependents: dict[str, set[str]] = defaultdict(set)
        for dep, prereqs in self.depends_on.items():
            for p in prereqs:
                if p not in self.nodes:
                    raise GraphError(f"Missing dependency {p!r} (referenced by {dep!r})")
                indegree[dep] += 1
                dependents[p].add(dep)

        ready = deque(sorted((n for n, d in indegree.items() if d == 0), key=str.casefold))
        order: list[str] = []
        while ready:
            node = ready.popleft()
            order.append(node)
            for child in sorted(dependents.get(node, ()), key=str.casefold):
                indegree[child] -= 1
                if indegree[child] == 0:
                    # insert in sorted position to keep lexicographic among newly ready
                    ready.append(child)
                    ready = deque(sorted(ready, key=str.casefold))

        if len(order) != len(self.nodes):
            leftover = sorted((n for n, d in indegree.items() if d > 0), key=str.casefold)
            cycle_hint = _cycle_hint(self.depends_on, set(leftover))
            raise GraphError(
                f"Circular dependency involving: {', '.join(leftover)}"
                + (f" (cycle: {' → '.join(cycle_hint)})" if cycle_hint else "")
            )
        return order

    def build_plan(self) -> list[str]:
        """Dependency topo order, then application name (short) if set."""
        order = self.topological_order()
        if self.application:
            short = self.application.split("/")[-1]
            return [*order, short]
        return order


def _cycle_hint(depends_on: dict[str, set[str]], leftover: set[str]) -> list[str]:
    """Best-effort cycle path among leftover nodes for error messages."""
    if not leftover:
        return []
    start = sorted(leftover, key=str.casefold)[0]
    path = [start]
    seen = {start}
    cur = start
    for _ in range(len(leftover) + 1):
        nxts = sorted((depends_on.get(cur, set()) & leftover), key=str.casefold)
        if not nxts:
            break
        nxt = nxts[0]
        path.append(nxt)
        if nxt in seen:
            # trim to cycle
            i = path.index(nxt)
            return path[i:]
        seen.add(nxt)
        cur = nxt
    return path


def build_graph(manifest: StackManifest) -> DependencyGraph:
    """Construct a DependencyGraph from a validated StackManifest."""
    g = DependencyGraph(application=manifest.application)
    for dep in manifest.dependencies:
        g.add_node(_node_from_dep(dep))
    for dep in manifest.dependencies:
        for prereq in dep.dependencies:
            g.add_edge(dep.name, prereq)
    for name in manifest.application_dependencies:
        if name not in g.nodes:
            raise GraphError(
                f"Missing dependency {name!r} "
                f"(listed in application_dependencies for {manifest.application})"
            )
        g.application_depends_on.add(name)
    return g


def _node_from_dep(dep: DependencyNode) -> GraphNode:
    return GraphNode(
        name=dep.name,
        version=dep.version,
        role=dep.role,
        catalog_ref=dep.catalog_ref,
        verified=dep.verified,
    )


def declared_nodes(manifest: StackManifest) -> list[str]:
    """Return dependency names in manifest declaration order."""
    return [d.name for d in manifest.dependencies]


def declared_edges(manifest: StackManifest) -> list[tuple[str, str]]:
    """(dependent, prerequisite) edges including app → direct deps."""
    edges: list[tuple[str, str]] = []
    for dep in manifest.dependencies:
        for child in dep.dependencies:
            edges.append((dep.name, child))
    app_short = manifest.application.split("/")[-1]
    for name in manifest.application_dependencies:
        edges.append((app_short, name))
    return edges
