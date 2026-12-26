# Sentinel Phase A Architecture Design

## Repository inventory
- CLI: csfarm.cli (list, show, plan, run, flags, registries, matrix-plan, validate-recipe, doctor, compare, report, stack, toolchains)
- Core: resolve.FarmSession, runners, models, patterns, run_artifact, reports, runner_meta
- Tanjiro: tanjiro/runner.py, workspaces.py, tests

## Boundaries
- Sentinel consumes public CLI interfaces; does not duplicate execution.
- Tanjiro owns execution; Sentinel verifies.

## Proposed Sentinel structure
- sentinel/discovery.py
- sentinel/inventory.py
- sentinel/verify.py
- sentinel/report.py

## Status
Phase A only. Awaiting approval before Phase B.
