# SPDX-License-Identifier: Apache-2.0
"""Helpers for honest, reproducible run.json / plan.json artifacts."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from csfarm import __version__
from csfarm.models import Toolchain

RUN_SCHEMA_VERSION = 2
UNAVAILABLE = "unavailable"


def farm_git_sha(root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return UNAVAILABLE


def host_info() -> dict[str, str]:
    return {
        "os": platform.platform(),
        "machine": platform.machine(),
        "python": sys.version.split()[0],
    }


def utc_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_cc_overrides(
    cc: str | None = None,
    cxx: str | None = None,
) -> tuple[str | None, str | None]:
    """CLI flags win; else CSFARM_CC / CSFARM_CXX. Derive cxx from cc when missing."""
    cc_v = (cc or os.environ.get("CSFARM_CC") or "").strip() or None
    cxx_v = (cxx or os.environ.get("CSFARM_CXX") or "").strip() or None
    if cc_v and not cxx_v:
        cxx_v = _derive_cxx(cc_v)
    return cc_v, cxx_v


def _derive_cxx(cc: str) -> str:
    path = Path(cc)
    name = path.name
    if "clang++" in name or name.endswith("g++") or name == "c++":
        return cc
    if name.startswith("clang"):
        twin = name.replace("clang", "clang++", 1)
    elif name.startswith("gcc"):
        twin = name.replace("gcc", "g++", 1)
    elif name == "cc":
        twin = "c++"
    else:
        return cc
    return twin if str(path) == name else str(path.with_name(twin))


def compiler_version_banner(toolchain: Toolchain, cc: str) -> str:
    cmd = list(toolchain.version_command) if toolchain.version_command else [cc, "--version"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
        text = (proc.stdout or proc.stderr or "").strip()
        if proc.returncode == 0 and text:
            return text.splitlines()[0][:240]
    except (OSError, subprocess.SubprocessError):
        pass
    return UNAVAILABLE



def classify_failure(detail: str) -> str:
    text = (detail or "").lower()
    infra = ("timeout", "not found", "no such", "permission", "fetch", "network", "missing tool", "unavailable", "oserror")
    if any(k in text for k in infra):
        return "infrastructure"
    return "compiler"

def stages_summary(pipeline_results: list[dict[str, object]]) -> dict[str, str]:
    """Map stage name → status; missing stages are unavailable (not invented PASS)."""
    by_name = {str(r.get("name")): str(r.get("status", UNAVAILABLE)) for r in pipeline_results}
    out: dict[str, str] = {}
    for name in ("fetch", "build", "test", "perf", "readiness", "resolve_flags"):
        if name in by_name:
            out[name] = by_name[name]
    for name, status in by_name.items():
        out.setdefault(name, status)
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json_with_history(path: Path, payload: dict[str, Any]) -> None:
    """Write stable name plus timestamped sibling so prior evidence is kept."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    hist = path.with_name(f"{path.stem}-{stamp}{path.suffix}")
    hist.write_text(text, encoding="utf-8")


def enrich_run_dict(
    base: dict[str, object],
    *,
    root: Path,
    toolchain: Toolchain,
    source: dict[str, object] | None = None,
    source_checksum: str | None = None,
    measurement_type: str = "correctness",
) -> dict[str, object]:
    """Add schema_version 2 provenance fields (additive)."""
    out: dict[str, object] = dict(base)
    compiler = out.get("compiler")
    if isinstance(compiler, dict):
        cc = str(compiler.get("cc") or "")
        out["compiler"] = {**compiler, "version": compiler_version_banner(toolchain, cc)}

    pipe = out.get("pipeline_results")
    stages = stages_summary(pipe if isinstance(pipe, list) else [])
    runner = str(out.get("runner") or "host")
    runner_detail = UNAVAILABLE if runner != "host" else "native"

    out["schema_version"] = RUN_SCHEMA_VERSION
    out["appfarm_version"] = __version__
    out["timestamp"] = utc_timestamp()
    out["farm_git_sha"] = farm_git_sha(root)
    out["host"] = host_info()
    out["measurement_type"] = measurement_type
    out["stages"] = stages
    out["source"] = source or {
        "kind": UNAVAILABLE,
        "url": UNAVAILABLE,
        "ref": UNAVAILABLE,
    }
    out["source_checksum"] = source_checksum or UNAVAILABLE
    out["runner_detail"] = runner_detail
    return out
