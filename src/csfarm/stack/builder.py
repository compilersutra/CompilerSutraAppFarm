# SPDX-License-Identifier: Apache-2.0
"""Invoke existing AppFarm runners for one stack component."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from csfarm.resolve import FarmSession, ResolvedCompileJob
from csfarm.runners import stack_component_pipeline
from csfarm.stack.manifest import DependencyNode, StackManifest
from csfarm.stack.prefix import StackPrefix

# Map stack dep short names → configure --with-NAME=/prefix rewrites
_WITH_PREFIX_LIBS = {
    "zlib": "zlib",
    "openssl": "openssl",
    "libssh2": "libssh2",
    "nghttp2": "nghttp2",
    "brotli": "brotli",
    "zstd": "zstd",
}


def rewrite_app_configure_args(
    args: list[str],
    *,
    prefix: Path,
    application_dependencies: list[str],
) -> list[str]:
    """Point --with-<lib> at the isolated prefix for declared app deps."""
    wanted = {name: _WITH_PREFIX_LIBS[name] for name in application_dependencies if name in _WITH_PREFIX_LIBS}
    # Enabling openssl means dropping explicit SSL disables from the stack options.
    filtered = list(args)
    if "openssl" in wanted:
        filtered = [
            a
            for a in filtered
            if a not in {"--without-ssl", "--without-openssl"}
            and not a.startswith("--without-ssl=")
        ]
    out: list[str] = []
    seen: set[str] = set()
    for arg in filtered:
        rewritten = False
        for dep_name, with_key in wanted.items():
            if arg == f"--with-{with_key}" or arg.startswith(f"--with-{with_key}="):
                out.append(f"--with-{with_key}={prefix}")
                seen.add(dep_name)
                rewritten = True
                break
            if dep_name == "openssl" and (arg == "--with-ssl" or arg.startswith("--with-ssl=")):
                out.append(f"--with-openssl={prefix}")
                seen.add(dep_name)
                rewritten = True
                break
        if not rewritten:
            out.append(arg)
    for dep_name, with_key in wanted.items():
        if dep_name not in seen:
            out.append(f"--with-{with_key}={prefix}")
    return out


def dep_configure_args(node: DependencyNode, prefix: Path) -> list[str]:
    """Build args for a dependency install into prefix (configure systems)."""
    args = list(node.build_options)
    if node.build_system == "configure" and not any(a.startswith("--prefix=") for a in args):
        args = [*args, f"--prefix={prefix}"]
    # Static zlib avoids ASan-shared libz.so breaking host clang during `make`
    # (examplesh/minigzipsh) and keeps curl linked against prefix libz.a.
    if (
        node.name == "zlib"
        and node.build_system == "configure"
        and not any(a == "--static" or a.startswith("--static") for a in args)
    ):
        args = [*args, "--static"]
    return args


def openssl_stack_commands(prefix: Path) -> list[list[str]]:
    """OpenSSL Configure+make with install prefix (static libs; auto OS/CPU)."""
    import os

    jobs = str(max(1, (os.cpu_count() or 2)))
    return [
        [
            "./Configure",
            f"--prefix={prefix}",
            f"--openssldir={prefix}/ssl",
            "no-docs",
            "no-shared",
        ],
        ["make", f"-j{jobs}"],
    ]


def run_stack_component(
    farm: FarmSession,
    *,
    catalog_ref: str,
    toolchain_id: str | None,
    preset_name: str | None,
    prefix: StackPrefix,
    install: bool,
    build_args_override: list[str] | None = None,
    build_commands_override: list[list[str]] | None = None,
    skip_test: bool = False,
    skip_perf: bool = True,
    extra_cflags: list[str] | None = None,
    extra_cxxflags: list[str] | None = None,
    cc_override: str | None = None,
    cxx_override: str | None = None,
    runner: str | None = None,
    isa: str | None = None,
    result_dir: Path | None = None,
) -> ResolvedCompileJob:
    """One FarmSession.run for a stack node, with optional prefix install."""
    extras: dict[str, object] = {
        "stack_prefix": str(prefix.prefix),
        "stack_prefix_env": prefix.env_overlay(runtime=False),
        "stack_prefix_runtime_env": prefix.env_overlay(runtime=True),
        "stack_install": install,
    }
    if build_args_override is not None:
        extras["build_args_override"] = build_args_override
    if build_commands_override is not None:
        extras["build_commands_override"] = build_commands_override
    return farm.run(
        catalog_ref,
        toolchain_id=toolchain_id,
        preset_name=preset_name,
        extra_cflags=extra_cflags,
        extra_cxxflags=extra_cxxflags,
        skip_test=skip_test,
        skip_perf=skip_perf,
        pipeline=stack_component_pipeline(install=install),
        runner=runner,
        isa=isa,
        cc_override=cc_override,
        cxx_override=cxx_override,
        build_dir=prefix.component_build_dir(catalog_ref),
        result_dir=result_dir,
        ctx_extras=extras,
    )


def verify_zlib_in_prefix(prefix: StackPrefix) -> dict[str, object]:
    present = prefix.has_library("libz.so", "libz.a", "libz.so.1")
    headers = (prefix.prefix / "include" / "zlib.h").is_file()
    return {
        "libz_present": present,
        "zlib_h_present": headers,
        "ok": present and headers,
    }


def verify_openssl_in_prefix(prefix: StackPrefix) -> dict[str, object]:
    present = prefix.has_library("libssl.a", "libssl.so", "libcrypto.a", "libcrypto.so")
    headers = (prefix.prefix / "include" / "openssl" / "ssl.h").is_file()
    return {
        "libssl_present": present,
        "openssl_headers_present": headers,
        "ok": present and headers,
    }


def _ldd_lib_status(binary: Path, prefix: Path, soname: str) -> str:
    if not binary.is_file():
        return "unavailable"
    try:
        proc = subprocess.run(
            ["ldd", str(binary)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        text = proc.stdout or ""
        prefix_s = str(prefix)
        if prefix_s in text and re.search(re.escape(soname), text):
            return "prefix"
        if re.search(re.escape(soname), text):
            return "system_or_other"
        err = (proc.stderr or "").lower()
        if "not a dynamic executable" in err or "statically" in text.lower():
            return "static_or_non_dynamic"
        return f"no_{soname}_in_ldd"
    except (OSError, subprocess.SubprocessError):
        return "unavailable"


def verify_curl_prefix_link(
    *,
    build_dir: Path,
    prefix: StackPrefix,
    configure_args: list[str] | None,
    libs: list[str],
) -> dict[str, object]:
    """Best-effort provenance: configure --with-<lib>=$PREFIX (+ optional ldd)."""
    conf: dict[str, bool] = {}
    for lib in libs:
        with_key = _WITH_PREFIX_LIBS.get(lib, lib)
        want = f"--with-{with_key}={prefix.prefix}"
        conf[lib] = bool(
            configure_args and any(a == want or a.startswith(want) for a in configure_args)
        )
    binary = build_dir / "src" / "curl"
    ldd: dict[str, str] = {}
    for lib, soname in (("zlib", "libz.so"), ("openssl", "libssl.so")):
        if lib in libs:
            ldd[lib] = _ldd_lib_status(binary, prefix.prefix, soname)
    # Fail only on clear system shared-lib fallback.
    isolated = all(conf.values()) and all(v != "system_or_other" for v in ldd.values())
    return {
        "configure": conf,
        "ldd": ldd,
        "ok": isolated,
    }


def verify_curl_zlib_link(
    *,
    build_dir: Path,
    prefix: StackPrefix,
    configure_args: list[str] | None,
) -> dict[str, object]:
    """Backward-compatible wrapper around verify_curl_prefix_link(zlib)."""
    full = verify_curl_prefix_link(
        build_dir=build_dir,
        prefix=prefix,
        configure_args=configure_args,
        libs=["zlib"],
    )
    return {
        "configure_with_zlib_prefix": full["configure"].get("zlib", False),
        "configure_arg": f"--with-zlib={prefix.prefix}",
        "ldd_libz": full["ldd"].get("zlib", "unavailable"),
        "ok": full["ok"],
        **full,
    }


def expected_compiler_fingerprint(job: ResolvedCompileJob) -> dict[str, object]:
    return {
        "cc": job.compiler.cc,
        "cxx": job.compiler.cxx,
        "cflags": list(job.compiler.flags.cflags),
        "cxxflags": list(job.compiler.flags.cxxflags),
        "ldflags": list(job.compiler.flags.ldflags),
        "toolchain_id": job.toolchain_id,
        "preset": job.preset,
    }


def compilers_match(a: ResolvedCompileJob, b: ResolvedCompileJob) -> bool:
    """
    Same selected toolchain drivers (CC/CXX).

    Per-app recipe overlays may append defines; that is expected and not a mismatch.
    Preset instrumentation is checked separately when a required needle is provided.
    """
    return a.compiler.cc == b.compiler.cc and a.compiler.cxx == b.compiler.cxx


def preset_flags_present(job: ResolvedCompileJob, needles: list[str]) -> bool:
    blob = " ".join([*job.compiler.flags.cflags, *job.compiler.flags.cxxflags, *job.compiler.flags.ldflags])
    return all(n in blob for n in needles)


def app_build_options(manifest: StackManifest) -> list[str]:
    if manifest.application_build and manifest.application_build.options:
        return list(manifest.application_build.options)
    return []
