# Tanjiro Phase 1 Discovery Report

## A. Existing AppFarm architecture
- CLI entry `csfarm.cli` with commands list/show/plan/run/flags/registries/matrix-plan/validate-recipe/doctor/compare/report/stack.
- Pipeline ResolveFlags → Fetch → Build → Test → Perf.

## B. Existing test coverage
- 55 unit tests pass (`pytest -m "not integration"`), 3 deselected.
- Integration tests skipped by default.

## C. Missing black-box coverage
- No external CLI black-box suite; only unit tests.

## D. Recipe validation inventory
- 116 apps, 154 recipes, 14 Tier-1, 50 heuristic version-only.

## E. Failure-injection matrix
- Not yet implemented; runner classifies FAILED but no injection tests.

## F. Reporting verification matrix
- JSON reports and new JUnit XML; no automated consistency check.

## G. Isolation and reproducibility matrix
- Static /tmp paths partially fixed; fetch cache lock missing.

## H. GCC/Clang compatibility matrix
- Clang/GCC compile smoke; platform-specific recipes (openssl, lua).

## I. Proposed Tanjiro directory structure
- `tanjiro/` package with L0-L5 tests, not yet created.

## J. GitHub Actions architecture
- Existing `.github/workflows` present; Jenkinsfile root present.

## K. Security risks
- PR code untrusted; minimal permissions needed.

## L. Implementation milestones
- Phase 1 discovery complete; await approval before Phase 2.

## M. Estimated execution cost
- Tier-1 matrix ~4 cells; full farm expensive.

## N. Protected files
- 9 files under open PR review (recipes, scripts/batch_run.py, reports.py, resolve.py, run_artifact.py).
