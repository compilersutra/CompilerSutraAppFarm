# SPDX-License-Identifier: Apache-2.0

# Paper tables (generated)

Generated: `2026-11-06T14:24Z` by `scripts/paper_eval.py`.
Host: `aitr` · `Linux 7.0.0-38-generic` · `x86_64`
clang: `Ubuntu clang version 18.1.3 (1ubuntu1)`
gcc: `gcc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0`
C1 gate: `PASS`

Do not merge host and Docker rows. Timing rows must keep `tool` labels.

## T1 — Tier-1 correctness (host)

| App | Strength | clang×baseline | clang×optimize | gcc×baseline | gcc×optimize |
|-----|----------|------------|------------|------------|------------|
| database/sqlite@3.53 | functional | PASS | PASS | PASS | PASS |
| compression/zstd@1.5.6 | functional | PASS | PASS | PASS | PASS |
| compression/zlib@1.3.1 | functional | PASS | PASS | PASS | PASS |
| compression/xz@5.6.2 | functional | PASS | PASS | PASS | PASS |
| crypto/openssl@3.4.0 | functional | PASS | PASS | PASS | PASS |
| networking/curl@8.11.1 | functional | PASS | PASS | PASS | PASS |
| systems/redis@8.10 | functional | PASS | PASS | PASS | PASS |
| graphics/libpng@1.6.44 | functional | PASS | PASS | PASS | PASS |
| systems/bash@5.2.37 | functional | PASS | PASS | PASS | PASS |
| systems/make@4.4.1 | functional | PASS | PASS | PASS | PASS |
| systems/git@2.47.1 | functional | PASS | PASS | PASS | PASS |
| networking/nginx@1.27.3 | functional | PASS | PASS | PASS | PASS |
| languages/lua@5.4.7 | functional | PASS | PASS | PASS | PASS |
| media/ffmpeg@9.0 | functional | PASS | PASS | PASS | PASS |

## T2 — Failure taxonomy (host T1 cells)

No failures in loaded host T1 reports.

## T3 — Timing (optional)

| App | Toolchain | Flags | tool | method | median_s | n |
|-----|-----------|-------|------|--------|---------:|--:|
| database/sqlite@3.53 | clang | baseline | csfarm | wall_clock | 0.000574 | 5 |
| compression/zstd@1.5.6 | clang | baseline | csfarm | wall_clock | 0.001043 | 3 |
| languages/lua@5.4.7 | clang | baseline | csfarm | wall_clock | 0.000454 | 1 |
| systems/bash@5.2.37 | clang | baseline | csfarm | wall_clock | 0.000529 | 1 |
| compression/zlib@1.3.1 | clang | baseline | csfarm | wall_clock | 0.000724 | 3 |

## T4 — Catalog breadth (descriptive, not validated)

| Type | # apps |
|------|-------:|
| compression | 7 |
| crypto | 4 |
| database | 9 |
| editors | 3 |
| graphics | 7 |
| hpc | 4 |
| languages | 6 |
| libraries | 26 |
| media | 11 |
| networking | 9 |
| security | 2 |
| systems | 20 |
| tools | 7 |

## C1b — Sanitize differential (host, CI subset)

| App | clang×sanitize | gcc×sanitize |
|-----|----------------|--------------|
| database/sqlite@3.53 | PASS | FAIL |
| compression/zstd@1.5.6 | PASS | FAIL |
| compression/zlib@1.3.1 | FAIL | FAIL |
| systems/bash@5.2.37 | FAIL | FAIL |
| systems/make@4.4.1 | PASS | FAIL |
| systems/git@2.47.1 | PASS | FAIL |
| languages/lua@5.4.7 | PASS | PASS |

## T5 — Docker runner (separate claim; do not merge with T1)

runner=`docker` isa=`x86_64` emulated=`False` toolchain=`clang` flags=`baseline`

| App | Result |
|-----|--------|
| database/sqlite@3.53 | PASS |
| compression/zstd@1.5.6 | PASS |
| compression/zlib@1.3.1 | PASS |
| systems/bash@5.2.37 | FAIL |
| systems/make@4.4.1 | PASS |
| systems/git@2.47.1 | PASS |
| languages/lua@5.4.7 | PASS |

## Regenerate

```bash
python3 scripts/paper_eval.py --run
python3 scripts/paper_eval.py --run --include-sanitize
python3 scripts/paper_eval.py --timing
```
