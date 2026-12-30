# M2-04: ADB Device Discovery & Selection

Status: implemented. Discover and classify ADB devices via
`adb devices -l` and select an eligible device — **without** performing any
workload execution (that is M2-05).

This establishes the distinction the M2 roadmap calls out as foundational:
**an unavailable device is not a failed application execution.** It introduces
no new `run.json` schema and changes no host-runner behaviour.

---

## 1. Scope

### In scope (M2-04)
- Discover devices with `adb devices -l` (read-only).
- Classify states: `device` (online+authorized / eligible), `offline`,
  `unauthorized`, and other non-ready states (`recovery`, `sideload`, `usb`,
  `authorizing`, legacy `no permissions`).
- Auto-select exactly one eligible device; error clearly on zero or multiple.
- Validate an explicit `--serial` is present **and** online+authorized.
- Capture metadata available from `adb devices -l`: serial (masked in human
  output), model, product, device, transport_id, usb.
- Opt-in read-only enrichment of manufacturer / Android release / SDK / ABI via
  `adb shell getprop` (off by default; these are not in `-l` output).
- Distinguish missing adb, command errors, timeouts, and malformed output.

### Out of scope (later / other)
- M2-05: push/install/execute on the device, transport-failure → `FAILED`,
  deadline → `TIMEOUT`.
- NDK cross-compilation (M2-02), artifact validation (M2-03).
- Any change to host-runner behaviour or `run.json` schema v2.

---

## 2. Design

