# SPDX-License-Identifier: Apache-2.0

# Getting started

Minimal path for a compiler developer who wants to try AppFarm with a local
toolchain. Details and non-goals: [`VISION.md`](VISION.md), claim ladder:
[`CLAIMS.md`](CLAIMS.md).

## Supported / experimental / planned

| Status | What |
|--------|------|
| **Supported** | Linux host; `clang` / `gcc` on `PATH`; `csfarm plan` / `run`; Docker **tool** images (amd64) |
| **Experimental** | Nix-pinned toolchains ([`NIX.md`](NIX.md)); HIP / `hpc/saxpy`; `--runner` labels beyond `host` |
| **Planned** | qemu-user **execution** (today the label is metadata only); HW runner; full farm from Docker scratch |
| **Not claimed** | Windows; macOS CI; host green ⇒ Docker/QEMU green |

## Install (Linux)

```bash
git clone https://github.com/compilersutra/CompilerSutraAppFarm.git
cd CompilerSutraAppFarm
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
csfarm doctor
```

Smoke one Tier-1 app:

```bash
csfarm run database/sqlite@3.53 --flags baseline --skip-perf
```

## Local LLVM / Clang (zero catalog edits)

Point at your build without editing YAML:

```bash
csfarm run database/sqlite@3.53 --flags baseline --skip-perf \
  --cc /path/to/llvm/bin/clang \
  --cxx /path/to/llvm/bin/clang++
```

Or:

```bash
export CSFARM_CC=/path/to/llvm/bin/clang
export CSFARM_CXX=/path/to/llvm/bin/clang++
csfarm run database/sqlite@3.53 --flags baseline --skip-perf
```

If only `--cc` / `CSFARM_CC` is set, AppFarm derives `clang++` / `g++` from the name.

**Note:** shell `CC=` / `CXX=` alone do **not** select the AppFarm toolchain. Use
`--cc` / `CSFARM_*` or a durable entry under `configs/toolchains/` (see
[`../configs/toolchains/README.md`](../configs/toolchains/README.md)).

## Paper / claim artifact path

Aggregate existing tier-1 batch reports (no rebuild):

```bash
python3 scripts/paper_eval.py
```

Regenerate host C1 matrix (expensive; needs clang + gcc):

```bash
python3 scripts/paper_eval.py --run
```

## Docker (tool images)

```bash
./scripts/docker_matrix.sh build
./scripts/docker_matrix.sh run ubuntu run database/sqlite@3.53 --flags baseline --skip-perf
```

Host batch remains the primary full-matrix path.
