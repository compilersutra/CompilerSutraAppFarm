# SPDX-License-Identifier: Apache-2.0

# Claim ladder

Falsifiable claims for CompilerSutra AppFarm. Prefer this over catalog size.

| Rung | You may claim | Evidence required |
|------|---------------|-------------------|
| **C0** | Open typed farm exists | Public repo, `csfarm`, typed `apps/` catalog |
| **C1** | Tier-1 toolchain/flag correctness on host | Full clang/gcc × baseline/optimize matrix green; tests are **functional** (not version-only) |
| **C1b** | Flag presets matter | Same apps under sanitize (or other non-baseline); taxonomy of breaks/skips |
| **C2** | Multi-runner honesty | Separate host vs Docker (vs QEMU) tables; every `run.json` has `runner` / `isa` / `emulated` |
| **C3** | Publishable timing | [`PERF.md`](PERF.md) protocol; N repeats; each number tagged `tool: csfarm` or `csperf` |
| **Case** | Farm is useful | ≥2 short regression stories with exact `csfarm run …` repro |
| **Art** | Reproducible | Pinned tag + `python3 scripts/paper_eval.py --run` regenerates paper tables |

## Do not claim

- Full-catalog (115) upstream correctness
- Host green ⇒ Docker/QEMU/HW green
- Wall-clock / QEMU ⇒ hardware counters or silicon perf
- Production support / stable 1.0 recipe ABI

## Current target

Best-paper evidence aims for **C1 + C1b + Case + Art**, then **C2** and **C3**.
Regenerate tables with [`scripts/paper_eval.py`](../scripts/paper_eval.py).
See [`paper-outline.md`](paper-outline.md) and [`VISION.md`](VISION.md).
