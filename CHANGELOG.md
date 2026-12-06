# Changelog

All notable changes to CompilerSutra AppFarm are documented here.

Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
This project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `--cc` / `--cxx` and `CSFARM_CC` / `CSFARM_CXX` for zero-edit local compilers
- `run.json` schema_version 2 provenance (timestamp, host, farm git SHA, stages,
  measurement_type, source checksum); runner-isolated result paths; timestamped copies
- `csfarm validate-recipe` (+ `--tier1`); `schemas/run.schema.json`
- [`docs/GETTING-STARTED.md`](docs/GETTING-STARTED.md) supported/experimental/planned matrix
- PR CI `build-test` job: tier-1 CI subset on every patch; nightly full toolchain×flags matrix

## [0.1.2] — 2026-11-06

### Added

- Claim ladder [`docs/CLAIMS.md`](docs/CLAIMS.md); best-paper outline + generated
  [`docs/paper-tables.md`](docs/paper-tables.md) via `scripts/paper_eval.py`
- Tier-1 functional guards (`csfarm.tier1_guard` + pytest)
- Redis PING/SET/GET test; ffmpeg lavfi functional test; sqlite 3.53 fossil archive
- `fastmath` preset (`-ffast-math`); `optimize` is `-O3` only
- Case studies, PERF-RUN log, LaTeX skeleton under `papers/appfarm/`
- `scripts/docker_tier1.sh` for separate Docker T5 reports

### Evidence (host)

- C1: tier-1 clang/gcc × baseline/optimize all PASS (functional)
- C1b: sanitize CI-subset differentials recorded
- C3: wall-clock timing rows tagged `tool: csfarm`

## [0.1.1] — 2026-11-01

### Added

- Tier-1 trusted core: `configs/tier1.yaml`, `batch_run.py --tier1` / `--ci`
- Functional tests for most tier-1 recipes (round-trip / eval / config check)
- `.github/workflows/tier1.yml` (CI subset + nightly full)
- `docs/tier1-matrix.md` + `scripts/tier1_matrix.py`
- `runner` / `isa` / `emulated` on plan/run JSON and batch reports (`--runner` / `--isa`)
- Weekly Docker ubuntu `registries` smoke workflow
- QEMU user-mode notes in `docker/README.md`
- `csfarm doctor`, `compare`, and `report` (markdown/HTML dashboard)
- Recipe authoring (`docs/RECIPE.md`) and perf methodology (`docs/PERF.md`)

### Fixed

- Host smoke recipes: ruby (release tarball), libffi (release archive + `.libs`),
  nginx (local prefix + pid/error_log), rsync (`--disable-zstd`)
- `csfarm.runner_meta` works without `compilersutra-perf` installed
- Timed `csperf.json` tagged with `method` / `hardware_counters` / runner; real
  `csperf` used when installed
- `SECURITY.md`, `CODEOWNERS`, PR template, PyPI-oriented `project.urls` /
  classifiers; tier-1 full nightly is best-effort (`continue-on-error`)

### Known limitations (alpha)

- Many recipes use **smoke** tests, not full upstream suites
- Docker sample `csfarm run` works; full in-image farm rebuilds are incomplete
- QEMU user-mode is metadata + docs, not a proven 5-app aarch64 matrix
- No PyPI upload yet (`pip install -e .` from the repo)

[0.1.1]: https://github.com/compilersutra/CompilerSutraAppFarm/releases/tag/v0.1.1

## [0.1.0] — 2026-09-18

### Added

- `csfarm` CLI: `list`, `registries`, `flags`, `plan`, `run`, `matrix-plan`
- Catalog of **115** OSS apps under `apps/<type>/<app>/versions/...`
- Flag overlay composer (all → preset → type → app → recipe → CLI)
- Fetch/build/test/perf pipeline with archive + git sources
- `scripts/batch_run.py` green/red batch report
- Docker distro images: Ubuntu, Debian, Fedora, Arch (`scripts/docker_matrix.sh`)
- Unit tests for catalog ordering, overlays, and toolchain config
- Docs: README, ARCHITECTURE, RELEASE, VISION, CONTRIBUTING
- Docker entrypoint marks host-mounted `/farm` as git `safe.directory`

### Known limitations (alpha)

- Many recipes use **smoke** tests (artifact/`--version`), not full upstream suites
- Host batch is the validated path; Docker sample `csfarm run` works with
  the entrypoint; full in-image farm rebuilds are still incomplete
- `database/mongodb` recipe builds mongo-c-driver, not full `mongod`
- Arm64 image cross-build requires extra buildx/QEMU setup on amd64 hosts

[0.1.0]: https://github.com/compilersutra/CompilerSutraAppFarm/releases/tag/v0.1.0
