#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run / aggregate tier-1 matrix evidence for the paper (T1–T5 + C1 gate)."""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from csfarm.tier1_guard import functional_violations, load_tier1  # noqa: E402

BATCH = ROOT / "scripts" / "batch_run.py"
TIER1_MATRIX = ROOT / "scripts" / "tier1_matrix.py"
REPORT_DIR = ROOT / "results" / "batch"
PAPER_TABLES = ROOT / "docs" / "paper-tables.md"
TIER1_MD = ROOT / "docs" / "tier1-matrix.md"


def _report_path(toolchain: str, flags: str, *, runner: str = "host") -> Path:
    if runner == "host":
        return REPORT_DIR / f"tier1-{toolchain}-{flags}.json"
    return REPORT_DIR / f"tier1-{runner}-{toolchain}-{flags}.json"


def _run_batch(
    toolchain: str,
    flags: str,
    *,
    runner: str = "host",
    ci: bool = False,
    skip_perf: bool = True,
) -> Path:
    out = _report_path(toolchain, flags, runner=runner)
    cmd = [
        sys.executable,
        str(BATCH),
        "--tier1",
        "--toolchain",
        toolchain,
        "--flags",
        flags,
        "--runner",
        runner,
        "--report",
        str(out),
    ]
    if ci:
        cmd.append("--ci")
    if skip_perf:
        cmd.append("--skip-perf")
    print("+", " ".join(cmd), flush=True)
    # Continue the matrix even if a cell is red — C1 gate is decided at the end.
    rc = subprocess.call(cmd, cwd=str(ROOT))
    if rc != 0:
        print(f"warning: batch exited {rc} for {out.name}", flush=True)
    if not out.is_file():
        raise SystemExit(f"missing report after batch: {out}")
    return out


def _load_report(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _cell(results: dict, key: str) -> str:
    entry = results.get(key)
    if not entry:
        return "—"
    if entry.get("ok") is True:
        return "PASS"
    if entry.get("ok") is False:
        return "FAIL"
    return "—"


def _fail_class(entry: dict) -> str:
    if err := entry.get("error"):
        low = str(err).lower()
        if "timeout" in low:
            return "timeout"
        if "dep" in low or "not found" in low:
            return "missing_dep"
        return "exception"
    for st in entry.get("pipeline") or []:
        if st.get("status") != "failed":
            continue
        name = str(st.get("name") or "")
        detail = str(st.get("detail") or "").lower()
        if name == "fetch":
            return "fetch"
        if name == "build":
            return "configure" if "configure" in detail else "build"
        if name == "test":
            return "test"
        if "timeout" in detail:
            return "timeout"
        return name or "failed"
    return "unknown"


def _compiler_banner(cc: str) -> str:
    try:
        out = subprocess.check_output([cc, "--version"], text=True, timeout=30)
        return out.splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError):
        return f"{cc}: unavailable"


def _catalog_type_counts() -> list[tuple[str, int]]:
    counts: Counter[str] = Counter()
    for app_json in (ROOT / "apps").glob("*/*/app.json"):
        counts[app_json.parent.parent.name] += 1
    return sorted(counts.items(), key=lambda x: x[0].casefold())


