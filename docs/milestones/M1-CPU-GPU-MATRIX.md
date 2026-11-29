# Milestone M1 — CPU × GPU matrix (contracts → first HIP E2E)

**Status:** In progress  
**Design:** [`../DESIGN-CPU-GPU-MATRIX.md`](../DESIGN-CPU-GPU-MATRIX.md)  
**GitHub:** *(create after `gh auth login` — title: `M1: CPU × GPU matrix`)*  
**Invariant:** Never execute CPU and report HIP. Missing GPU → `UNAVAILABLE`, not pass.

## Goal

One app identity; matrix axis `backend`; schema v2 `targets`; Backend Contract; one CPU+HIP E2E before catalog growth.

## Issues (track here; mirror to GitHub when auth works)

| ID | Title | Phase | Status |
|----|-------|-------|--------|
| M1-01 | Normative design: backend≠runner≠device, contracts, merge rules, fallback ban | P0 | done |
| M1-02 | Schema/models: `app.backends[]`, `recipe.targets`, `matrix.backends`, result tags | P0 | done |
| M1-03 | Recipe resolver: targets authoritative; array replace; JobSpec + identity/env | P0 | done |
| M1-04 | CLI `--backend` + `matrix-plan` emits concrete backends (no farm `gpu` alias) | P0 | done |
| M1-05 | Golden fixtures: CPU-only + CPU+HIP recipe load/resolve tests | P0 | done |
| M1-06 | BackendReady L0–L3 + UNAVAILABLE gate on `csfarm run` (no CPU fallback) | P2 | done |
| M1-07 | Build fingerprint + cache lock (shared when fingerprint matches) | P2 | todo |
| M1-08 | csperf measurement scope/type/provenance wiring from farm PerfStage | P3 | todo |
| M1-09 | First dual-backend app (CPU+HIP) + equivalence — `hpc/saxpy@0.1.0` | P4 | **done** — host check: CPU + HIP both passed (`./scripts/check_saxpy_dual.sh`) |
| M1-10 | GPU lab matrix config + nightly policy (no PR gate) | P5 | todo |

## Acceptance (milestone done)

1. CPU-only recipes unchanged.  
2. Dual-target recipe resolves distinct test/perf per `--backend`.  
3. `matrix-plan` includes `backend`.  
4. One HIP cell either **PASSED** on real device or **UNAVAILABLE** with readiness evidence — never silent CPU fallback.  
5. Design doc normative sections match implementation.

## Non-goals (this milestone)

- CUDA / Metal  
- Vulkan/csrun required path  
- Large `apps/gpu/` catalog  
- GPU blocking PR CI  
