# SPDX-License-Identifier: Apache-2.0

# Design: CPU × GPU matrix for the same apps

**Status:** Normative (M1 in progress)  
**Milestone:** [`milestones/M1-CPU-GPU-MATRIX.md`](milestones/M1-CPU-GPU-MATRIX.md)  
**Audience:** Implementers of AppFarm (`csfarm`) + Perf (`csperf` / optional `csrun`)  
**Goal:** One catalog identity per app; correctness and timing cells for **CPU and GPU** without forking the corpus.

**Hard invariants (enforced in code):** `backend` ≠ `runner` ≠ `device`; no farm `gpu` alias; never execute CPU and report HIP; matrix intersects `app.backends` (never invents).

---

## 1. Problem

Parallel / portable apps (FFT, BLAS-like, codecs with GPU paths, OpenCL/HIP ports) must answer:

> Does this toolchain + flag set still **build**, **run correctly**, and (optionally) **time** on **CPU and on GPU**?

Constraints:

- AppFarm owns **catalog, flags, fetch/build/test orchestration**.
- csperf owns **backend dispatch and measurement JSON**.
- csrun owns **Vulkan execute only** — not required for HIP/OpenCL/CPU.
- Catalog size must stay honest (CLAIMS.md): GPU green ≠ llvmpipe; wall-clock ≠ HW counters.

---

## 2. Design principles

1. **One app id** — `hpc/myfft`, never `hpc/myfft-cpu` + `gpu/myfft`.
2. **Matrix expands; recipes don’t duplicate** — add a first-class `backend` (device target) axis.
3. **Device-touching tests** — a GPU cell is green only if `test` exercises that backend.
4. **Skip ≠ pass** — missing ROCm/OpenCL/device → `SKIPPED` / `UNAVAILABLE`, never silent CPU pass labeled GPU.
5. **Evidence labels** — every `run.json` carries `backend`, `measurement_type`, `emulated`, `runner`, `isa`.
6. **No vendor stack in the farm** — farm does not ship CUDA/ROCm; it declares deps and probes readiness.
7. **csrun is optional** — only Vulkan cells may require it.

---

## 3. Architecture (ownership)

```text
┌─────────────────────────────────────────────────────────────────┐
│                         csfarm (AppFarm)                        │
│  catalog · overlays · Fetch/Build/Test · matrix-plan · results  │
│  resolves JobSpec = app × version × toolchain × flags × backend │
└────────────────────────────┬────────────────────────────────────┘
                             │ PerfStage handoff
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                     csperf (PerfTool)                           │
│  --backend cpu|hip|opencl|vulkan|gpu   · list-devices · JSON    │
└───────────────┬─────────────────────────────┬───────────────────┘
                │                             │ vulkan + YAML
                ▼                             ▼
         native CPU / HIP / OpenCL         csrun (optional)
```

| Concern | Owner | Non-goals |
|---------|-------|-----------|
| Typed app tree, flag overlays | AppFarm | Reimplement GPU runtimes |
| Build with clang/gcc (+ env for hipcc) | AppFarm BuildStage | Bundle ROCm/CUDA in flake by default |
| Correctness argv per backend | Recipe `targets.*` | Infer GPU from binary name |
| Timing / counters | csperf | Farm wall-clock sold as GPU kernel time |
| Vulkan dispatch | csrun via csperf | Farm calling csrun directly |

---

## 4. Core abstraction: `JobSpec` + `Target`

### 4.1 Matrix axes (ordered)

```text
app × version × toolchain × flag_preset × backend
```

Today (`matrix-plan`): app × toolchain × flags.  
**Add:** `backend` ∈ { `cpu`, `hip`, `opencl`, `vulkan`, … }.

Alias `gpu` is **csperf-only** (auto-route by input). Farm matrix jobs always emit a **concrete** backend.

### 4.2 Recipe: named targets (single source of truth)

Extend `recipe.json` (additive, backward compatible):

