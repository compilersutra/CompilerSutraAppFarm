# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path

import pytest

from csfarm.catalog import Catalog
from csfarm.stack.graph import GraphNode
from csfarm.stack.manifest import (
    ApplicationBuildSpec,
    ClosurePolicySpec,
    DependencyNode,
    StackManifest,
    load_stack_manifest,
    stack_manifest_path,
)
from csfarm.stack.resolver import (
    ResolverError,
    resolve_build_order,
    resolve_from_nodes,
    resolve_stack,
)

ROOT = Path(__file__).resolve().parents[2]


def _node(name: str, *, role: str = "target_lib", version: str = "1") -> GraphNode:
    return GraphNode(name=name, version=version, role=role)


def test_curl_mvp_build_order() -> None:
    catalog = Catalog(ROOT / "apps")
    path = stack_manifest_path(catalog.get("networking/curl"), "8.11.1")
    manifest = load_stack_manifest(path)
    resolved = resolve_stack(manifest)
    assert resolved.build_order == ["zlib", "openssl"]
    assert resolved.full_plan == ["zlib", "openssl", "curl"]
    assert resolved.target_libs == ("zlib", "openssl")
    assert resolved.host_tools == ()


def test_linear_graph() -> None:
    # c → b → a  (c depends on b, b depends on a) ⇒ build a, b, c
    resolved = resolve_from_nodes(
        application="demo/app",
        dependencies=[_node("a"), _node("b"), _node("c")],
        edges=[("b", "a"), ("c", "b")],
        application_dependencies=["c"],
    )
    assert resolved.build_order == ["a", "b", "c"]
    assert resolved.full_plan == ["a", "b", "c", "app"]


def test_diamond_shared_once() -> None:
    # curl → zlib, openssl, libssh2; openssl → zlib; libssh2 → openssl
    resolved = resolve_from_nodes(
        application="networking/curl",
        dependencies=[_node("zlib"), _node("openssl"), _node("libssh2")],
        edges=[("openssl", "zlib"), ("libssh2", "openssl")],
        application_dependencies=["zlib", "openssl", "libssh2"],
    )
    assert resolved.build_order == ["zlib", "openssl", "libssh2"]
    assert resolved.build_order.count("zlib") == 1
    assert resolved.full_plan[-1] == "curl"


def test_circular_dependency_rejected() -> None:
    with pytest.raises(ResolverError, match="Circular"):
        resolve_from_nodes(
            application="demo/app",
            dependencies=[_node("a"), _node("b")],
            edges=[("a", "b"), ("b", "a")],
        )


def test_missing_dependency_rejected() -> None:
    with pytest.raises(ResolverError, match="Missing dependency"):
        resolve_from_nodes(
            application="demo/app",
            dependencies=[_node("openssl")],
            edges=[("openssl", "zlib")],  # zlib never declared
        )


def test_missing_application_dependency_rejected() -> None:
    with pytest.raises(ResolverError, match="Missing dependency"):
        resolve_from_nodes(
            application="demo/app",
            dependencies=[_node("zlib")],
            edges=[],
            application_dependencies=["openssl"],
        )


def test_host_tool_separated_from_target_libs() -> None:
    resolved = resolve_from_nodes(
        application="demo/app",
        dependencies=[
            _node("perl", role="host_tool"),
            _node("openssl", role="target_lib"),
        ],
        edges=[("openssl", "perl")],
        application_dependencies=["openssl"],
    )
    assert resolved.build_order == ["perl", "openssl"]
    assert resolved.host_tools == ("perl",)
    assert resolved.target_libs == ("openssl",)


def test_deterministic_tie_break() -> None:
    # Independent roots: lexicographic casefold order
    resolved = resolve_from_nodes(
        application="demo/app",
        dependencies=[_node("zlib"), _node("brotli"), _node("zstd")],
        edges=[],
        application_dependencies=["zlib", "brotli", "zstd"],
    )
    assert resolved.build_order == ["brotli", "zlib", "zstd"]


def test_resolve_build_order_manifest_helper() -> None:
    manifest = StackManifest(
        schema_version=1,
        application="networking/curl",
        version="8.11.1",
        closure=ClosurePolicySpec(policy="strict"),
        dependencies=[
            DependencyNode(name="zlib", version="1.3.1", role="target_lib"),
            DependencyNode(
                name="openssl",
                version="3.4.0",
                role="target_lib",
                dependencies=["zlib"],
            ),
        ],
        application_dependencies=["zlib", "openssl"],
        application_build=ApplicationBuildSpec(build_system="configure"),
    )
    assert resolve_build_order(manifest) == ["zlib", "openssl"]