def _emit_tables(
    *,
    buckets: dict[tuple[str, str], dict],
    tier1: dict,
    sanitize_buckets: dict[tuple[str, str], dict] | None,
    docker_report: dict | None,
    timing: list[dict] | None,
    gate_ok: bool,
) -> tuple[str, int]:
    apps = tier1["apps"]
    matrix = tier1.get("matrix") or {}
    toolchains = matrix.get("toolchains") or ["clang", "gcc"]
    presets = matrix.get("presets") or ["baseline", "optimize"]
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ")

    lines: list[str] = [
        "# SPDX-License-Identifier: Apache-2.0",
        "",
        "# Paper tables (generated)",
        "",
        f"Generated: `{now}` by `scripts/paper_eval.py`.",
        f"Host: `{platform.node()}` · `{platform.system()} {platform.release()}` · "
        f"`{platform.machine()}`",
        f"clang: `{_compiler_banner('clang')}`",
        f"gcc: `{_compiler_banner('gcc')}`",
        f"C1 gate: `{'PASS' if gate_ok else 'FAIL'}`",
        "",
        "Do not merge host and Docker rows. Timing rows must keep `tool` labels.",
        "",
        "## T1 — Tier-1 correctness (host)",
        "",
    ]

    header = "| App | Strength |"
    sep = "|-----|----------|"
    keys: list[tuple[str, str]] = []
    for tc in toolchains:
        for fl in presets:
            keys.append((tc, fl))
            header += f" {tc}×{fl} |"
            sep += "------------|"
    lines.extend([header, sep])

    missing_or_fail = 0
    for a in apps:
        key = f"{a['id']}@{a['version']}"
        strength = a.get("test_strength", "?")
        row = f"| {key} | {strength} |"
        for tc, fl in keys:
            rep = buckets.get((tc, fl), {})
            cell = _cell(rep.get("results") or {}, key)
            if cell != "PASS":
                missing_or_fail += 1
            row += f" {cell} |"
        lines.append(row)

    lines.extend(["", "## T2 — Failure taxonomy (host T1 cells)", ""])
    tax: Counter[str] = Counter()
    examples: dict[str, str] = {}
    for (tc, fl), rep in buckets.items():
        for key, entry in (rep.get("results") or {}).items():
            if entry.get("ok") is False:
                cls = _fail_class(entry)
                tax[cls] += 1
                examples.setdefault(cls, f"{key} ({tc}×{fl})")
    if not tax:
        lines.append("No failures in loaded host T1 reports.")
    else:
        lines.extend(["| Class | Count | Example |", "|-------|------:|---------|"])
        for cls, n in sorted(tax.items(), key=lambda x: (-x[1], x[0])):
            lines.append(f"| {cls} | {n} | {examples.get(cls, '')} |")

    lines.extend(["", "## T3 — Timing (optional)", ""])
    if timing:
        lines.extend(
            [
                "| App | Toolchain | Flags | tool | method | median_s | n |",
                "|-----|-----------|-------|------|--------|---------:|--:|",
            ]
        )
        for row in timing:
            lines.append(
                f"| {row.get('app')} | {row.get('toolchain')} | {row.get('flags')} | "
                f"{row.get('tool')} | {row.get('method')} | {row.get('median_s')} | "
                f"{row.get('n')} |"
            )
    else:
        lines.append(
            "_Not run in this generation. Use `paper_eval.py --timing` "
            "(wall-clock `tool: csfarm` unless csperf is present)._"
        )

    lines.extend(["", "## T4 — Catalog breadth (descriptive, not validated)", ""])
    lines.extend(["| Type | # apps |", "|------|-------:|"])
    for typ, n in _catalog_type_counts():
        lines.append(f"| {typ} | {n} |")

    if sanitize_buckets:
        lines.extend(["", "## C1b — Sanitize differential (host, CI subset)", ""])
        lines.extend(
            ["| App | clang×sanitize | gcc×sanitize |", "|-----|----------------|--------------|"]
        )
        subset_ids = set(tier1.get("ci_subset") or [])
        for a in apps:
            if subset_ids and a["id"] not in subset_ids:
                continue
            key = f"{a['id']}@{a['version']}"
            c = _cell(
                (sanitize_buckets.get(("clang", "sanitize")) or {}).get("results") or {},
                key,
            )
            g = _cell(
                (sanitize_buckets.get(("gcc", "sanitize")) or {}).get("results") or {},
                key,
            )
            lines.append(f"| {key} | {c} | {g} |")

    if docker_report is not None:
        subset = set(tier1.get("ci_subset") or [])
        lines.extend(
            [
                "",
                "## T5 — Docker runner (separate claim; do not merge with T1)",
                "",
                f"runner=`{docker_report.get('runner')}` isa=`{docker_report.get('isa')}` "
                f"emulated=`{docker_report.get('emulated')}` "
                f"toolchain=`{docker_report.get('toolchain')}` "
                f"flags=`{docker_report.get('flags')}`",
                "",
                "| App | Result |",
                "|-----|--------|",
            ]
        )
        for a in apps:
            if subset and a["id"] not in subset:
                continue
            key = f"{a['id']}@{a['version']}"
            lines.append(f"| {key} | {_cell(docker_report.get('results') or {}, key)} |")

    lines.extend(
        [
            "",
            "## Regenerate",
            "",
            "```bash",
            "python3 scripts/paper_eval.py --run",
            "python3 scripts/paper_eval.py --run --include-sanitize",
            "python3 scripts/paper_eval.py --timing",
            "```",
            "",
        ]
    )
    return "\n".join(lines), missing_or_fail