```json
{
  "version": "1.2.0",
  "source": { "kind": "archive", "url": "…", "ref": "" },
  "build": {
    "system": "cmake",
    "args": ["-DENABLE_CPU=ON", "-DENABLE_HIP=ON"]
  },
  "test": {
    "command": ["./build/bench", "--device", "cpu", "--smoke"],
    "timeout_sec": 120
  },
  "perf": {
    "csperf": {
      "enabled": true,
      "backend": "cpu",
      "workload": ["./build/bench", "--device", "cpu", "--iters", "20"]
    }
  },
  "targets": {
    "cpu": {
      "test": { "command": ["./build/bench", "--device", "cpu", "--smoke"] },
      "perf": {
        "csperf": {
          "backend": "cpu",
          "workload": ["./build/bench", "--device", "cpu", "--iters", "20"]
        }
      }
    },
    "hip": {
      "requires": ["hip", "device:gpu"],
      "test": { "command": ["./build/bench", "--device", "hip", "--smoke"] },
      "perf": {
        "csperf": {
          "backend": "hip",
          "workload": ["./build/bench", "--device", "hip", "--iters", "20"],
          "input": null
        }
      }
    }
  }
}
```

**Resolution rule:**

1. If `--backend B` and `targets.B` exists → merge target over base `test` / `perf.csperf`.
2. Else if `B == cpu` (or omitted) → use base `test` / `perf` (today’s recipes keep working).
3. Else → job **unavailable** (`no target for backend`).

`app.json` advertises capability (for matrix filtering):

```json
{
  "id": "hpc/myfft",
  "type": "hpc",
  "backends": ["cpu", "hip"],
  "perf_backend": "cpu",
  "default_version": "1.2.0"
}
```

Default when `backends` omitted: `["cpu"]`.

### 4.3 Config matrix

```yaml
# configs/default.yaml (additive)
matrix:
  toolchains: []
  flag_presets: [baseline, optimize]
  backends: [cpu]          # farm-wide default; GPU labs override
  # optional: backends_by_type / backends_by_app later
```

Lab overlay example `configs/matrix-gpu.yaml`:

```yaml
matrix:
  flag_presets: [baseline]
  backends: [cpu, hip]
```

---

## 5. Pipeline behavior

```text
ResolveFlags → Fetch → Build → [BackendReady?] → Test → Perf → Emit
```

### 5.1 Build

- **Default:** one build tree per `(app, version, toolchain, flags)`.
- **Cache key** does *not* include backend when build artifacts are shared (CPU+HIP from one CMake).
- **Exception:** if target sets `build.env` / `build.system` override (e.g. force `hipcc`), cache key **includes** backend → separate work dir.

### 5.2 BackendReady (new soft stage)

Before Test for non-CPU backends:

| Check | Mechanism |
|-------|-----------|
| Binary on PATH | `hipcc`, `csperf`, optional `csrun` |
| Device present | `csperf list-devices --backend <b>` → ≥1 non-emulated GPU when `requires: ["device:gpu"]` |
| Emulated only | If only llvmpipe/software → `SKIPPED` with `measurement_type: emulated` (never C3) |

Doctor gains optional probes: `hip`, `opencl`, `vulkan`, `csrun` (informational unless `--require-gpu`).

### 5.3 Test

- Run **target-specific** `test.command`.
- Failure → cell `FAILED` (correctness regression).
- Missing binary after build → `FAILED` (build didn’t produce GPU path).

### 5.4 Perf

- Prefer **csperf** when enabled and backend ≠ wall-clock-only policy.
- For `backend != cpu`: **do not** treat farm wall-clock of a host process as GPU kernel time; either:
  - **A (recommended):** skip farm wall-clock; only persist `csperf-native.json` metrics, or
  - **B:** keep wall-clock but tag `measurement_type: host_process` and never merge into GPU tables.
- Vulkan: csperf → csrun; if no csrun → `partial` / skip cell per policy (`CSPERF_VULKAN_VALIDATE_ONLY` ≠ pass).

### 5.5 Result identity

```text
results/run/<date>/<app>/<ver>/<toolchain>/<flags>/<backend>/
  run.json
  csperf.json            # farm summary
  csperf-native.json     # when csperf succeeded
  logs/
```

`run.json` required fields (additive):

```json
{
  "app_id": "hpc/myfft",
  "version": "1.2.0",
  "toolchain_id": "clang",
  "flags": "baseline",
  "backend": "hip",
  "runner": "host",
  "isa": "x86_64",
  "emulated": false,
  "measurement_type": "hardware",
  "stages": { "build": "ok", "test": "ok", "perf": "ok" }
}
```

Align `measurement_type` with csperf schema v2 vocabulary where possible: `hardware` | `emulated` | `static` | `unavailable` | `planned`.

---

## 6. CLI / UX

```bash
# Single cell
csfarm run hpc/myfft@1.2 --toolchain clang --flags baseline --backend cpu
csfarm run hpc/myfft@1.2 --toolchain clang --flags baseline --backend hip

# Plan expansion
csfarm matrix-plan --type hpc
# → jobs include "backend"

# GPU-capable apps only
csfarm list --backend hip

# Readiness
csfarm doctor            # CPU + optional GPU probes
csfarm doctor --require-gpu hip
```

