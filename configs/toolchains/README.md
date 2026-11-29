# Toolchain definitions

Each file is one compiler people can select.

## Zero-edit local LLVM (no YAML)

```bash
csfarm run database/sqlite@3.53 --flags baseline --skip-perf \
  --cc /path/to/llvm/bin/clang --cxx /path/to/llvm/bin/clang++
```

Or `CSFARM_CC` / `CSFARM_CXX`. Shell `CC=` / `CXX=` alone do **not** select the
AppFarm toolchain — they are ordinary build env vars after AppFarm has already
chosen compilers.

## Add a durable toolchain

1. Copy `clang.yaml` → `<id>.yaml` in this directory.
2. Set `cc` / `cxx` or absolute `cc_path` / `cxx_path` (+ optional `version_command`).
3. Edit **`configs/default.yaml`** → `toolchains.enabled`:

```yaml
toolchains:
  default: clang
  enabled:
    - clang
    - gcc
    # - aocc
    # - custom-clang
    # - my-llvm
```

4. Or define inline under `toolchains.define` in `default.yaml` (no new file).

5. Check:

```bash
csfarm registries
csfarm plan database/sqlite --toolchain clang
```

`enabled: false` in a toolchain file keeps it on disk but out of the active list unless you also put its id in `toolchains.enabled`.

## Nix-pinned compilers (experimental)

See [`docs/NIX.md`](../../docs/NIX.md). Short path:

```bash
nix flake check
python3 scripts/emit_nix_toolchains.py   # writes nix-clang.yaml / nix-gcc.yaml
# add nix-clang / nix-gcc to configs/default.yaml → toolchains.enabled
csfarm plan database/sqlite --toolchain nix-clang
```
