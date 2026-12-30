# SPDX-License-Identifier: Apache-2.0
"""M2-04: ADB device discovery tests (mocked subprocess; no physical phone in CI).

Covers the required discovery/classification matrix plus selection, malformed
output, command errors, props enrichment, masking, and the StageResult bridge.
"""

from __future__ import annotations

import subprocess

import pytest

from csfarm import adb_devices
from csfarm.adb_devices import (
    ADB_TIMEOUT_SEC,
    AdbDiscoveryStatus,
    AdbState,
    _parse_line,
    discover_adb_devices,
    mask_serial,
    to_stage_result,
)
from csfarm.patterns import StageStatus

HEADER = "List of devices attached\n"


def _proc(
    stdout: str = "", stderr: str = "", returncode: int = 0
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


def _fake_runner(
    *,
    devices_out: str | None = None,
    devices_rc: int = 0,
    devices_err: str = "",
    props: dict[str, str] | None = None,
    timeout_exc: bool = False,
    oserror: bool = False,
):
    props = props or {}

    def _run(args: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
        if timeout_exc:
            raise subprocess.TimeoutExpired(args, timeout)
        if oserror:
            raise FileNotFoundError("adb")
        if args[1:3] == ["devices", "-l"]:
            return _proc(
                stdout=devices_out if devices_out is not None else HEADER,
                stderr=devices_err,
                returncode=devices_rc,
            )
        if "shell" in args and "getprop" in args:
            key = args[-1]
            value = props.get(key)
            return _proc(stdout=f"{value}\n" if value else "", returncode=0)
        return _proc(stdout=HEADER)

    return _run


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    *,
    which_path: str | None = "/usr/bin/adb",
    **runner_kwargs,
) -> None:
    monkeypatch.setattr(adb_devices, "_which", lambda name: which_path)
    monkeypatch.setattr(adb_devices, "_adb_run", _fake_runner(**runner_kwargs))


# ---------------------------------------------------------------------------
# 1. ADB missing
# ---------------------------------------------------------------------------


def test_adb_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, which_path=None)
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.UNAVAILABLE
    assert d.reason == "adb_missing"
    assert d.adb_available is False
    assert d.devices == ()


# ---------------------------------------------------------------------------
# 2. No devices
# ---------------------------------------------------------------------------


def test_no_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, devices_out=HEADER)  # header only, empty list
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.UNAVAILABLE
    assert d.reason == "no_devices"
    assert d.devices == ()


# ---------------------------------------------------------------------------
# 3. Offline device
# ---------------------------------------------------------------------------


def test_offline_device_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    out = HEADER + "SER1OFFLINE\toffline\tmodel:OfflineModel\n"
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.UNAVAILABLE
    assert d.reason == "no_online_device"
    assert len(d.devices) == 1
    assert d.devices[0].state is AdbState.OFFLINE
    assert d.devices[0].eligible is False


# ---------------------------------------------------------------------------
# 4. Unauthorized device
# ---------------------------------------------------------------------------


def test_unauthorized_device_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    out = HEADER + "SER1UNAUTH\tunauthorized\tmodel:Phone\n"
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.UNAVAILABLE
    assert d.reason == "no_online_device"
    assert d.devices[0].state is AdbState.UNAUTHORIZED
    assert d.devices[0].eligible is False


# ---------------------------------------------------------------------------
# 5. One online device -> selected
# ---------------------------------------------------------------------------


def test_single_online_device_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    out = (
        HEADER
        + "SER1OK\tdevice\tusb:1-1 product:PROD model:MODEL device:DEV transport_id:7\n"
    )
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.OK
    assert d.reason == "single"
    assert d.selected is not None
    assert d.selected.serial == "SER1OK"
    assert d.selected.eligible is True
    assert d.selected.model == "MODEL"
    assert d.selected.product == "PROD"
    assert d.selected.usb == "1-1"
    assert d.selected.transport_id == "7"


# ---------------------------------------------------------------------------
# 6. Multiple online devices, no explicit selection -> needs_selection
# ---------------------------------------------------------------------------


def test_multiple_online_needs_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    out = HEADER + "SER1\tdevice\tmodel:A\nSER2\tdevice\tmodel:B\n"
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.NEEDS_SELECTION
    assert d.reason == "multiple_online"
    assert d.selected is None
    assert len(d.devices) == 2


