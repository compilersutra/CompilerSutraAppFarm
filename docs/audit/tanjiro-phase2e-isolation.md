# Tanjiro Phase 2E.1 Isolation Evidence

## Added tests
- test_stale_report_isolation: verifies run B cannot see run A report in separate temp workspaces.
- test_tempdir_created_on_exit: verifies workspace directory lifecycle.

## Results
- Tanjiro: 12 passed
- Full non-integration: 67 passed, 3 deselected

## Limitations
- Uses temp fixtures only; does not run AppFarm full execution or fetch cache.
- Concurrency, cache locking, cleanup after failure not implemented.

## Concurrency
- test_concurrent_cli_isolated: two parallel real CLI invocations.
- Proves CLI runs complete and produce same version output.
- Limitations: not full recipe execution; fetch cache not tested.

## Pipeline audit
- Pipeline: ResolveFlags → Fetch → Build → Test → Perf in resolve.py/runners.py.
- Shared state candidates: cache_root default under results, batch report default results/batch/report.json, static /tmp paths in some recipes.
- Fetch cache locking not found in source grep.
- Report path is configurable via --report; batch default may be shared.
- Environment mutation: build/test env dicts; no workspace-level isolation found.

## Risks
- Concurrent runs sharing default cache/report can collide.
- Fetch cache locking absent/unclear.

## Assessment
No production concurrency claims made. No protected files modified.

## Lifecycle
- test_workspace_lifecycle_success: workspace creation and artifact write.
- test_workspace_lifecycle_failure_cleanup: exception propagates after workspace creation.
- Limitations: no automatic cleanup deletion implemented; no production API.

## Final risk matrix (2E.4)
- Workspace allocation: uses per-run result_dir/plan; partially confirmed safe.
- Temp files: some recipes use /tmp fixed (partially fixed); not all audited.
- Fetch cache: cache_root under results; locking not found; risk not tested.
- Reports: --report default results/batch/report.json; stale risk exists.
- Cleanup: no global cleanup implementation; not tested for interruption.
- Environment: per-run env dicts; global isolation not proven.
- Concurrency: CLI version concurrent OK; recipe concurrency unknown.
- Production fixes: add fetch cache lock, unique report/workspace per run, cleanup on interruption.

## Assessment
No production concurrency safety claim. No protected files modified.
