# Tanjiro Phase 2E Remediation Design

## Findings
1. Fixed /tmp paths in some recipes (apps/*/versions/*/recipe.json).
2. Fetch cache no confirmed locking (src/csfarm/resolve.py cache_root).
3. Shared default batch report path (scripts/batch_run.py --report default).
4. No global cleanup implementation.
5. Environment isolation not proven.
6. Recipe concurrency unknown.

## Remediation plan (run-identity first, maintainer review only)
A. Unique run-scoped workspace: resolve.py run dir per run; impact: none; tests: lifecycle/concurrency.
B. Fetch cache locking + atomic publication + checksum verification + interrupted-download recovery + partial-entry protection: resolve.py/backends.py; impact: potential perf; tests: concurrent fetch.
C. Run-scoped reports: batch_run.py; impact: explicit --report; tests: stale report.
D. Cleanup (ownership boundaries; never delete diagnostic evidence or shared cache entries; retention rules): resolve.py/run_artifact.py; impact: preserves evidence; tests: failure/interruption.
E. Environment isolation: resolve.py/runners.py; impact: env overlay; tests: env isolation.
F. Concurrent recipe tests: tanjiro tests; impact: none; tests: concurrent fixtures.

## Protected-file note
batch_run.py/resolve.py/run_artifact.py/reports.py are open-PR files; design only, no edits.
