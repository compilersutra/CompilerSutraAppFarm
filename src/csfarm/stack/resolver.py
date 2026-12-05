# SPDX-License-Identifier: Apache-2.0
"""Resolve a stack manifest into a deterministic dependency build order."""

from __future__ import annotations

from dataclasses import dataclass

from csfarm.stack.graph import DependencyGraph, GraphError, GraphNode, build_graph
from csfarm.stack.manifest import StackManifest


class ResolverError(GraphError):
    """Cycle, missing node, or version conflict while resolving a stack."""


@dataclass(frozen=True)
class ResolvedStack:
    """Resolved closure ready for scheduling (PR3+)."""

    graph: DependencyGraph
    build_order: list[str]
    """Dependency names only, prerequisites first."""
    application: str
    application_version: str
    host_tools: tuple[str, ...]
    target_libs: tuple[str, ...]

    @property
    def full_plan(self) -> list[str]:
        """Dependencies then application short name."""
        return self.graph.build_plan()


def resolve_stack(manifest: StackManifest) -> ResolvedStack:
    """
    Convert a manifest into a DAG and deterministic topological build order.

    Raises ResolverError on missing dependencies or cycles.
    """
    try:
        graph = build_graph(manifest)
        order = graph.topological_order()
    except GraphError as exc:
        raise ResolverError(str(exc)) from exc

    host_tools = tuple(n for n in order if graph.nodes[n].role == "host_tool")
    target_libs = tuple(n for n in order if graph.nodes[n].role == "target_lib")
    return ResolvedStack(
        graph=graph,
        build_order=order,
        application=manifest.application,
        application_version=manifest.version,
        host_tools=host_tools,
        target_libs=target_libs,
    )


def resolve_build_order(manifest: StackManifest) -> list[str]:
    """Return dependency build order (prerequisites first)."""
    return list(resolve_stack(manifest).build_order)


def resolve_from_nodes(
    *,
    application: str,
    dependencies: list[GraphNode],
    edges: list[tuple[str, str]],
    application_dependencies: list[str] | None = None,
) -> ResolvedStack:
    """
    Low-level resolver for synthetic graphs in tests.

    ``edges`` are (dependent, prerequisite) pairs.
    """
    graph = DependencyGraph(application=application)
    for node in dependencies:
        graph.add_node(node)
    for dependent, prereq in edges:
        try:
            graph.add_edge(dependent, prereq)
        except GraphError as exc:
            raise ResolverError(str(exc)) from exc
    for name in application_dependencies or []:
        if name not in graph.nodes:
            raise ResolverError(
                f"Missing dependency {name!r} (listed in application_dependencies)"
            )
        graph.application_depends_on.add(name)
    try:
        order = graph.topological_order()
    except GraphError as exc:
        raise ResolverError(str(exc)) from exc
    host_tools = tuple(n for n in order if graph.nodes[n].role == "host_tool")
    target_libs = tuple(n for n in order if graph.nodes[n].role == "target_lib")
    return ResolvedStack(
        graph=graph,
        build_order=order,
        application=application,
        application_version="",
        host_tools=host_tools,
        target_libs=target_libs,
    )
