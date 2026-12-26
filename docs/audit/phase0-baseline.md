# Phase 0 Baseline Audit

## Environment
- Python 3.12.16 (uv-managed), aarch64 macOS
- `csfarm doctor`: all required checks pass; catalog 116 apps; clang/gcc compile ok
- Optional tools absent: autoreconf, meson, nasm, qemu-aarch64, csperf, hipcc, csrun, nix

## Baseline counts
- Total apps: 116 (app.json)
- Recipes: 154 (recipe.json across versions)
- Tier-1 apps: 14 (all declared `functional`)
- Heuristic test strength across all recipes: 104 functional-ish, 50 version-only (smoke-ish), 0 empty

## Tests
- `pytest -m "not integration"`: 55 passed, 3 deselected
- `csfarm validate-recipe --tier1`: 14 ok

## Jenkins
- Existing root `Jenkinsfile` present: PR/recipes/tier1-matrix/nightly/sanitize/docker/full-farm modes
- Reuses csfarm/scripts; no separate Jenkins implementation

## Test execution
- Command: `pytest -q -m "not integration"`
- Collected: 58, passed: 55, deselected: 3, failed: 0, skipped: 0

## Test-strength classification
- Declared Tier-1 `test_strength`: all 14 apps `functional` (configs/tier1.yaml)
- Heuristic classification across 154 recipes: 104 functional-ish, 50 version-only
- `functional-ish` is heuristic only; not verified functional coverage

## Tier-1 per-app classification (declared)
- All 14 Tier-1 apps declared `functional`; see configs/tier1.yaml

## Jenkins validation status
- Root `Jenkinsfile` exists and passes static review
- Jenkins/Groovy execution not yet validated in this environment

## Platform requirements
- Current OpenSSL/Lua recipes require Linux AMD64

## Known reliability issues
- libpng false-green fallback
- four static /tmp paths (openssl, curl, nginx, make)
- stale batch report merging in scripts/batch_run.py
- missing cache locking on cache/sources/
- missing JUnit output

## Historical vs local artifacts
- docs/tier1-matrix.md and papers are historical documentation; local run artifacts not present in this checkout

## Gaps / manual ops
- Tier-1 apps with platform-hardcoded recipes: openssl (`linux-x86_64`), lua (`make ... linux`) -> require linux-amd64 agents
- Static `/tmp/csfarm-*` paths in openssl/curl/nginx/make recipes -> sequential cells only
- No FetchStage cache lock on `cache/sources/`
- `scripts/batch_run.py` auto-merges existing report without `--continue`
- 50 recipes heuristic version-only; need classification review
- Optional tooling gaps (autoreconf, meson, nasm, qemu, csperf, nix) limit some apps/sanitizers/perf
