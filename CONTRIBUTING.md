# Contributing to CompilerSutra AppFarm

Thanks for helping grow the farm. This repo is an **alpha** compiler-testing
harness — small, reviewable changes beat large drive-by recipe dumps.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
pytest
```

First-run and local-compiler notes: [`docs/GETTING-STARTED.md`](docs/GETTING-STARTED.md).

## Add an app in one PR

1. Create `apps/<type>/<app>/app.json` (id, display_name, default_version, license).
2. Add `apps/<type>/<app>/versions/<ver>/recipe.json` — see [`docs/RECIPE.md`](docs/RECIPE.md).
   Minimum: `source` + `build`; prefer a short deterministic `test`.
3. Write a version `README.md` stating whether the test is **functional** or **smoke**.
4. Validate:

   ```bash
   csfarm validate-recipe <type>/<app>@<ver>
   csfarm plan <type>/<app>@<ver> --flags baseline
   csfarm run <type>/<app>@<ver> --flags baseline --skip-perf
   ```

5. Prefer release **archives** when git bootstrap is painful; do not commit
   `cache/`, `work/`, `results/`, or local `tools/` build trees.
6. Do **not** add apps only to grow catalog size. Prefer workloads that expose
   compiler behavior (opts, sanitizers, language features, cross-build pain).

### Recipes checklist

- [ ] `source.url` + `ref` (or `kind: archive` / `local`) resolve
- [ ] Build system matches upstream (`cmake` / `configure` / `meson` / `make` / `custom`)
- [ ] Test does not need network, root, or long `make check` unless intentional
- [ ] Perf workload matches the smoke (or is disabled)
- [ ] License noted in `app.json` / version README

### Tier-1

Trusted-core apps live in [`configs/tier1.yaml`](configs/tier1.yaml). Tests must be
**functional** (not version-only). Validate the set:

```bash
csfarm validate-recipe --tier1
```

**Promotion into tier-1** (open a focused PR):

1. Recipe test is functional (round-trip / eval / config check) — passes `tier1_guard` heuristics.
2. Green on host: `csfarm run <id>@<ver> --flags baseline --skip-perf` under **clang** and **gcc**.
3. Add an entry to `configs/tier1.yaml` (`test_strength: functional`); optionally `ci_subset` if cheap enough for PR CI.
4. Do not promote smoke-only or flaky/network-dependent apps.

## Add a toolchain

1. Copy [`configs/toolchains/clang.yaml`](configs/toolchains/clang.yaml) → `configs/toolchains/<id>.yaml`.
2. Set `cc` / `cxx` or absolute `cc_path` / `cxx_path` (+ optional `version_command`).
3. Add the id to `toolchains.enabled` in [`configs/default.yaml`](configs/default.yaml).
4. Check:

   ```bash
   csfarm registries
   csfarm plan database/sqlite --toolchain <id>
   ```

One-shot try without a YAML file: `csfarm run … --cc /path/to/clang --cxx /path/to/clang++`
(or `CSFARM_CC` / `CSFARM_CXX`). See [`configs/toolchains/README.md`](configs/toolchains/README.md).

## Code changes

- Python **3.11+**, type-friendly, match existing `csfarm` style
- Run `pytest` and `ruff check src tests` before opening a PR
- Keep commits focused; no Cursor/AI co-author trailers

## Security

See [`SECURITY.md`](SECURITY.md). Do not file public issues for vulnerabilities.

## License

By contributing, you agree your changes are under the Apache License 2.0.
