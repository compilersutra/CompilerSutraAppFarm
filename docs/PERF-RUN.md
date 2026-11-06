# SPDX-License-Identifier: Apache-2.0

# Perf run log (C3)

Protocol: [`PERF.md`](PERF.md). Numbers without a `tool` label are invalid.

## Machine

| Field | Value |
|-------|-------|
| Host | `aitr` (see `docs/paper-tables.md` header) |
| OS | Linux 7.0.0-38-generic |
| ISA | x86_64 |
| Runner | `host` |
| Emulated | `false` |
| Tool | `csfarm` / `method: wall_clock` (`hardware_counters: false`) |
| Load note | Lab workstation; not an isolated quiet chamber |

## Command

```bash
python3 scripts/paper_eval.py --timing
# sidecar: results/batch/paper-timing.json → docs/paper-tables.md T3
```

## Snapshot (clang × baseline, wall-clock)

| App | median_s | n |
|-----|---------:|--:|
| database/sqlite@3.53 | 0.000574 | 5 |
| compression/zstd@1.5.6 | 0.001043 | 3 |
| languages/lua@5.4.7 | 0.000454 | 1 |
| systems/bash@5.2.37 | 0.000529 | 1 |
| compression/zlib@1.3.1 | 0.000724 | 3 |

These are **not** hardware-counter scores. Prefer tier-1 over the full catalog.
