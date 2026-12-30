# SPDX-License-Identifier: Apache-2.0
"""M2-05: ADB execution tests (mocked subprocess/discovery; no physical phone in CI).

Covers the M2-01 status classification (OK/FAILED/UNAVAILABLE/TIMEOUT), transport
after start -> FAILED (not UNAVAILABLE), push failure, output truncation, serial
masking, the StageResult bridge, quoting, and the ValueError guards.
"""

from __future__ import annotations

import shlex
import subprocess

import pytest

from csfarm import adb_exec
from csfarm.adb_devices import (
    AdbDevice,
    AdbDiscovery,
    AdbDiscoveryStatus,
    AdbState,
    mask_serial,
)
from csfarm.adb_exec import (
    AdbExecutionResult,
    AdbExecutionStage,
    _bound,
    _shell_join,
    _shell_quote,
    execute_on_device,
    to_stage_result,
)
from csfarm.patterns import StageStatus

SERIAL = "OZPBJZNBWOUOPZPF"


def _proc(
    stdout: str = "", stderr: str = "", returncode: int = 0
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


def _eligible(serial: str = SERIAL) -> AdbDiscovery:
    return AdbDiscovery(
        status=AdbDiscoveryStatus.OK,
        reason="ok",
        selected=AdbDevice(serial=serial, state=AdbState.DEVICE),
        adb_path="/usr/bin/adb",
    )


def _unavailable(reason: str = "offline") -> AdbDiscovery:
    return AdbDiscovery(
        status=AdbDiscoveryStatus.UNAVAILABLE, reason=reason, detail=reason
    )


class _Runner:
    """Fake for adb_exec._adb_run; records calls and routes push/chmod/shell."""

    def __init__(
        self,
        *,
        push_rc: int = 0,
        push_err: str = "",
        exec_rc: int = 0,
        exec_out: str = "",
        exec_err: str = "",
        timeout_exc: bool = False,
        oserror: bool = False,
    ) -> None:
        self.push_rc = push_rc
        self.push_err = push_err
        self.exec_rc = exec_rc
        self.exec_out = exec_out
        self.exec_err = exec_err
        self.timeout_exc = timeout_exc
        self.oserror = oserror
        self.calls: list[list[str]] = []

    def __call__(
        self, args: list[str], *, timeout: int
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        if self.timeout_exc:
            raise subprocess.TimeoutExpired(args, timeout)
        if self.oserror:
            raise FileNotFoundError("adb")
        if "push" in args:
            return _proc(stderr=self.push_err, returncode=self.push_rc)
        if "chmod" in args:
            return _proc(returncode=0)
        return _proc(
            stdout=self.exec_out, stderr=self.exec_err, returncode=self.exec_rc
        )


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    *,
    discover=None,
    runner: _Runner | None = None,
    which: str | None = "/usr/bin/adb",
) -> _Runner:
    recorder = runner or _Runner()
    monkeypatch.setattr(
        adb_exec, "discover_adb_devices", discover or (lambda **kw: _eligible())
    )
    monkeypatch.setattr(adb_exec, "_adb_run", recorder)
    monkeypatch.setattr(adb_exec.shutil, "which", lambda name: which)
    return recorder


def _exec_shell(recorder: _Runner) -> list[str] | None:
    """The execution shell call (skips the post-push chmod)."""
    for args in recorder.calls:
        if len(args) >= 5 and args[3] == "shell" and args[4] != "chmod":
            return args
    return None


def _push_calls(recorder: _Runner) -> list[list[str]]:
    return [a for a in recorder.calls if "push" in a]


# ---------------------------------------------------------------------------
# 1. OK / FAILED / TIMEOUT classification
# ---------------------------------------------------------------------------


def test_ok_remote_command(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, runner=_Runner(exec_out="hello\n"))
    result = execute_on_device(adb="/usr/bin/adb", remote_command=["echo", "hello"])
    assert result.status is StageStatus.OK
    assert result.exit_code == 0
    assert result.stdout == "hello\n"
    assert result.transport_error is False
    assert result.device_serial == SERIAL
    assert result.serial_masked == mask_serial(SERIAL)


def test_failed_nonzero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, runner=_Runner(exec_rc=3))
    result = execute_on_device(
        adb="/usr/bin/adb", remote_command=["sh", "-c", "exit 3"]
    )
    assert result.status is StageStatus.FAILED
    assert result.exit_code == 3
    assert result.transport_error is False
    assert "exit 3" in result.detail


def test_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, runner=_Runner(timeout_exc=True))
    result = execute_on_device(
        adb="/usr/bin/adb", remote_command=["sleep", "100"], timeout=2
    )
    assert result.status is StageStatus.TIMEOUT
    assert result.timed_out is True
    assert "2s" in result.detail


# ---------------------------------------------------------------------------
# 2. UNAVAILABLE before start (never executed)
# ---------------------------------------------------------------------------


