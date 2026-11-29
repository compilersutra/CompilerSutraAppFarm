# SPDX-License-Identifier: Apache-2.0
"""Backend readiness L0–L3 (M1-06).

Levels:
  L0 toolchain — compilers/tools on PATH
  L1 runtime   — runtime libs / ICD present (best-effort probe)
  L2 device    — csperf list-devices reports a device
  L3 execution — reserved (minimal kernel); not required for UNAVAILABLE gate yet

States used by callers: AVAILABLE | UNAVAILABLE (never silent CPU fallback).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from csfarm.backends import normalize_farm_backend

LevelState = Literal["available", "unavailable", "unverified", "skipped"]


@dataclass(frozen=True)
class ReadinessReport:
    backend: str
    toolchain: LevelState
    runtime: LevelState
    device: LevelState
    execution: LevelState
    details: dict[str, str] = field(default_factory=dict)
    emulated_only: bool = False

    @property
    def ok_for_run(self) -> bool:
        """GPU backends need L0+L1+L2 non-emulated; cpu needs L0 only."""
        if self.backend == "cpu":
            return self.toolchain == "available"
        if self.emulated_only:
            return False
        return (
            self.toolchain == "available"
            and self.runtime == "available"
            and self.device == "available"
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "backend": self.backend,
            "readiness": {
                "toolchain": self.toolchain,
                "runtime": self.runtime,
                "device": self.device,
                "execution": self.execution,
            },
            "emulated_only": self.emulated_only,
            "ok_for_run": self.ok_for_run,
            "details": dict(self.details),
        }


def _which(cmd: str) -> str | None:
    return shutil.which(cmd)


def _find_csperf() -> str | None:
    """Resolve csperf: PATH, CSPERF_BIN, or sibling CompilerSutraPerfTool venv."""
    env = os.environ.get("CSPERF_BIN", "").strip()
    if env:
        p = Path(env).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return str(p.resolve())
        w = shutil.which(env)
        if w:
            return w
    found = _which("csperf")
    if found:
        return found
    # Sibling checkout used on CompilerSutra labs
    sibling = (
        Path(__file__).resolve().parents[3]
        / "CompilerSutraPerfTool"
        / ".venv"
        / "bin"
        / "csperf"
    )
    if sibling.is_file() and os.access(sibling, os.X_OK):
        return str(sibling)
    home_sibling = Path.home() / "projects" / "CompilerSutraPerfTool" / ".venv" / "bin" / "csperf"
    if home_sibling.is_file() and os.access(home_sibling, os.X_OK):
        return str(home_sibling)
    return None


def _probe_csperf_devices(backend: str) -> tuple[LevelState, bool, str]:
    """Return (device_state, emulated_only, detail)."""
    csperf = _find_csperf()
    if not csperf:
        return "unavailable", False, "csperf not found (PATH / CSPERF_BIN / sibling venv)"
    try:
        proc = subprocess.run(
            [csperf, "list-devices", "--backend", backend, "--json"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "unavailable", False, f"csperf list-devices failed: {exc}"

    raw = (proc.stdout or "").strip()
    if proc.returncode != 0 and not raw:
        err = (proc.stderr or "").strip()[:300]
        return "unavailable", False, err or f"csperf exit {proc.returncode}"

    # Prefer JSON; fall back to text heuristics.
    emulated_only = False
    device_count = 0
    try:
        payload = json.loads(raw) if raw.startswith("{") or raw.startswith("[") else None
    except json.JSONDecodeError:
        payload = None

    if isinstance(payload, dict):
        devices = payload.get("devices") or []
        if isinstance(devices, list):
            device_count = len(devices)
        readiness = str(payload.get("readiness") or "").casefold()
        text_blob = json.dumps(payload).casefold()
        if "llvmpipe" in text_blob or "softpipe" in text_blob:
            emulated_only = device_count > 0 and "radeon" not in text_blob and "nvidia" not in text_blob
        if readiness == "partial" and device_count <= 1 and "llvmpipe" in text_blob:
            emulated_only = True
    else:
        text = (raw + "\n" + (proc.stderr or "")).casefold()
        if "device" in text or "gpu" in text or "[" in text:
            device_count = 1 if "no " not in text[:80] else 0
        if "llvmpipe" in text and "radeon" not in text:
            emulated_only = True
            device_count = max(device_count, 1)

    if device_count <= 0:
        return "unavailable", False, raw[:200] or "no devices"
    if emulated_only:
        return "available", True, "emulated/software device only (e.g. llvmpipe)"
    return "available", False, f"{device_count} device(s)"


def probe_backend(backend: str) -> ReadinessReport:
    """Best-effort L0–L3 probe for a concrete farm backend."""
    b = normalize_farm_backend(backend)
    details: dict[str, str] = {}

    if b == "cpu":
        cc = _which("clang") or _which("gcc")
        details["compiler"] = cc or "missing"
        return ReadinessReport(
            backend=b,
            toolchain="available" if cc else "unavailable",
            runtime="skipped",
            device="skipped",
            execution="skipped",
            details=details,
        )

    if b == "hip":
        hipcc = _which("hipcc")
        details["hipcc"] = hipcc or "missing"
        toolchain: LevelState = "available" if hipcc else "unavailable"
        # Runtime: hipconfig or libamdhip64
        hipconfig = _which("hipconfig")
        details["hipconfig"] = hipconfig or "missing"
        runtime: LevelState = "available" if (hipcc or hipconfig) else "unavailable"
        kfd = Path("/dev/kfd")
        details["kfd"] = "present" if kfd.exists() else "missing"
        device, emulated, dev_detail = _probe_csperf_devices("hip")
        if device == "unavailable" and kfd.exists() and runtime == "available":
            # Host has ROCm device node even if csperf is absent from PATH.
            device = "available"
            emulated = False
            dev_detail = "/dev/kfd present (csperf probe skipped/failed)"
        details["devices"] = dev_detail
        execution: LevelState = "unverified"
        return ReadinessReport(
            backend=b,
            toolchain=toolchain,
            runtime=runtime,
            device=device,
            execution=execution,
            details=details,
            emulated_only=emulated,
        )

    if b == "opencl":
        toolchain = "available" if (_which("clang") or _which("gcc")) else "unavailable"
        # ICD loader presence
        icd = _opencl_icd_present()
        details["opencl_icd"] = "present" if icd else "missing"
        runtime = "available" if icd else "unavailable"
        device, emulated, dev_detail = _probe_csperf_devices("opencl")
        details["devices"] = dev_detail
        return ReadinessReport(
            backend=b,
            toolchain=toolchain,
            runtime=runtime,
            device=device,
            execution="unverified",
            details=details,
            emulated_only=emulated,
        )

    if b == "vulkan":
        toolchain = "available" if (_which("glslc") or _which("glslangValidator") or _which("clang")) else "unavailable"
        csrun = _which("csrun")
        details["csrun"] = csrun or "missing (Vulkan execute needs csrun)"
        runtime = "available" if (_which("vulkaninfo") or csrun) else "unavailable"
        device, emulated, dev_detail = _probe_csperf_devices("vulkan")
        details["devices"] = dev_detail
        return ReadinessReport(
            backend=b,
            toolchain=toolchain,
            runtime=runtime,
            device=device,
            execution="unverified",
            details=details,
            emulated_only=emulated,
        )

    return ReadinessReport(
        backend=b,
        toolchain="unavailable",
        runtime="unavailable",
        device="unavailable",
        execution="unverified",
        details={"error": f"no probe for {b}"},
    )


def _opencl_icd_present() -> bool:
    candidates = [
        Path("/etc/OpenCL/vendors"),
        Path("/usr/lib/libOpenCL.so"),
        Path("/usr/lib/x86_64-linux-gnu/libOpenCL.so.1"),
        Path("/usr/lib64/libOpenCL.so.1"),
    ]
    return any(p.exists() for p in candidates)
