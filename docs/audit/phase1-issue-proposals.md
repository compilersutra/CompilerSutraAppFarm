# Phase 1 Issue Proposals (upstream)

## [Recipes] Fix false-positive test results in libpng
Problem: a failed or missing pngtest can be recorded as PASS.
Reproduction: run Tier-1 libpng with a broken pngtest binary; report still shows pass.
Scope: recipe test command and runner result handling.
Acceptance: missing/failed pngtest yields FAIL; run.json contains failing command and exit code.

## [Batch] Avoid merging stale reports in fresh runs
Problem: batch_run auto-merges existing report even without --continue.
Reproduction: rerun with same --report path; stale entries persist.
Scope: scripts/batch_run.py report loading/merge logic.
Acceptance: fresh run starts empty unless --continue; unit test covers both paths.

## [Recipes] Use isolated temporary directories
Problem: openssl/curl/nginx/make use static /tmp paths; concurrent runs collide.
Reproduction: run two Tier-1 cells on same agent.
Scope: four recipes.
Acceptance: unique temp dirs per run; no shared static /tmp; parallel cells safe.

## [Reporting] Add JUnit XML support
Problem: no machine-readable test results for Jenkins.
Reproduction: inspect archived artifacts; only JSON/MD available.
Scope: csfarm report and/or batch_run output.
Acceptance: JUnit XML generated and archived by Jenkins; schema valid.

## [Runner] Distinguish compiler failures from infrastructure failures
Problem: build/test failures mixed with missing tools, timeouts, fetch errors, env problems.
Reproduction: failed run report lacks failure category.
Scope: runner status taxonomy and report schema.
Acceptance: distinct categories in output and Jenkins summary.
