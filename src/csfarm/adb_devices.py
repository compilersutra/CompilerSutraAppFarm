# SPDX-License-Identifier: Apache-2.0
"""ADB device discovery and selection (M2-04).

Discovery is read-only and uses ``adb devices -l``. No push/install/execute of a
workload is performed here — that is M2-05's executor. The goal is to make an
*unavailable device* (missing adb / offline / unauthorized / timeout / command
error / no eligible device) distinctly reportable from a *failed application
execution*, per the M2-01 status contract.

Device serials are treated as sensitive identifiers: the structured result and
explicit ``--json`` machine mode carry the full serial (needed for ``--serial``
scripting), while default human output masks them via :func:`mask_serial`.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field, replace
from enum import StrEnum

from csfarm.patterns import JobContext, Stage, StageResult, StageStatus

# Bounded subprocess window: never hang indefinitely (req 7). adb replies fast
# once its server is up; the window covers a cold server start.
ADB_TIMEOUT_SEC = 15

_HEADER = "list of devices attached"


class AdbState(StrEnum):
    DEVICE = "device"  # online + authorized (eligible)
    OFFLINE = "offline"
    UNAUTHORIZED = "unauthorized"
    OTHER = "other"  # recovery/sideload/usb/authorizing/no permissions


# adb `devices -l` state tokens -> classification. Only "device" is eligible
# (online AND authorized). Everything else is not usable for execution (M2-05).
# Unrecognized state tokens are treated as invalid lines (not devices), which
# makes garbage output detectable as malformed rather than a phantom device.
_STATE_MAP: dict[str, AdbState] = {
    "device": AdbState.DEVICE,
    "offline": AdbState.OFFLINE,
    "unauthorized": AdbState.UNAUTHORIZED,
    "authorizing": AdbState.OTHER,
    "recovery": AdbState.OTHER,
    "sideload": AdbState.OTHER,
    "usb": AdbState.OTHER,
    "no permissions": AdbState.OTHER,
}

# Read-only property keys for optional metadata enrichment (off by default).
# These are NOT exposed by `adb devices -l`; they require read-only getprop.
# Values are fallbacks in order (first non-empty wins).
_PROP_KEYS: dict[str, tuple[str, ...]] = {
    "manufacturer": ("ro.manufacturer", "ro.product.manufacturer"),
    "release": ("ro.build.version.release",),
    "sdk": ("ro.build.version.sdk",),
    "abi": ("ro.product.cpu.abi",),
}


class AdbDiscoveryStatus(StrEnum):
    OK = "ok"
    UNAVAILABLE = "unavailable"
    NEEDS_SELECTION = "needs_selection"


@dataclass(frozen=True)
class AdbDevice:
    serial: str
    state: AdbState
    usb: str | None = None
    product: str | None = None
    model: str | None = None
    device: str | None = None
    transport_id: str | None = None
    extras: dict[str, str] = field(default_factory=dict)
    # Optional read-only props (populated by enrichment, off by default).
    manufacturer: str | None = None
    release: str | None = None
    sdk: str | None = None
    abi: str | None = None

    @property
    def eligible(self) -> bool:
        """Online AND authorized — safe to select for execution (M2-05)."""
        return self.state == AdbState.DEVICE

    @property
    def serial_masked(self) -> str:
        return mask_serial(self.serial)

    def as_dict(self, *, mask_serials: bool = True) -> dict[str, object]:
        return {
            "serial": self.serial_masked if mask_serials else self.serial,
            "state": self.state.value,
            "eligible": self.eligible,
            "usb": self.usb,
            "product": self.product,
            "model": self.model,
            "device": self.device,
            "transport_id": self.transport_id,
            "manufacturer": self.manufacturer,
            "release": self.release,
            "sdk": self.sdk,
            "abi": self.abi,
        }


@dataclass(frozen=True)
class AdbDiscovery:
    status: AdbDiscoveryStatus
    reason: str
    detail: str = ""
    devices: tuple[AdbDevice, ...] = ()
    selected: AdbDevice | None = None
    adb_available: bool = True
    adb_path: str | None = None

    def as_dict(self, *, mask_serials: bool = True) -> dict[str, object]:
        devices = tuple(d.as_dict(mask_serials=mask_serials) for d in self.devices)
        selected = (
            self.selected.as_dict(mask_serials=mask_serials)
            if self.selected is not None
            else None
        )
        return {
            "status": self.status.value,
            "reason": self.reason,
            "detail": self.detail,
            "adb_available": self.adb_available,
            "adb_path": self.adb_path,
            "devices": devices,
            "selected": selected,
        }


def mask_serial(serial: str) -> str:
    """Mask a device serial for human/public output (req 5).

    Shows the trailing 4 chars when long enough to disambiguate, otherwise fully
    masks. Full serials remain available in the structured result / --json.
    """
    if len(serial) <= 8:
        return "*" * len(serial)
    return f"…{serial[-4:]}"


def _which(name: str) -> str | None:
    return shutil.which(name)


def _adb_run(args: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
    """Bounded subprocess seam (tests monkeypatch this; it delegates to subprocess.run)."""
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _extract_kv(remainder: str) -> dict[str, str]:
    """Extract key/value pairs from the `adb devices -l` tail.

    Handles both `key:value` (modern, whitespace-separated pairs) and
    `key=value` / chained `a=b:c=d` forms (older builds) and comma separators.
    """
    kv: dict[str, str] = {}
    for chunk in remainder.replace(",", " ").split():
        if "=" in chunk and ":" in chunk:
            # Chained form: k=v:k=v:... -> split on ':' then '=' per part.
            for part in chunk.split(":"):
                if "=" in part:
                    k, _, v = part.partition("=")
                    if k.strip():
                        kv[k.strip()] = v.strip()
        elif ":" in chunk:
            k, _, v = chunk.partition(":")
            if k.strip() and v.strip():
                kv[k.strip()] = v.strip()
        elif "=" in chunk:
            k, _, v = chunk.partition("=")
            if k.strip() and v.strip():
                kv[k.strip()] = v.strip()
    return kv


def _parse_line(line: str) -> AdbDevice | None:
    """Parse one `adb devices -l` device line. Returns None for non-device lines."""
    stripped = line.strip()
    if not stripped or stripped.casefold().startswith(_HEADER):
        return None
    tokens = stripped.split()
    if len(tokens) < 2:
        return None
    serial = tokens[0]
    # Legacy "no permissions" is a two-token state.
    if (
        len(tokens) >= 3
        and tokens[1].casefold() == "no"
        and tokens[2].casefold() == "permissions"
    ):
        state_token = "no permissions"
        rest = tokens[3:]
    else:
        state_token = tokens[1].casefold()
        rest = tokens[2:]
    state = _STATE_MAP.get(state_token)
    if state is None:
        # Unrecognized state token -> not a valid device line (skip; caller
        # treats "content but no devices" as malformed).
        return None
    extras = _extract_kv(" ".join(rest))
    extras["adb_state"] = state_token
    return AdbDevice(
        serial=serial,
        state=state,
        usb=extras.get("usb"),
        product=extras.get("product"),
        model=extras.get("model"),
        device=extras.get("device"),
        transport_id=extras.get("transport_id"),
        extras=extras,
    )


def _parse_devices(text: str) -> tuple[list[AdbDevice], bool]:
    """Parse `adb devices -l` output.

    Returns (devices, malformed). ``malformed`` is True when non-header content
    yielded no parseable device line (unexpected/garbage output).
    """
    devices: list[AdbDevice] = []
    saw_content = False
    for line in text.splitlines():
        if not line.strip():
            continue
        if line.strip().casefold().startswith(_HEADER):
            continue
        saw_content = True
        dev = _parse_line(line)
        if dev is not None:
            devices.append(dev)
    return devices, saw_content and len(devices) == 0


def _read_props(adb: str, serial: str, *, timeout: int) -> dict[str, str | None]:
    """Read-only property lookup for one device (opt-in enrichment)."""
    out: dict[str, str | None] = {}
    for attr, keys in _PROP_KEYS.items():
        value: str | None = None
        for key in keys:
            try:
                proc = _adb_run(
                    [adb, "-s", serial, "shell", "getprop", key], timeout=timeout
                )
            except (OSError, subprocess.SubprocessError):
                value = None
                continue
            if proc.returncode != 0:
                value = None
                continue
            lines = (proc.stdout or "").strip().splitlines()
            candidate = lines[0].strip() if lines else ""
            if candidate:
                value = candidate
                break
        out[attr] = value
    return out


def _apply_props(device: AdbDevice, props: dict[str, str | None]) -> AdbDevice:
    return replace(device, **{k: v for k, v in props.items() if v is not None})


def discover_adb_devices(
    *,
    adb: str | None = None,
    timeout: int = ADB_TIMEOUT_SEC,
    selected_serial: str | None = None,
    read_props: bool = False,
) -> AdbDiscovery:
    """Discover and classify ADB devices, applying optional explicit selection.

    Returns an :class:`AdbDiscovery` with a structured status/reason. Uses a
    bounded subprocess window (never hangs) and distinguishes missing adb,
    command errors, timeouts, and malformed output as distinct reasons.

    Subprocess calls go through the module-level ``_adb_run``/``_which`` seams so
    tests can inject mocked subprocess responses without a physical device.
    """
    adb_path = adb or _which("adb")
    if adb_path is None:
        return AdbDiscovery(
            status=AdbDiscoveryStatus.UNAVAILABLE,
            reason="adb_missing",
            detail="adb executable not found on PATH; pass --adb or install Android platform-tools",
            adb_available=False,
        )

    try:
        proc = _adb_run([adb_path, "devices", "-l"], timeout=timeout)
    except subprocess.TimeoutExpired:
        return AdbDiscovery(
            status=AdbDiscoveryStatus.UNAVAILABLE,
            reason="adb_timeout",
            detail=f"adb devices -l exceeded {timeout}s",
            adb_available=True,
            adb_path=adb_path,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return AdbDiscovery(
            status=AdbDiscoveryStatus.UNAVAILABLE,
            reason="adb_command_error",
            detail=f"failed to run adb: {exc}",
            adb_available=True,
            adb_path=adb_path,
        )

    stdout = proc.stdout or ""
    devices, malformed = _parse_devices(stdout)

    if malformed:
        return AdbDiscovery(
            status=AdbDiscoveryStatus.UNAVAILABLE,
            reason="malformed_output",
            detail="adb devices -l returned unparseable output with no device lines",
            adb_available=True,
            adb_path=adb_path,
        )

    if not devices:
        if proc.returncode != 0:
            err = (proc.stderr or "").strip()[:300]
            return AdbDiscovery(
                status=AdbDiscoveryStatus.UNAVAILABLE,
                reason="adb_command_error",
                detail=f"adb devices -l exited {proc.returncode}: {err or '(no stderr)'}",
                adb_available=True,
                adb_path=adb_path,
            )
        return AdbDiscovery(
            status=AdbDiscoveryStatus.UNAVAILABLE,
            reason="no_devices",
            detail="no devices detected (adb reported an empty device list)",
            adb_available=True,
            adb_path=adb_path,
        )

    # Devices present but a nonzero exit: still usable, but flag it.
    warn = f" (adb exited {proc.returncode})" if proc.returncode != 0 else ""

    # Optional read-only metadata enrichment (off by default; never changes status).
    if read_props:
        enriched = []
        for d in devices:
            if d.eligible:
                props = _read_props(adb_path, d.serial, timeout=timeout)
                d = _apply_props(d, props)
            enriched.append(d)
        devices = enriched

    eligible = [d for d in devices if d.eligible]

    def _mask_list(items: list[AdbDevice]) -> str:
        return ", ".join(d.serial_masked for d in items) or "(none)"

    if selected_serial is not None:
        match = next((d for d in devices if d.serial == selected_serial), None)
        if match is None:
            return AdbDiscovery(
                status=AdbDiscoveryStatus.NEEDS_SELECTION,
                reason="unknown_serial",
                detail=(
                    f"serial {mask_serial(selected_serial)} not found; "
                    f"online+authorized: {_mask_list(eligible)}"
                ),
                devices=tuple(devices),
                adb_available=True,
                adb_path=adb_path,
            )
        if not match.eligible:
            return AdbDiscovery(
                status=AdbDiscoveryStatus.NEEDS_SELECTION,
                reason="not_online_and_authorized",
                detail=(
                    f"serial {mask_serial(match.serial)} is {match.state.value}; "
                    "must be online and authorized (device state 'device')"
                ),
                devices=tuple(devices),
                selected=match,
                adb_available=True,
                adb_path=adb_path,
            )
        return AdbDiscovery(
            status=AdbDiscoveryStatus.OK,
            reason="selected",
            detail=f"using {match.serial_masked} ({match.model or match.device or 'device'}){warn}",
            devices=tuple(devices),
            selected=match,
            adb_available=True,
            adb_path=adb_path,
        )

    if len(eligible) == 1:
        chosen = eligible[0]
        return AdbDiscovery(
            status=AdbDiscoveryStatus.OK,
            reason="single",
            detail=f"using {chosen.serial_masked} ({chosen.model or chosen.device or 'device'}){warn}",
            devices=tuple(devices),
            selected=chosen,
            adb_available=True,
            adb_path=adb_path,
        )
    if len(eligible) > 1:
        return AdbDiscovery(
            status=AdbDiscoveryStatus.NEEDS_SELECTION,
            reason="multiple_online",
            detail=(
                f"{len(eligible)} online+authorized devices "
                f"({_mask_list(eligible)}); pass --serial <serial> to select one"
            ),
            devices=tuple(devices),
            adb_available=True,
            adb_path=adb_path,
        )

    # Zero eligible, no explicit selection.
    not_ready = [d for d in devices if not d.eligible]
    return AdbDiscovery(
        status=AdbDiscoveryStatus.UNAVAILABLE,
        reason="no_online_device",
        detail=(
            "no online+authorized device; "
            f"found {len(devices)} device(s) in non-ready states: "
            + ", ".join(f"{d.serial_masked}={d.state.value}" for d in not_ready)
        ),
        devices=tuple(devices),
        adb_available=True,
        adb_path=adb_path,
    )


def to_stage_result(discovery: AdbDiscovery) -> StageResult:
    """Bridge a discovery to the existing StageResult/StageStatus abstraction."""
    if discovery.status is AdbDiscoveryStatus.OK:
        serial = discovery.selected.serial_masked if discovery.selected else ""
        artifacts = {}
        if discovery.selected is not None:
            artifacts["selected_serial"] = serial
            if discovery.selected.model:
                artifacts["model"] = discovery.selected.model
        return StageResult(
            name="adb_discovery",
            status=StageStatus.OK,
            detail=discovery.detail,
            artifacts=artifacts,
        )
    if discovery.status is AdbDiscoveryStatus.UNAVAILABLE:
        return StageResult(
            name="adb_discovery",
            status=StageStatus.UNAVAILABLE,
            detail=discovery.detail,
        )
    # NEEDS_SELECTION is actionable, not a hard failure, but StageStatus has no
    # such value; surface as FAILED with a clear "pass --serial" directive.
    return StageResult(
        name="adb_discovery",
        status=StageStatus.FAILED,
        detail=discovery.detail
        + (
            " (pass --serial <serial>)"
            if "pass --serial" not in discovery.detail
            else ""
        ),
    )


class AdbDiscoveryStage(Stage):
    """A Pipeline stage that discovers ADB devices (not part of the default run pipeline)."""

    name = "adb_discovery"

    def __init__(
        self,
        *,
        adb: str | None = None,
        timeout: int = ADB_TIMEOUT_SEC,
        selected_serial: str | None = None,
        read_props: bool = False,
    ) -> None:
        self.adb = adb
        self.timeout = timeout
        self.selected_serial = selected_serial
        self.read_props = read_props

    def run(self, ctx: JobContext) -> StageResult:
        discovery = discover_adb_devices(
            adb=self.adb,
            timeout=self.timeout,
            selected_serial=self.selected_serial,
            read_props=self.read_props,
        )
        return to_stage_result(discovery)