def _collect_timing(tier1: dict) -> list[dict]:
    from csfarm.resolve import FarmSession

    session = FarmSession(ROOT, ROOT / "configs" / "default.yaml")
    pick = [
        "database/sqlite",
        "compression/zstd",
        "languages/lua",
        "systems/bash",
        "compression/zlib",
    ]
    id_to_ver = {a["id"]: a["version"] for a in tier1["apps"]}
    rows: list[dict] = []
    for app_id in pick:
        ver = id_to_ver.get(app_id)
        if not ver:
            continue
        target = f"{app_id}@{ver}"
        print(f"[timing] {target}", flush=True)
        try:
            job = session.run(
                target,
                toolchain_id="clang",
                preset_name="baseline",
                skip_test=False,
                skip_perf=False,
                runner="host",
            )
        except Exception as exc:  # noqa: BLE001
            rows.append(
                {
                    "app": target,
                    "toolchain": "clang",
                    "flags": "baseline",
                    "tool": "error",
                    "method": str(exc)[:80],
                    "median_s": "",
                    "n": 0,
                }
            )
            continue
        median: float | str = ""
        tool = "csfarm"
        method = "wall_clock"
        n = 0
        if job.result_dir:
            cpath = Path(job.result_dir) / "csperf.json"
            if cpath.is_file():
                data = json.loads(cpath.read_text(encoding="utf-8"))
                tool = str(data.get("tool") or tool)
                method = str(
                    data.get("method")
                    or data.get("mode")
                    or method
                )
                if data.get("median_sec") is not None:
                    median = round(float(data["median_sec"]), 6)
                    n = int(data.get("repeat_runs") or 0)
                else:
                    samples = (
                        data.get("samples_sec")
                        or data.get("samples")
                        or data.get("seconds")
                        or []
                    )
                    if isinstance(samples, list) and samples:
                        nums = sorted(float(x) for x in samples)
                        median = round(nums[len(nums) // 2], 6)
                        n = len(nums)
        rows.append(
            {
                "app": target,
                "toolchain": "clang",
                "flags": "baseline",
                "tool": tool,
                "method": method,
                "median_s": median,
                "n": n,
            }
        )
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "paper-timing.json").write_text(
        json.dumps({"rows": rows}, indent=2) + "\n", encoding="utf-8"
    )
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", action="store_true", help="Run host T1 matrix (4 batches)")
    ap.add_argument(
        "--include-sanitize",
        action="store_true",
        help="Also run sanitize on ci_subset (C1b)",
    )
    ap.add_argument(
        "--docker-report",
        default="",
        help="Existing batch report.json tagged runner=docker for T5",
    )
    ap.add_argument(
        "--timing",
        action="store_true",
        help="Run short wall-clock timing on a few tier-1 apps (writes T3)",
    )
    ap.add_argument("--out", default=str(PAPER_TABLES))
    ap.add_argument("--skip-guard", action="store_true")
    args = ap.parse_args()

    tier1 = load_tier1(ROOT / "configs" / "tier1.yaml")
    if not args.skip_guard:
        bad = functional_violations(ROOT, ROOT / "configs" / "tier1.yaml")
        if bad:
            print("Functional guard failed:", file=sys.stderr)
            for line in bad:
                print(f"  {line}", file=sys.stderr)
            return 2

    matrix = tier1.get("matrix") or {}
    toolchains = list(matrix.get("toolchains") or ["clang", "gcc"])
    presets = list(matrix.get("presets") or ["baseline", "optimize"])

    report_paths: list[Path] = []
    if args.run:
        for tc in toolchains:
            for fl in presets:
                report_paths.append(_run_batch(tc, fl))
    else:
        for tc in toolchains:
            for fl in presets:
                p = _report_path(tc, fl)
                if p.is_file():
                    report_paths.append(p)

    buckets: dict[tuple[str, str], dict] = {}
    for path in report_paths:
        rep = _load_report(path)
        buckets[(str(rep.get("toolchain") or "clang"), str(rep.get("flags") or "baseline"))] = rep

    sanitize_buckets: dict[tuple[str, str], dict] = {}
    if args.include_sanitize:
        for tc in toolchains:
            if args.run:
                path = _run_batch(tc, "sanitize", ci=True)
            else:
                path = _report_path(tc, "sanitize")
                if not path.is_file():
                    continue
            sanitize_buckets[(tc, "sanitize")] = _load_report(path)

    docker_report = _load_report(Path(args.docker_report)) if args.docker_report else None
    timing_rows = _collect_timing(tier1) if args.timing else None

    # Merge timing from sidecar if aggregating without --timing
    if timing_rows is None:
        side = REPORT_DIR / "paper-timing.json"
        if side.is_file():
            timing_rows = json.loads(side.read_text(encoding="utf-8")).get("rows")

    if report_paths:
        subprocess.check_call(
            [
                sys.executable,
                str(TIER1_MATRIX),
                *[f"--report={p}" for p in report_paths],
                f"--out={TIER1_MD}",
            ],
            cwd=str(ROOT),
        )

    expected = len(toolchains) * len(presets)
    text, missing = _emit_tables(
        buckets=buckets,
        tier1=tier1,
        sanitize_buckets=sanitize_buckets or None,
        docker_report=docker_report,
        timing=timing_rows,
        gate_ok=False,
    )
    gate_ok = missing == 0 and len(buckets) >= expected
    text, missing = _emit_tables(
        buckets=buckets,
        tier1=tier1,
        sanitize_buckets=sanitize_buckets or None,
        docker_report=docker_report,
        timing=timing_rows,
        gate_ok=gate_ok,
    )
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"Wrote {args.out} (missing_or_fail_cells={missing}, reports={len(buckets)})")
    if not gate_ok:
        print("C1 gate FAIL: need PASS on every tier-1 cell for all toolchain×preset reports.")
        return 1
    print("C1 gate PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
