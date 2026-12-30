# M2-05: ADB Execution (push/run a command or binary on a device)

Status: implemented (executor + `csfarm adb-run` CLI). Integration into the main
run pipeline / `run.json` provenance is an **extension point** for M2-06/M2-08;
this is a self-contained executor. Reuses M2-04 discovery/selection and M2-01
statuses unchanged.

This establishes the second half of the unavailable-vs-failed distinction:
**a device that is online+authorized but then fails to run the workload is
FAILED, and a deadline exceeded is TIMEOUT — never UNAVAILABLE.**

---

## 1. Scope

### In scope (M2-05)
- Execute a remote command directly (`--command`) **or** push a local binary and
  run it (`--binary`), on a selected device, under a bounded deadline.
- Confirm eligibility via M2-04 discovery **before** execution. Not
  online+authorized at start → `UNAVAILABLE` (never a silent fallback).
- Push is best-effort executable (`chmod +x`; `adb push` may not set the bit).
- Classify: `OK` (exit 0), `FAILED` (non-zero exit **or** transport failure
  after start), `TIMEOUT` (deadline exceeded), `UNAVAILABLE` (not eligible at
  start / missing adb / setup could not reach the device).
- Bound captured stdout/stderr per stream (`EXEC_OUTPUT_LIMIT = 8000` default).
- Mask serials in human output; full serial only in structured/JSON output.
- Bridge to `StageResult`/`StageStatus` (`to_stage_result`) and provide
  `AdbExecutionStage` (a `Pipeline` stage — **not** in the default pipeline).

### Out of scope (later / other)
- Pipeline integration and `run.json` provenance (M2-06/M2-08).
- Install of APKs / app-side orchestration beyond pushing+running a binary.
- Any change to host-runner behaviour or the frozen `run.json` schema v2.

---

## 2. Design

### 2.1 Flow (`execute_on_device` in `src/csfarm/adb_exec.py`)
1. Resolve `adb` (`--adb` or `PATH`); missing → `UNAVAILABLE`.
2. Discover/select via M2-04 (`discover_adb_devices`). Not OK / no selection →
   `UNAVAILABLE` with the discovery reason.
3. Build the on-device argv:
   - `--binary`: `adb -s <serial> push <local> <dest>` (dest default
     `/data/local/tmp/<name>`, or `--remote-path`), then best-effort
     `adb -s <serial> shell chmod +x <dest>`; exec argv = `[dest, *args]`.
     Push failure: re-check the device; still unavailable → `UNAVAILABLE`
     (`device unavailable during setup`), else `FAILED` (`adb push failed`).
   - `--command`: exec argv = `[*remote_command, *args]`.
4. Execute under the deadline:
   `adb -s <serial> shell <shell-joined argv>` with `timeout`.
   - `subprocess.TimeoutExpired` → `TIMEOUT`.
   - `OSError`/`SubprocessError` after start → `FAILED` (`transport/launch failure`).
5. Classify the result: exit 0 → `OK`; non-zero with a transport marker in the
   output → `FAILED` (`transport/device failure`, `transport_error=True`);
   non-zero otherwise → `FAILED` (`workload exited non-zero`).

### 2.2 Why a single quoted string for `adb shell`
`adb shell <args...>` lets the device shell re-parse space-joined arguments,
mangling multi-word ones (e.g. `sh -c "exit 3"`). `_shell_join` POSIX-quotes
each argument and passes **one** string, preserving the intended argv:

```
_adb_run([adb, "-s", serial, "shell", _shell_join(exec_cmd)], timeout=timeout)
# _shell_join(["sh","-c","exit 3"]) -> 'sh' '-c' 'exit 3'
```

`_shell_quote` escapes embedded single quotes as `'\''`.

### 2.3 Status ↔ exit code ↔ CLI mapping
| outcome | `StageStatus` | adb-run exit code |
|---|---|---|
| exit 0 | `OK` | 0 |
| non-zero / transport after start | `FAILED` | 1 |
| not eligible at start / missing adb / setup unavailable | `UNAVAILABLE` | 2 |
| deadline exceeded | `TIMEOUT` | 3 |

