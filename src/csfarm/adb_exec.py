# SPDX-License-Identifier: Apache-2.0
"""ADB execution on a device (M2-05).

Runs a command (and/or a pushed local binary) on a selected device with a
bounded deadline, classifying the outcome with the M2-01 statuses so that an
**unavailable device** is distinguishable from a **failed execution**:

- UNAVAILABLE — device not online+authorized at start (or missing adb / setup
  could not reach the device). Never a silent fallback.
- TIMEOUT     — the execution deadline was exceeded.
- FAILED      — the workload exited non-zero, OR a transport/device failure
  occurred *after* the device was confirmed eligible at start (M2-01: transport
  failure after start -> FAILED, not UNAVAILABLE).
- OK          — workload exited 0.

M2-04 (discovery/selection) is reused for eligibility; this module does not
modify it. Integration into the main run pipeline / run.json provenance is a
documented extension point (M2-06/M2-08); this is a self-contained executor.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from csfarm.adb_devices import (
    AdbDiscoveryStatus,
    discover_adb_devices,
    mask_serial,
)
from csfarm.patterns import JobContext, Stage, StageResult, StageStatus

# Default execution deadline (bounded; never hangs indefinitely).
EXEC_TIMEOUT_SEC = 60
# Bounded captured output per stream.
EXEC_OUTPUT_LIMIT = 8000
# Push/setup timeout (separate from the execution deadline).
PUSH_TIMEOUT_SEC = 60

# Substrings that indicate a transport/device-level failure rather than an
# app non-zero exit. Used to flag transport_error (still FAILED per M2-01).
_TRANSPORT_MARKERS = (
    "device offline",
    "offline",
    "failed to authenticate",
    "authentication failed",
    "more than one device",
    "device not found",
    "unknown device",
    "no permissions",
    "error: closed",
    "closed",
    "connection reset",
    "lost",
)


def _looks_like_transport(text: str) -> bool:
    lowered = text.casefold()
    return any(marker in lowered for marker in _TRANSPORT_MARKERS)


def _adb_run(args: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
    """Bounded subprocess seam (tests monkeypatch this)."""
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _bound(text: str | None, limit: int) -> str:
    value = text or ""
    if len(value) <= limit:
        return value
    return value[:limit] + f"\n…({len(value) - limit} chars truncated)"


def _shell_quote(arg: str) -> str:
    """POSIX single-quote one argument for the device shell."""
    return "'" + arg.replace("'", "'\\''") + "'"


def _shell_join(args: list[str]) -> str:
    """Join args into one shell-quoted command string.

    `adb shell <args...>` would join args with spaces and let the device shell
    re-parse them, mangling multi-word args (e.g. `sh -c "exit 3"`). Quoting and
    passing a single string preserves the intended argument vector.
    """
    return " ".join(_shell_quote(a) for a in args)


@dataclass(frozen=True)
class AdbExecutionResult:
    status: StageStatus
    detail: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    transport_error: bool = False
    device_serial: str | None = None  # full serial (programmatic); mask in logs
    duration_sec: float = 0.0

    @property
    def serial_masked(self) -> str:
        return mask_serial(self.device_serial) if self.device_serial else ""

    def as_dict(self, *, mask_serials: bool = True) -> dict[str, object]:
        return {
            "status": self.status.value,
            "detail": self.detail,
            "exit_code": self.exit_code,
            "timed_out": self.timed_out,
            "transport_error": self.transport_error,
            "duration_sec": round(self.duration_sec, 3),
            "device_serial": mask_serial(self.device_serial)
            if (mask_serials and self.device_serial)
            else self.device_serial,
            "stdout": self.stdout,
            "stderr": self.stderr,
        }


def _unavailable(
    detail: str, serial: str | None, duration: float
) -> AdbExecutionResult:
    return AdbExecutionResult(
        status=StageStatus.UNAVAILABLE,
        detail=detail,
        device_serial=serial,
        duration_sec=duration,
    )


def execute_on_device(
    *,
    adb: str | None = None,
    serial: str | None = None,
    remote_command: list[str] | None = None,
    local_binary: str | None = None,
    remote_path: str | None = None,
    args: list[str] | None = None,
    timeout: int = EXEC_TIMEOUT_SEC,
    discovery_timeout: int = 15,
    output_limit: int = EXEC_OUTPUT_LIMIT,
) -> AdbExecutionResult:
    """Execute a command (or pushed binary) on a device with a bounded deadline.

    Provide either ``local_binary`` (push it, then run it at ``remote_path`` or
    its basename) or ``remote_command`` (run it directly). ``args`` are appended
    to the executed command.

    Eligibility is confirmed via M2-04 discovery before execution. A device that
    is not online+authorized at start yields UNAVAILABLE; once eligible, a
    non-zero exit or a transport failure yields FAILED, and the deadline yields
    TIMEOUT (M2-01 semantics).
    """
    if not local_binary and not remote_command:
        raise ValueError(
            "provide local_binary (push+run) or remote_command (run directly)"
        )

    started = time.perf_counter()
    adb_path = adb or shutil.which("adb")
    if adb_path is None:
        return _unavailable(
            "adb executable not found on PATH; pass --adb or install Android platform-tools",
            serial,
            time.perf_counter() - started,
        )

    # 1. Confirm the device is online+authorized via M2-04 discovery.
    discovery = discover_adb_devices(
        adb=adb_path, timeout=discovery_timeout, selected_serial=serial
    )
    if discovery.status is not AdbDiscoveryStatus.OK or discovery.selected is None:
        return _unavailable(
            f"device not usable for execution ({discovery.reason}): {discovery.detail}",
            serial,
            time.perf_counter() - started,
        )
    selected = discovery.selected
    dev_serial = selected.serial
    adb_path = discovery.adb_path or adb_path

    # 2. Build the on-device command (push first if a local binary was given).
    exec_cmd: list[str]
    if local_binary:
        remote_dest = remote_path or f"/data/local/tmp/{Path(local_binary).name}"
        push = _adb_run(
            [adb_path, "-s", dev_serial, "push", local_binary, remote_dest],
            timeout=PUSH_TIMEOUT_SEC,
        )
        if push.returncode != 0:
            # Could be transport (device dropped) or operational (push failed).
            recheck = discover_adb_devices(
                adb=adb_path, timeout=discovery_timeout, selected_serial=dev_serial
            )
            if recheck.status is not AdbDiscoveryStatus.OK:
                return _unavailable(
                    f"device unavailable during setup (push failed): {push.stderr.strip()[:300]}",
                    dev_serial,
                    time.perf_counter() - started,
                )
            return AdbExecutionResult(
                status=StageStatus.FAILED,
                detail=f"adb push failed: {push.stderr.strip()[:300]}",
                device_serial=dev_serial,
                duration_sec=time.perf_counter() - started,
            )
        exec_cmd = [remote_dest, *(args or [])]
        # Best-effort: ensure the pushed file is executable (adb push may not set +x).
        _adb_run(
            [adb_path, "-s", dev_serial, "shell", "chmod", "+x", remote_dest],
            timeout=PUSH_TIMEOUT_SEC,
        )
    else:
        exec_cmd = [*(remote_command or []), *(args or [])]

    # 3. Execute under the deadline.
    try:
        proc = _adb_run(
            [adb_path, "-s", dev_serial, "shell", _shell_join(exec_cmd)],
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return AdbExecutionResult(
            status=StageStatus.TIMEOUT,
            detail=f"execution exceeded {timeout}s deadline",
            device_serial=dev_serial,
            timed_out=True,
            duration_sec=time.perf_counter() - started,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # Transport/launch failure after the device was confirmed eligible.
        return AdbExecutionResult(
            status=StageStatus.FAILED,
            detail=f"transport/launch failure after start: {exc}",
            device_serial=dev_serial,
            transport_error=True,
            duration_sec=time.perf_counter() - started,
        )

    stdout = _bound(proc.stdout, output_limit)
    stderr = _bound(proc.stderr, output_limit)
    duration = time.perf_counter() - started
    transport = _looks_like_transport(f"{proc.stdout or ''}\n{proc.stderr or ''}")

    if proc.returncode == 0:
        return AdbExecutionResult(
            status=StageStatus.OK,
            detail="executed successfully (exit 0)",
            exit_code=0,
            stdout=stdout,
            stderr=stderr,
            transport_error=transport,
            device_serial=dev_serial,
            duration_sec=duration,
        )
    if transport:
        # Transport/device failure after start -> FAILED (not UNAVAILABLE), per M2-01.
        return AdbExecutionResult(
            status=StageStatus.FAILED,
            detail=f"transport/device failure during execution: {stderr[:300] or stdout[:300]}",
            exit_code=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            transport_error=True,
            device_serial=dev_serial,
            duration_sec=duration,
        )
    return AdbExecutionResult(
        status=StageStatus.FAILED,
        detail=f"workload exited non-zero (exit {proc.returncode})",
        exit_code=proc.returncode,
        stdout=stdout,
        stderr=stderr,
        device_serial=dev_serial,
        duration_sec=duration,
    )


def to_stage_result(result: AdbExecutionResult) -> StageResult:
    """Bridge an execution result to the existing StageResult/StageStatus."""
    artifacts: dict[str, str] = {}
    if result.device_serial:
        artifacts["device_serial"] = mask_serial(result.device_serial)
    if result.exit_code is not None:
        artifacts["exit_code"] = str(result.exit_code)
    return StageResult(
        name="adb_execute",
        status=result.status,
        detail=result.detail,
        artifacts=artifacts,
    )


class AdbExecutionStage(Stage):
    """A Pipeline stage that executes on a device (not in the default run pipeline)."""

    name = "adb_execute"

    def __init__(
        self,
        *,
        adb: str | None = None,
        serial: str | None = None,
        remote_command: list[str] | None = None,
        local_binary: str | None = None,
        remote_path: str | None = None,
        args: list[str] | None = None,
        timeout: int = EXEC_TIMEOUT_SEC,
    ) -> None:
        self.adb = adb
        self.serial = serial
        self.remote_command = remote_command
        self.local_binary = local_binary
        self.remote_path = remote_path
        self.args = args
        self.timeout = timeout

    def run(self, ctx: JobContext) -> StageResult:
        result = execute_on_device(
            adb=self.adb,
            serial=self.serial,
            remote_command=self.remote_command,
            local_binary=self.local_binary,
            remote_path=self.remote_path,
            args=self.args,
            timeout=self.timeout,
        )
        return to_stage_result(result)
