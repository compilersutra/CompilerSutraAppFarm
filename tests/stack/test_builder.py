# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path

from csfarm.stack.builder import rewrite_app_configure_args
from csfarm.stack.prefix import StackPrefix


def test_rewrite_with_zlib_to_prefix(tmp_path: Path) -> None:
    prefix = tmp_path / "prefix"
    args = rewrite_app_configure_args(
        ["--without-ssl", "--with-zlib", "--disable-ldap"],
        prefix=prefix,
        application_dependencies=["zlib"],
    )
    assert f"--with-zlib={prefix}" in args
    assert "--with-zlib" not in args
    assert "--without-ssl" in args


def test_rewrite_openssl_drops_without_ssl(tmp_path: Path) -> None:
    prefix = tmp_path / "prefix"
    args = rewrite_app_configure_args(
        ["--without-ssl", "--with-zlib", "--with-openssl", "--disable-ldap"],
        prefix=prefix,
        application_dependencies=["zlib", "openssl"],
    )
    assert f"--with-zlib={prefix}" in args
    assert f"--with-openssl={prefix}" in args
    assert "--without-ssl" not in args


def test_prefix_env_overlay(tmp_path: Path) -> None:
    sp = StackPrefix(tmp_path / "stack")
    sp.ensure()
    env = sp.env_overlay(runtime=False)
    assert str(sp.prefix) in env["CMAKE_PREFIX_PATH"]
    assert str(sp.prefix / "include") in env["CPPFLAGS"]
    assert str(sp.prefix / "lib") in env["LDFLAGS"]
    assert "LD_LIBRARY_PATH" not in env
    runtime = sp.env_overlay(runtime=True)
    assert str(sp.prefix / "lib") in runtime["LD_LIBRARY_PATH"]


def test_zlib_dep_args_force_static(tmp_path: Path) -> None:
    from csfarm.stack.builder import dep_configure_args
    from csfarm.stack.manifest import DependencyNode

    node = DependencyNode(
        name="zlib",
        version="1.3.1",
        role="target_lib",
        build_system="configure",
        build_options=[],
    )
    args = dep_configure_args(node, tmp_path / "prefix")
    assert any(a.startswith("--prefix=") for a in args)
    assert "--static" in args


def test_prefix_has_library(tmp_path: Path) -> None:
    sp = StackPrefix(tmp_path / "stack")
    sp.ensure()
    assert not sp.has_library("libz.so", "libz.a")
    (sp.prefix / "lib" / "libz.a").write_bytes(b"x")
    (sp.prefix / "include" / "zlib.h").write_text("/*z*/", encoding="utf-8")
    assert sp.has_library("libz.so", "libz.a")