def test_unavailable_when_no_device(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _patch(
        monkeypatch,
        discover=lambda **kw: _unavailable("multiple devices"),
    )
    result = execute_on_device(adb="/usr/bin/adb", remote_command=["echo", "x"])
    assert result.status is StageStatus.UNAVAILABLE
    assert "multiple devices" in result.detail
    assert recorder.calls == []  # never executed


def test_unavailable_when_device_not_eligible(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(
        monkeypatch,
        discover=lambda **kw: AdbDiscovery(
            status=AdbDiscoveryStatus.UNAVAILABLE,
            reason="not_device",
            detail="unauthorized",
            selected=None,
            adb_path="/usr/bin/adb",
        ),
    )
    result = execute_on_device(
        adb="/usr/bin/adb", serial=SERIAL, remote_command=["echo"]
    )
    assert result.status is StageStatus.UNAVAILABLE


def test_unavailable_when_adb_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adb_exec.shutil, "which", lambda name: None)
    result = execute_on_device(adb=None, remote_command=["echo"])
    assert result.status is StageStatus.UNAVAILABLE
    assert "adb executable not found" in result.detail


def test_value_error_when_neither_binary_nor_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch(monkeypatch)
    with pytest.raises(ValueError):
        execute_on_device(adb="/usr/bin/adb")


# ---------------------------------------------------------------------------
# 3. Transport failure AFTER start -> FAILED (not UNAVAILABLE)
# ---------------------------------------------------------------------------


def test_transport_after_start_is_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, runner=_Runner(exec_rc=1, exec_err="error: device offline"))
    result = execute_on_device(adb="/usr/bin/adb", remote_command=["sh", "-c", "true"])
    assert result.status is StageStatus.FAILED
    assert result.transport_error is True
    assert result.exit_code == 1


def test_transport_launch_oserror_is_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, runner=_Runner(oserror=True))
    result = execute_on_device(adb="/usr/bin/adb", remote_command=["echo"])
    assert result.status is StageStatus.FAILED
    assert result.transport_error is True
    assert "transport/launch failure" in result.detail


# ---------------------------------------------------------------------------
# 4. Push + run a local binary
# ---------------------------------------------------------------------------


def test_push_then_run_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _patch(monkeypatch, runner=_Runner(exec_out="ran\n"))
    result = execute_on_device(
        adb="/usr/bin/adb", local_binary="/tmp/tool", remote_path="/data/local/tmp/tool"
    )
    assert result.status is StageStatus.OK
    assert _push_calls(recorder), "push should have been attempted"
    shell = _exec_shell(recorder)
    assert shell is not None
    assert shlex.split(shell[4])[0] == "/data/local/tmp/tool"


def test_push_failure_recheck_ok_is_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _patch(
        monkeypatch,
        runner=_Runner(push_rc=1, push_err="permission denied"),
        discover=lambda **kw: _eligible(),
    )
    result = execute_on_device(adb="/usr/bin/adb", local_binary="/tmp/tool")
    assert result.status is StageStatus.FAILED
    assert "adb push failed" in result.detail
    assert _exec_shell(recorder) is None  # never executed after a failed push


def test_push_failure_recheck_unavailable_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    def discover(**kw):
        calls["n"] += 1
        return _eligible() if calls["n"] == 1 else _unavailable("offline")

    _patch(
        monkeypatch, discover=discover, runner=_Runner(push_rc=1, push_err="offline")
    )
    result = execute_on_device(adb="/usr/bin/adb", local_binary="/tmp/tool")
    assert result.status is StageStatus.UNAVAILABLE
    assert "during setup" in result.detail


# ---------------------------------------------------------------------------
# 5. Quoting / bounded output / args
# ---------------------------------------------------------------------------


def test_shell_join_preserves_argument_vector() -> None:
    joined = _shell_join(["sh", "-c", "exit 3"])
    assert shlex.split(joined) == ["sh", "-c", "exit 3"]
    assert _shell_quote("a'b") == "'a'\\''b'"


def test_args_appended_to_command(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _patch(monkeypatch, runner=_Runner())
    result = execute_on_device(
        adb="/usr/bin/adb", remote_command=["echo"], args=["a", "b c"]
    )
    assert result.status is StageStatus.OK
    shell = _exec_shell(recorder)
    assert shell is not None
    assert shlex.split(shell[4]) == ["echo", "a", "b c"]


def test_output_truncated_to_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, runner=_Runner(exec_out="0123456789ABCDEFGHIJ"))
    result = execute_on_device(
        adb="/usr/bin/adb", remote_command=["echo"], output_limit=10
    )
    assert result.status is StageStatus.OK
    assert result.stdout == "0123456789\n…(10 chars truncated)"


def test_bound_short_and_long() -> None:
    assert _bound("short", 10) == "short"
    assert _bound("", 10) == ""
    long = _bound("x" * 25, 10)
    assert long.startswith("x" * 10)
    assert "(15 chars truncated)" in long


# ---------------------------------------------------------------------------
# 6. Masking / JSON bridge / stage integration
# ---------------------------------------------------------------------------


def test_as_dict_masks_by_default() -> None:
    result = AdbExecutionResult(
        status=StageStatus.OK, detail="ok", exit_code=0, device_serial=SERIAL
    )
    assert result.as_dict(mask_serials=True)["device_serial"] == mask_serial(SERIAL)
    assert result.as_dict(mask_serials=False)["device_serial"] == SERIAL


def test_to_stage_result_bridges() -> None:
    result = AdbExecutionResult(
        status=StageStatus.OK, detail="ok", exit_code=0, device_serial=SERIAL
    )
    stage_result = to_stage_result(result)
    assert stage_result.name == "adb_execute"
    assert stage_result.status is StageStatus.OK
    assert stage_result.artifacts["device_serial"] == mask_serial(SERIAL)
    assert stage_result.artifacts["exit_code"] == "0"


def test_adb_execution_stage_run(monkeypatch: pytest.MonkeyPatch) -> None:
    canned = AdbExecutionResult(
        status=StageStatus.OK, detail="ok", exit_code=0, device_serial=SERIAL
    )
    monkeypatch.setattr(adb_exec, "execute_on_device", lambda **kw: canned)
    stage = AdbExecutionStage(remote_command=["echo"])
    stage_result = stage.run(object())  # type: ignore[arg-type]
    assert stage_result.name == "adb_execute"
    assert stage_result.status is StageStatus.OK
    assert stage_result.artifacts["device_serial"] == mask_serial(SERIAL)