### 2.1 Discovery command
```
adb devices -l
```
Real output shape (this repo's Realme Pad RMP2102, Android 11 / SDK 30, arm64-v8a):
```
List of devices attached
OZPBJZNBWOUOPZPF       device usb:1-1 product:RMP2102 model:RMP2102 device:RE54C1L1 transport_id:1
```

The parser (`_parse_line` / `_extract_kv` in `src/csfarm/adb_devices.py`) handles
the modern whitespace-separated `key:value` form and the older `key=value`
/ chained `k=v:k=v` / comma forms. A line is a valid device only if its state
token is a recognized adb state; otherwise it is skipped and, if it is the only
content, the result is flagged `malformed_output` (never a phantom device).

### 2.2 State classification
| adb state | `AdbState` | eligible? | outcome when no selection |
|---|---|---|---|
| `device` | DEVICE | yes | auto-select if exactly one |
| `offline` | OFFLINE | no | contributes to `no_online_device` |
| `unauthorized` | UNAUTHORIZED | no | contributes to `no_online_device` |
| `authorizing`/`recovery`/`sideload`/`usb`/`no permissions` | OTHER | no | same |

### 2.3 Selection logic (`discover_adb_devices`)
1. Resolve the adb binary (`--adb` or `PATH`). Missing → `UNAVAILABLE / adb_missing`.
2. Run `adb devices -l` under a bounded timeout (default 15 s). Timeout →
   `UNAVAILABLE / adb_timeout`. OS/error → `UNAVAILABLE / adb_command_error`.
3. Parse output. Garbage with no valid device lines → `UNAVAILABLE / malformed_output`.
   Empty/header-only → `UNAVAILABLE / no_devices`. Non-zero exit with no devices →
   `UNAVAILABLE / adb_command_error`. Non-zero exit **with** devices → still use
   them and note the exit in the detail (does not mask a valid device).
4. Selection:
   - explicit `--serial`:
     - not found → `NEEDS_SELECTION / unknown_serial` (lists eligible serials)
     - found but not eligible → `NEEDS_SELECTION / not_online_and_authorized`
     - found and eligible → `OK / selected`
   - no `--serial`:
     - exactly one eligible → `OK / single` (selected)
     - multiple eligible → `NEEDS_SELECTION / multiple_online` (lists them; tells
       the user to pass `--serial`)
     - zero eligible → `UNAVAILABLE / no_online_device` (lists devices and states)

### 2.4 Result types & existing abstractions
- `AdbDevice` (serial, state, metadata, optional props, `eligible`,
  `serial_masked`, `as_dict`).
- `AdbDiscovery` (status, reason, detail, devices, selected, adb_path,
  `as_dict`).
- `to_stage_result()` bridges to the repo's existing `StageResult`/`StageStatus`:
  `OK → OK`, `UNAVAILABLE → UNAVAILABLE`, `NEEDS_SELECTION → FAILED` with a
  `pass --serial` directive (StageStatus has no needs-selection value).
- `AdbDiscoveryStage` is a `Stage` for pipeline use (not wired into the default
  run pipeline, so host behaviour is unchanged).

### 2.5 Bounded execution & safety
- Every adb call uses `subprocess.run(..., capture_output=True, text=True,
  timeout=<bounded>, check=False)`; timeout and OS errors are caught and mapped
  to distinct reasons — no hang, no silent failure.
- Serials are sensitive: default human output **masks** them (`…<last4>`, fully
  masked if ≤8 chars). Full serials appear only in the structured result and
  explicit `--json` machine mode (needed for `--serial` scripting).
- Optional props enrichment is read-only `getprop`, off by default, best-effort
  (a missing/empty prop yields `None`, not an error), and never changes status.

### 2.6 CLI (`csfarm devices`)
```
csfarm devices [--serial S] [--adb PATH] [--timeout SEC]
               [--include-props] [--json]
```
Exit codes: `0` = ready/selected; `2` = unavailable (missing adb / no devices /
no eligible / timeout / command error / malformed); `3` = needs selection
(multiple online, or an invalid/unusable `--serial`).

Default human output masks serials; `--json` prints full serials (machine mode).

---

## 3. Example discovery results

### 3.1 Single eligible device (human, masked)
```
$ csfarm devices
READY (single): using …PZPF (RMP2102)
                        ADB devices (single)
┌───────────┬───────────┬──────────┬────────┬──────────┬──────┬───────────┐
│ Serial    │ State     │ Eligible │ Model  │ Product  │ USB  │ Transport │
├───────────┼───────────┼──────────┼────────┼──────────┼──────┼───────────┤
│ …PZPF    │ device    │ yes      │ RMP2102│ RMP2102  │ 1-1  │ 1         │
└───────────┴───────────┴──────────┴────────┴──────────┴──────┴───────────┘
Selected: …PZPF
```

### 3.2 With read-only metadata (`--include-props`)
```
$ csfarm devices --include-props
READY (single): using …PZPF (RMP2102)
... columns: Manufacturer=realme  Release=11  SDK=30  ABI=arm64-v8a ...
```

### 3.3 Machine mode (`--json`, full serials)
```json
{
  "status": "ok",
  "reason": "single",
  "detail": "using …PZPF (RMP2102)",
  "adb_available": true,
  "adb_path": "/usr/bin/adb",
  "devices": [
    {
      "serial": "OZPBJZNBWOUOPZPF",
      "state": "device",
      "eligible": true,
      "usb": "1-1",
      "product": "RMP2102",
      "model": "RMP2102",
      "device": "RE54C1L1",
      "transport_id": "1",
      "manufacturer": "realme",
      "release": "11",
      "sdk": "30",
      "abi": "arm64-v8a"
    }
  ],
  "selected": { "...": "same device, full serial" }
}
```

### 3.4 Multiple eligible, no selection → needs selection (exit 3)
```
$ csfarm devices
NEEDS SELECTION (multiple_online): 2 online+authorized devices (…AAAA, …BBBB);
pass --serial <serial> to select one
```

### 3.5 Only an offline device → unavailable (exit 2)
```
$ csfarm devices
UNAVAILABLE (no_online_device): no online+authorized device; found 1 device(s)
in non-ready states: …CCCC=offline
```

### 3.6 Invalid explicit serial → needs selection (exit 3)
```
$ csfarm devices --serial BOGUS0000
NEEDS SELECTION (unknown_serial): serial …0000 not found; online+authorized: …PZPF
```

---

## 4. Acceptance-criteria report

Requirements and how each is met (with the test that covers it). All tests use
mocked subprocess responses; no physical phone is required in CI.

| # | Requirement | Implementation | Test |
|---|---|---|---|
| 1 | Discover via `adb devices -l` | `discover_adb_devices` runs `[adb, "devices", "-l"]` | `test_single_online_device_selected`, `test_multiple_online_needs_selection` |
| 2 | Classify: none→UNAVAILABLE, offline→UNAVAILABLE, unauthorized→UNAVAILABLE, one online→select, multiple online w/o selection→clear error | state map + selection logic in `discover_adb_devices` | `test_no_devices`, `test_offline_device_unavailable`, `test_unauthorized_device_unavailable`, `test_single_online_device_selected`, `test_multiple_online_needs_selection` |
| 3 | Explicit serial selection | `selected_serial` param / `--serial` | `test_explicit_serial_selection`, `test_multiple_online_with_explicit_selection_ok` |
| 4 | Validate selected serial is online+authorized | eligible check on the matched device | `test_invalid_serial_not_online_and_authorized`, `test_explicit_serial_selection` |
| 5 | Capture metadata (serial masked in public logs, model/product/device/transport/usb; optional manufacturer/release/sdk/abi) | `AdbDevice` fields + `mask_serial` + opt-in `_read_props` | `test_single_online_device_selected`, `test_mask_serial`, `test_read_props_enrichment`, `test_as_dict_masks_by_default_full_with_flag` |
| 6 | Missing adb & command errors distinct | `adb_missing` / `adb_command_error` reasons | `test_adb_missing`, `test_command_error_no_devices_nonzero_exit`, `test_adb_oserror_is_command_error` |
| 7 | Bounded subprocess, no indefinite hang | `subprocess.run(timeout=..., check=False)`; `ADB_TIMEOUT_SEC` default 15; timeout → `adb_timeout` | `test_adb_timeout`, `test_adb_run_is_bounded_and_no_check`, `test_default_timeout_is_bounded` |
| 8 | Structured results via existing abstractions | `AdbDevice`/`AdbDiscovery` + `to_stage_result` → `StageResult`/`StageStatus` + `AdbDiscoveryStage` | `test_to_stage_result_ok/unavailable/needs_selection_is_failed`, `test_adb_discovery_stage_returns_stage_result` |

Required test matrix (all present and passing):
ADB missing (`test_adb_missing`), No devices (`test_no_devices`), Offline
(`test_offline_device_unavailable`), Unauthorized (`test_unauthorized_device_unavailable`),
One online (`test_single_online_device_selected`), Multiple online
(`test_multiple_online_needs_selection`), Explicit serial (`test_explicit_serial_selection`),
Invalid serial (`test_invalid_serial_unknown`,
`test_invalid_serial_not_online_and_authorized`), ADB timeout (`test_adb_timeout`),
Malformed output (`test_malformed_output`).

### Preservation & regression
- M2-01 contracts intact: `KNOWN_RUNNERS` still includes `adb`; `StageStatus`
  unchanged (`TIMEOUT`/`UNAVAILABLE` from M2-01); no host-runner changes.
- `run.json` schema v2 untouched (discovery is a separate command, not a run
  artifact).
- Complete fast suite (`pytest tests/ -m 'not integration' --ignore=tests/stack`):
  **174 passed, 1 failed** — the single failure is the pre-existing,
  unrelated `test_failure_attr.py::test_failure_object_schema_shape` (expects a
  `failure` key absent from `run.schema.json`; reproduces on clean `main`).
  No M2-04 regressions.

---

## 5. Notes for M2-05 (executor)
- `AdbDiscovery.status == OK` with a `selected` device is the green light to
  execute; `UNAVAILABLE` vs `NEEDS_SELECTION` let the executor distinguish
  "no usable device" from "operator must pick/repair" without conflating either
  with a failed application run.
- Transport failures during execution and deadlines remain M2-05 concerns and map
  to `StageStatus.FAILED`/`TIMEOUT` respectively — unchanged from M2-01.
