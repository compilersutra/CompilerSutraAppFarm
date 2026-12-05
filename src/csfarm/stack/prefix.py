# SPDX-License-Identifier: Apache-2.0
"""Isolated install prefix for one StackFarm experiment."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StackPrefix:
    """
    One prefix per stack experiment.

    Layout under ``root``::

        prefix/include  prefix/lib  prefix/lib64  prefix/bin
        sources/  build/  logs/   (siblings managed by StackSession)
    """

    root: Path

    @property
    def prefix(self) -> Path:
        return self.root / "prefix"

    @property
    def build(self) -> Path:
        return self.root / "build"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    def ensure(self) -> None:
        for path in (
            self.prefix,
            self.prefix / "include",
            self.prefix / "lib",
            self.prefix / "lib64",
            self.prefix / "bin",
            self.build,
            self.logs,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def env_overlay(self, *, runtime: bool = False) -> dict[str, str]:
        """
        Environment so consumers discover libraries from this prefix first.

        Build-time must **not** set ``LD_LIBRARY_PATH``: an ASan-instrumented
        ``libz.so`` on that path breaks the host ``clang`` driver (which itself
        links against zlib). Runtime/tests may set it so built binaries resolve
        shared prefix libs.
        """
        p = self.prefix
        lib = p / "lib"
        lib64 = p / "lib64"
        include = p / "include"
        pc = f"{lib / 'pkgconfig'}:{lib64 / 'pkgconfig'}"
        env = {
            "PKG_CONFIG_PATH": pc,
            "CMAKE_PREFIX_PATH": str(p),
            "CPATH": str(include),
            "C_INCLUDE_PATH": str(include),
            "LIBRARY_PATH": f"{lib}:{lib64}",
            "CPPFLAGS": f"-I{include}",
            "LDFLAGS": f"-L{lib} -L{lib64} -Wl,-rpath,{lib} -Wl,-rpath,{lib64}",
            "PATH": str(p / "bin"),
        }
        if runtime:
            env["LD_LIBRARY_PATH"] = f"{lib}:{lib64}"
        return env

    def has_library(self, *names: str) -> bool:
        """True if any named file exists under prefix lib dirs."""
        for directory in (self.prefix / "lib", self.prefix / "lib64"):
            if not directory.is_dir():
                continue
            for name in names:
                if (directory / name).exists():
                    return True
                # Also accept versioned sonames (libz.so.1 → prefix match)
                for path in directory.iterdir():
                    if path.name == name or path.name.startswith(f"{name}."):
                        return True
        return False

    def component_build_dir(self, catalog_ref: str) -> Path:
        """work/.../build/<type>/<name>/<version> for one stack component."""
        # catalog_ref is type/name@version
        app_id, version = catalog_ref.split("@", 1)
        type_name, name = app_id.split("/", 1)
        return self.build / type_name / name / version
