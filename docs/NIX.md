# SPDX-License-Identifier: Apache-2.0

# Nix + AppFarm

Nix pins compilers and build tools. **csfarm** still owns the farm: recipes,
flag overlays, functional tests, runner-tagged results, and compare/report.

```text
flake.nix  →  nix-clang / nix-gcc paths  →  csfarm --toolchain nix-clang
   (env)           (toolchain YAML)              (matrix / recipes / gates)
```

## One-time setup

**Preferred (system Nix, needs sudo once):** [nixos.org/download](https://nixos.org/download/)
with `experimental-features = nix-command flakes`.

**No sudo (this machine):** rootless [nix-portable](https://github.com/DavHau/nix-portable)
in `tools/bin/` — `emit_nix_toolchains.py` writes wrappers under `tools/nix-cc/`
so csfarm can call compilers even when `/nix` is not host-visible.

```bash
# if using nix-portable:
export PATH="$PWD/tools/bin:$PATH"

nix flake check
python3 scripts/emit_nix_toolchains.py
```

3. Enable in `configs/default.yaml`:

   ```yaml
   toolchains:
     enabled:
       - clang
       - gcc
       - nix-clang
       - nix-gcc
   ```

4. Use like any other toolchain:

   ```bash
   csfarm registries
   csfarm plan database/sqlite --toolchain nix-clang
   csfarm run database/sqlite --toolchain nix-clang --flags baseline --skip-perf
   ```

Generated files (`configs/toolchains/nix-*.yaml`, `tools/nix-cc/`) are
gitignored — store paths are machine-local. Re-run emit after `nix flake update`.
Keep `flake.lock` in git so everyone resolves the same nixpkgs.

## Custom compiler (Abhishek’s point)

Add your compiler as a flake package, emit a toolchain YAML with `cc_path` /
`cxx_path`, put its id in `toolchains.enabled`. It is then a matrix input for
csfarm — same as clang/gcc. The flake does **not** replace tier-1 functional
gates or PERF.md honesty.

## What `nix flake check` proves

| Check | Meaning |
|-------|---------|
| `clang-version` / `gcc-version` | Pinned compilers run |
| *(not covered)* | AppFarm tier-1 matrix, sanitize, Docker vs host |

For the farm matrix, keep using `scripts/tier1_matrix.py` / `paper_eval.py`.
