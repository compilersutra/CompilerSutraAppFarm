# SPDX-License-Identifier: Apache-2.0

# Paper outline — CompilerSutra AppFarm (best-paper evidence bar)

**Target length:** 8–10 pages tool / artifact track (expandable to arXiv).  
**Venues:** LLVM Dev / EuroLLVM / CGO–ISSTA workshops → arXiv; upgrade after C2+C3.  
**Working title:** *CompilerSutra AppFarm: An Open Typed Corpus for Toolchain
and Flag Regression Testing*

Claims: [`CLAIMS.md`](CLAIMS.md). Non-goals: [`VISION.md`](VISION.md).

---

## Abstract (bullets → prose)

- Closed vendor farms answer “does this toolchain + flags still build real apps?”
- **AppFarm** opens that idea: typed OSS corpus + fetch→build→test→measure (`csfarm`).
- Flag overlays + `runner`/`isa`/`emulated` tags keep matrices comparable and honest.
- Evaluation: **tier-1** functional matrix (clang/gcc × baseline/optimize), sanitize
  differentials, case studies, separate Docker table, PERF.md timing.
- Artifact: pinned tag + `scripts/paper_eval.py`.

---

## 1. Introduction (~1 page)

Problem, gap (lit/torture vs versioned apps), contributions (farm, overlays,
honest results, tier-1 protocol), non-goals (not SPEC; not 115-support).

## 2. Related work (~0.75 page)

LLVM/GCC suites · SPEC/Phoronix · Docker CI matrices · closed vendor farms ·
single-project CI. Position AppFarm as *compiler/flag-first multi-app corpus*.

## 3. Design (~2 pages)

Corpus tree · overlay stack · pipeline · result schema · trust pyramid
(CI ⊂ tier-1 ⊂ catalog). Figures from [`ARCHITECTURE.md`](ARCHITECTURE.md).

## 4. Evaluation (~3–4 pages)

Fill **only** from harness output ([`paper-tables.md`](paper-tables.md)):

| Table | Content |
|-------|---------|
| T1 | Tier-1 correctness: clang/gcc × baseline/optimize |
| T2 | Failure taxonomy (build/test/dep/timeout) |
| T3 | Timing (wall or csperf) on 3–5 apps — tool id on every cell |
| T4 | Catalog breadth (descriptive) |
| T5 | Docker (or CI subset) — **separate**, never merged with host |
| Cases | ≥2 flag/toolchain stories with repro commands |

**Reproduce:**

```bash
python3 scripts/paper_eval.py --run
# sanitize differential (C1b):
python3 scripts/paper_eval.py --run --include-sanitize
```

## 5. Threats (~0.5 page)

Smoke vs functional · host≠container≠HW · alpha ABI · fetch pins · load noise on wall times.

## 6. Conclusion (~0.25 page)

Open farm for app-level toolchain testing; next: deeper tests, more ISAs, HW counters.

## Artifact appendix

Pin tag, `csfarm doctor`, `paper_eval.py --run`, expected `docs/paper-tables.md`.

See also: LaTeX under `papers/appfarm/`.
