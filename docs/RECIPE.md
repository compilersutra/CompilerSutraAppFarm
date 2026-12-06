# SPDX-License-Identifier: Apache-2.0

# Recipe authoring

A version lives at `apps/<type>/<name>/versions/<ver>/recipe.json`.
Schema: [`schemas/recipe.schema.json`](../schemas/recipe.schema.json).

## Minimum

```json
{
  "version": "1.0.0",
  "source": { "kind": "archive", "url": "https://example.com/app-1.0.0.tar.gz", "ref": "" },
  "build": { "system": "configure", "args": [] },
  "test": { "command": ["./app", "--version"], "timeout_sec": 60 }
}
```

## Source

| `kind` | When |
|--------|------|
| `git` (default) | `url` + `ref` (tag/commit). Submodules are fetched shallow. |
| `archive` | Release tarball. Prefer this when git needs autotools bootstrap or baseruby. |
| `local` | Path relative to the version dir (e.g. `"url": "tree"`) — used by in-tree apps like `hpc/saxpy`. |

## Dual backend (`targets`)

Most apps are CPU-only. For the same app under CPU and a GPU backend:

1. Set `backends: ["cpu", "hip"]` (concrete names only — not `gpu`) in `app.json`.
2. Use `schema_version: 2` and a `targets` map in `recipe.json` with per-backend `build` / `test` / `perf` overrides.
3. Run with `csfarm run <app>@<ver> --backend cpu` or `--backend hip`.
4. If readiness fails (no HIP runtime/device), the cell is **UNAVAILABLE** — AppFarm does **not** silently fall back to CPU under a HIP label.

Example: `apps/hpc/saxpy/`. Normative contracts: [`DESIGN-CPU-GPU-MATRIX.md`](DESIGN-CPU-GPU-MATRIX.md).

## Build systems

`cmake` · `configure` · `make` · `meson` · `custom` (`commands` is a list of argv lists).

Keep builds CI-friendly: no network after fetch, no `sudo`, no full `make check` unless that is the point.

## Test

- **Functional** (tier-1): round-trip, eval, or `nginx -t` with a local prefix.
- **Smoke**: `--version` / artifact `test -f` — say so in the version README.
- Timeouts: 30–120s for smoke; longer only if the binary is slow to start.

## Perf

`perf.csperf.workload` should do a little work, not only `--version`, when you care about timing.
Without `csperf` on `PATH`, AppFarm writes **wall-clock** samples (`tool: csfarm`, `hardware_counters: false`).
That is not a hardware performance claim. See [PERF.md](PERF.md).

## Checklist

- [ ] `csfarm plan type/name@version --flags baseline` resolves
- [ ] `csfarm run type/name@version --flags baseline --skip-perf` is green
- [ ] Do not commit `cache/`, `work/`, or `results/`