`adb-run` requires exactly one of `--binary` / `--command` (else exit 2 with an
error). `--command`/`--args` are single strings parsed with `shlex` (see 2.4).

### 2.4 CLI
```
csfarm adb-run [--serial S] [--adb PATH]
               (--binary LOCAL [--remote-path DEST] | --command "CMD ...")
               [--args "EXTRA ..."] [--timeout SEC] [--json]
```
- `--command` / `--args` are single strings parsed with `shlex.split` (e.g.
  `--command "sh -c 'exit 3'"`). This sidesteps a typer 0.30.1 limitation where
  `list[str]` options do not consume multiple tokens; the string form is the
  standard `adb shell "cmd"` interface and handles quoting correctly.
- Human output masks the serial (`…PZPF`); `--json` emits the full serial
  (`as_dict(mask_serials=False)`).
- `AdbExecutionStage` / `to_stage_result` bridge to the pipeline contract but
  are not wired into the default pipeline yet (M2-06/08).

### 2.5 Constants
- `EXEC_TIMEOUT_SEC = 60` (default deadline), `PUSH_TIMEOUT_SEC = 60`,
  `EXEC_OUTPUT_LIMIT = 8000` chars per stream.

---

## 3. Examples (real device: Realme Pad RMP2102, Android 11/SDK 30, arm64-v8a)

```console
$ csfarm adb-run --serial OZPBJZNBWOUOPZPF --command "echo hello world"
OK (…PZPF): executed successfully (exit 0)
hello world

$ csfarm adb-run --serial OZPBJZNBWOUOPZPF --command "sh -c 'exit 3'"
FAILED (…PZPF): workload exited non-zero (exit 3)
$ echo $?
1

$ csfarm adb-run --serial OZPBJZNBWOUOPZPF --command "sh -c 'sleep 6'" --timeout 2
TIMEOUT (…PZPF): execution exceeded 2s deadline
$ echo $?
3

$ csfarm adb-run --serial BOGUS0000 --command "echo x"
UNAVAILABLE (…0000): device not usable for execution (unknown_serial): ...
$ echo $?
2
```

Push+run a local binary (executable bit ensured):
```console
$ printf '#!/bin/sh\necho pushed-ok\n' > /tmp/t.sh && chmod +x /tmp/t.sh
$ csfarm adb-run --serial OZPBJZNBWOUOPZPF --binary /tmp/t.sh
OK (…PZPF): executed successfully (exit 0)
pushed-ok
```

---

## 4. Acceptance criteria

- [x] `OK` / `FAILED` / `TIMEOUT` / `UNAVAILABLE` all produced and correctly
      mapped to exit codes 0/1/3/2 (real-device smoke + mocked tests).
- [x] Transport failure **after** start → `FAILED` (not `UNAVAILABLE`);
      unavailability **before** start → `UNAVAILABLE` and never executes.
- [x] Push failure classified (`FAILED` if device still eligible, `UNAVAILABLE`
      if the device dropped during setup).
- [x] Output bounded; serial masked in human output, full in `--json`.
- [x] Quoting preserves multi-word args (`sh -c '...'`).
- [x] `to_stage_result` / `AdbExecutionStage` bridge to the M2-01 contract
      (not in the default pipeline).
- [x] Mocked suite: `tests/test_adb_exec.py` (19 tests) covers the matrix,
      quoting, truncation, masking, push failure, and the ValueError guards.

## 5. Known limitations / notes
- `--command`/`--args` are single strings parsed by `shlex` (typer list-option
  limitation); quote the whole command when it contains spaces/metachars.
- `AdbExecutionStage` is not wired into the default pipeline; integration and
  `run.json` provenance are deferred to M2-06/M2-08.
- `adb push` may not set the executable bit; `chmod +x` is best-effort (its
  failure does not fail the push, but a non-executable remote file will surface
  as a workload `FAILED`).