def test_multiple_online_with_explicit_selection_ok(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = HEADER + "SER1\tdevice\tmodel:A\nSER2\tdevice\tmodel:B\n"
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices(selected_serial="SER2")
    assert d.status is AdbDiscoveryStatus.OK
    assert d.selected is not None and d.selected.serial == "SER2"


# ---------------------------------------------------------------------------
# 7. Explicit serial selection
# ---------------------------------------------------------------------------


def test_explicit_serial_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    out = HEADER + "SER1\tdevice\tmodel:A\nSER2\tdevice\tmodel:B\n"
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices(selected_serial="SER1")
    assert d.status is AdbDiscoveryStatus.OK
    assert d.reason == "selected"
    assert d.selected is not None and d.selected.serial == "SER1"


# ---------------------------------------------------------------------------
# 8. Invalid serial
# ---------------------------------------------------------------------------


def test_invalid_serial_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    out = HEADER + "SER1\tdevice\tmodel:A\n"
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices(selected_serial="NOPE9999")
    assert d.status is AdbDiscoveryStatus.NEEDS_SELECTION
    assert d.reason == "unknown_serial"
    assert "not found" in d.detail


def test_invalid_serial_not_online_and_authorized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = HEADER + "SER1\tdevice\tmodel:A\nSER2\toffline\tmodel:B\n"
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices(selected_serial="SER2")
    assert d.status is AdbDiscoveryStatus.NEEDS_SELECTION
    assert d.reason == "not_online_and_authorized"
    assert d.selected is not None and d.selected.state is AdbState.OFFLINE


# ---------------------------------------------------------------------------
# 9. ADB command timeout
# ---------------------------------------------------------------------------


def test_adb_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, timeout_exc=True)
    d = discover_adb_devices(timeout=7)
    assert d.status is AdbDiscoveryStatus.UNAVAILABLE
    assert d.reason == "adb_timeout"
    assert "7s" in d.detail


# ---------------------------------------------------------------------------
# 10. Malformed / unexpected ADB output
# ---------------------------------------------------------------------------