`matrix-plan` job object:

```json
{
  "app": "hpc/myfft",
  "version": "1.2.0",
  "toolchain": "clang",
  "flags": "baseline",
  "backend": "hip"
}
```

Batch runners (`tier1_matrix.py` / future `gpu_matrix.py`) consume this JSON; no ad-hoc nested loops in scripts.

---

## 7. Claim ladder impact

| Rung | CPU×GPU meaning |
|------|-----------------|
| **C1** | Unchanged: CPU functional matrix |
| **C1g** (new) | Declared dual-backend apps: `cpu` + `hip` (or opencl) functional tests green on **real** devices |
| **C2** | Host vs Docker vs QEMU vs GPU host separated; `emulated` never mixed |
| **C3** | GPU timings only from csperf (HIP events / OpenCL measure / csrun Vulkan), protocol in PERF.md |

Do **not** extend C1 to “all catalog apps on GPU.”

---

## 8. Phased delivery

### P0 — Contract (1–2 days)

- Schema: `app.backends[]`, `recipe.targets`, `matrix.backends`
- CLI: `--backend`, `matrix-plan` emits backend
- Resolve merge rules + result path segment
- Docs: this file + RECIPE.md note
- Tests: cpu-only recipes unchanged; dual-target fixture

### P1 — Ready + honesty (2–4 days)

- BackendReady stage + doctor probes
- PerfStage policy for non-CPU (no fake GPU wall-clock)
- Skip/unavailable semantics in batch reports
- One dual-backend **tier-gpu** app (HIP preferred on AMD lab)

### P2 — Lab matrix (ongoing)

- `configs/matrix-gpu.yaml` + `scripts/gpu_matrix.py`
- Dashboard columns: backend, measurement_type
- Optional Vulkan cell behind `csrun` gate

### P3 — Out of scope for v1

- CUDA backend (blocked on csperf)
- Auto-generating GPU ports of CPU apps
- Shipping ROCm inside Nix flake as default
- Farm linking csrun directly (always via csperf)

---

## 9. Engineer checklist (implementation order)

1. Pydantic models + JSON Schema additive fields; golden fixtures.
2. `FarmSession.plan/run(..., backend=)` merge `targets[backend]`.
3. Result dir + `run.json` tags.
4. CLI `--backend` + matrix-plan.
5. BackendReady + doctor.
6. PerfStage measurement policy.
7. Land `apps/hpc/<dual>` or `apps/gpu/<bench>` with `backends: [cpu, hip]`.
8. CI: CPU cells only; GPU cells `allow_failure` / manual lab until doctor green.

---

## 10. Example cell table (what “done” looks like)

| app | toolchain | flags | backend | test | perf tool | claimable |
|-----|-----------|-------|---------|------|-----------|-----------|
| hpc/myfft | clang | baseline | cpu | smoke device=cpu | csperf cpu | C1 / C3* |
| hpc/myfft | clang | baseline | hip | smoke device=hip | csperf hip | C1g / C3* |
| hpc/myfft | clang | baseline | hip | — | skipped (no device) | unavailable |
| media/x264 | clang | baseline | cpu | smoke | csperf cpu | C1 |
| media/x264 | — | — | hip | — | no target | not in matrix |

\*C3 only with documented repeats + non-emulated device.

---

## 11. Decision summary

| Decision | Choice | Why |
|----------|--------|-----|
| Corpus shape | Single app id + `targets` | No fork; linguistic catalog stays clean |
| Matrix axis | Explicit `backend` | Matches how engineers think; scripts stay dumb |
| GPU execute | csperf (+ csrun if Vulkan) | Keep farm thin; reuse PerfTool |
| Missing device | Skip/unavailable | Honest CLAIMS |
| Default matrix | `backends: [cpu]` | Host CI unchanged |
| First GPU API | HIP (AMD lab) | Executable in csperf; matches RX 9060 XT |

---

## 12. Open questions (resolve in P0 review)

1. Should `backends` live only on `app.json`, or also overrideable in matrix YAML per type?
2. Soft-fail GPU in PR CI vs lab-only nightlies?
3. Share build dir across cpu/hip always, or opt-in `targets.*.build` isolation from day one?

**Recommendation:** (1) app.json advertises, matrix YAML intersects; (2) lab nightlies for GPU; (3) shared build by default, isolation only when target sets build override.