def test_malformed_output(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(
        monkeypatch, devices_out="this is not adb output at all\njust garbage here\n"
    )
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.UNAVAILABLE
    assert d.reason == "malformed_output"


# ---------------------------------------------------------------------------
# Extras: command errors, nonzero exit, parsing edge cases
# ---------------------------------------------------------------------------


def test_command_error_no_devices_nonzero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(
        monkeypatch,
        devices_out="",
        devices_rc=1,
        devices_err="error: no devices/emulators found",
    )
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.UNAVAILABLE
    assert d.reason == "adb_command_error"
    assert "exited 1" in d.detail


def test_nonzero_exit_but_devices_present_still_ok(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = HEADER + "SER1\tdevice\tmodel:A\n"
    _patch(monkeypatch, devices_out=out, devices_rc=2)
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.OK
    assert "exited 2" in d.detail


def test_adb_oserror_is_command_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, oserror=True)
    d = discover_adb_devices()
    assert d.status is AdbDiscoveryStatus.UNAVAILABLE
    assert d.reason == "adb_command_error"


def test_parse_line_no_permissions_state() -> None:
    dev = _parse_line("SER1\tno permissions\tmodel:Phone")
    assert dev is not None
    assert dev.state is AdbState.OTHER
    assert dev.extras.get("adb_state") == "no permissions"


def test_parse_line_equals_and_chained_kv() -> None:
    # older/chained form: key=value:k=v and key=value separated forms
    dev = _parse_line("SER1\tdevice\tmodel=A:product=B:device=C:transport_id=3")
    assert dev is not None
    assert dev.state is AdbState.DEVICE
    assert dev.model == "A"
    assert dev.product == "B"
    assert dev.device == "C"
    assert dev.transport_id == "3"


def test_parse_line_skips_header_and_blanks() -> None:
    assert _parse_line(HEADER.strip()) is None
    assert _parse_line("") is None
    assert _parse_line("   ") is None


# ---------------------------------------------------------------------------
# Masking
# ---------------------------------------------------------------------------


def test_mask_serial() -> None:
    assert mask_serial("short") == "*****"
    assert mask_serial("OZPBJZNBWOUOPZPF") == "…PZPF"
    assert mask_serial("OZPBJZNBWOUOPZPF").endswith("PZPF")
    assert "OZPBJZNBWOUOPZPF" not in mask_serial("OZPBJZNBWOUOPZPF")


def test_as_dict_masks_by_default_full_with_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = HEADER + "OZPBJZNBWOUOPZPF\tdevice\tmodel:M\n"
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices()
    masked = d.as_dict()["devices"][0]["serial"]
    full = d.as_dict(mask_serials=False)["devices"][0]["serial"]
    assert masked == mask_serial("OZPBJZNBWOUOPZPF")
    assert full == "OZPBJZNBWOUOPZPF"
    assert masked != full


# ---------------------------------------------------------------------------
# Props enrichment (opt-in, read-only)
# ---------------------------------------------------------------------------


def test_read_props_enrichment(monkeypatch: pytest.MonkeyPatch) -> None:
    out = HEADER + "SER1\tdevice\tmodel:M\n"
    _patch(
        monkeypatch,
        devices_out=out,
        props={
            "ro.manufacturer": "acme",
            "ro.build.version.release": "14",
            "ro.build.version.sdk": "34",
            "ro.product.cpu.abi": "arm64-v8a",
        },
    )
    d = discover_adb_devices(read_props=True)
    assert d.status is AdbDiscoveryStatus.OK
    dev = d.selected
    assert dev is not None
    assert dev.manufacturer == "acme"
    assert dev.release == "14"
    assert dev.sdk == "34"
    assert dev.abi == "arm64-v8a"


def test_read_props_off_by_default_leaves_none(monkeypatch: pytest.MonkeyPatch) -> None:
    out = HEADER + "SER1\tdevice\tmodel:M\n"
    _patch(monkeypatch, devices_out=out)
    d = discover_adb_devices()
    dev = d.selected
    assert dev is not None
    assert dev.manufacturer is None and dev.sdk is None


# ---------------------------------------------------------------------------
# StageResult bridge + Stage
# ---------------------------------------------------------------------------


def test_to_stage_result_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    out = HEADER + "SER1\tdevice\tmodel:M\n"
    _patch(monkeypatch, devices_out=out)
    r = to_stage_result(discover_adb_devices())
    assert r.status is StageStatus.OK
    assert r.name == "adb_discovery"
    assert r.artifacts["selected_serial"] == mask_serial("SER1")


def test_to_stage_result_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch(monkeypatch, devices_out=HEADER)
    r = to_stage_result(discover_adb_devices())
    assert r.status is StageStatus.UNAVAILABLE


def test_to_stage_result_needs_selection_is_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = HEADER + "SER1\tdevice\tmodel:A\nSER2\tdevice\tmodel:B\n"
    _patch(monkeypatch, devices_out=out)
    r = to_stage_result(discover_adb_devices())
    assert r.status is StageStatus.FAILED
    assert "pass --serial" in r.detail


def test_adb_discovery_stage_returns_stage_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = HEADER + "SER1\tdevice\tmodel:M\n"
    _patch(monkeypatch, devices_out=out)
    from csfarm.adb_devices import AdbDiscoveryStage

    stage = AdbDiscoveryStage()
    result = stage.run(ctx=None)  # type: ignore[arg-type]
    assert result.status is StageStatus.OK
    assert result.name == "adb_discovery"


# ---------------------------------------------------------------------------
# Bounded subprocess contract on the real seam
# ---------------------------------------------------------------------------


def test_adb_run_is_bounded_and_no_check(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_run(args, **kwargs):  # noqa: ANN001
        captured.update(kwargs)
        captured["args"] = args
        return _proc(stdout=HEADER)

    monkeypatch.setattr(adb_devices.subprocess, "run", fake_run)
    adb_devices._adb_run(["/usr/bin/adb", "devices", "-l"], timeout=9)
    assert captured["timeout"] == 9
    assert captured["check"] is False
    assert captured["capture_output"] is True
    assert captured["text"] is True


def test_default_timeout_is_bounded() -> None:
    assert ADB_TIMEOUT_SEC > 0
