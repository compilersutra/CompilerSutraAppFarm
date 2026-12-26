# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from csfarm import __version__
from csfarm.backends import BackendError
from csfarm.doctor import doctor_ok, run_doctor
from csfarm.patterns import OverlayKind
from csfarm.reports import (
    compare_reports,
    dashboard_markdown,
    load_report,
    write_dashboard,
)
from csfarm.resolve import FarmSession
from csfarm.runner_meta import detect_compiler_family, resolve_executable
from csfarm.stack.cli import stack_app

app = typer.Typer(
    name="csfarm",
    help="CompilerSutra AppFarm — LLVM/PyTorch-style registries, overlays, pipeline.",
    no_args_is_help=True,
)
app.add_typer(stack_app, name="stack")
console = Console()


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _session(config: Path | None) -> FarmSession:
    cfg = config or (_repo_root() / "configs" / "default.yaml")
    return FarmSession(_repo_root(), cfg)


@app.callback()
def main() -> None:
    """CompilerSutra AppFarm CLI."""


@app.command("version")
def version_cmd() -> None:
    """Print csfarm version."""
    console.print(__version__)


@app.command("toolchains")
def toolchains_cmd(config: Path | None = typer.Option(None, "--config", "-c")) -> None:
    """List toolchains, compiler paths and enabled status."""
    session = _session(config)
    table = Table(title="Toolchain registry")
    table.add_column("ID")
    table.add_column("Enabled")
    table.add_column("CC")
    table.add_column("CXX")
    table.add_column("Resolved")
    table.add_column("Family")
    table.add_column("Version")
    table.add_column("Identity")
    expected = {"gcc": "GNU GCC", "clang": "LLVM Clang", "aocc": "AOCC", "custom-clang": "LLVM Clang"}
    for tid, d in session.toolchain_details().items():
        version = ""
        try:
            proc = subprocess.run([str(d["cc"]), "--version"], capture_output=True, text=True, timeout=5)
            version = (proc.stdout or proc.stderr or "").strip().splitlines()[0][:60] if (proc.stdout or proc.stderr) else ""
        except (OSError, subprocess.SubprocessError):
            version = "unavailable"
        resolved = resolve_executable(str(d["cc"]))
        family = detect_compiler_family(str(d["cc"]))
        exp = expected.get(tid, "Unknown")
        if tid == "clang" and family in ("LLVM Clang", "Apple Clang"):
            status = "ok"
        else:
            status = "ok" if family == exp else "MISMATCH"
        table.add_row(
            tid,
            "yes" if d["in_enabled_list"] else "no",
            str(d["cc"]),
            str(d["cxx"]),
            resolved,
            family,
            version,
            status,
        )
    console.print(table)


@app.command("list")
def list_apps(
    type: str | None = typer.Option(None, "--type", "-t", help="Filter by type folder."),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """List apps from the app registry (linguistic order)."""
    session = _session(config)
    table = Table(title="App registry (linguistic)")
    table.add_column("ID")
    table.add_column("Type")
    table.add_column("Default")
    table.add_column("Versions")
    table.add_column("Display")
    refs = session.catalog.iter_apps(type)
    for ref in refs:
        table.add_row(
            ref.id,
            ref.type,
            ref.identity.default_version,
            ", ".join(ref.list_versions()),
            ref.identity.display_name or ref.name,
        )
    console.print(table)


@app.command("show")
def show_app(
    target: str = typer.Argument(..., help="type/name or type/name@version"),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Show app identity + selected version recipe."""
    session = _session(config)
    app_ref, ver = session.catalog.parse_target(target)
    version, recipe = app_ref.load_recipe(ver)
    console.print_json(
        json.dumps(
            {
                "app": app_ref.identity.model_dump(),
                "version": version,
                "recipe": recipe.model_dump(),
            },
            indent=2,
        )
    )


@app.command("plan")
def plan_run(
    target: str = typer.Argument(..., help="type/name or type/name@version"),
    toolchain: str | None = typer.Option(
        None,
        "--toolchain",
        "-T",
        help="Toolchain id (default: toolchains.default in config).",
    ),
    flags: str | None = typer.Option(None, "--flags", "-F", help="Preset registry key."),
    backend: str = typer.Option(
        "cpu",
        "--backend",
        "-B",
        help="Execution backend: cpu|hip|opencl|vulkan (concrete; not 'gpu').",
    ),
    cflag: list[str] = typer.Option([], "--cflag", help="CLI overlay CFLAG."),
    cxxflag: list[str] = typer.Option([], "--cxxflag", help="CLI overlay CXXFLAG."),
    cc: str | None = typer.Option(
        None,
        "--cc",
        help="Override C compiler path (or set CSFARM_CC). Zero-edit local LLVM.",
    ),
    cxx: str | None = typer.Option(
        None,
        "--cxx",
        help="Override C++ compiler path (or set CSFARM_CXX).",
    ),
    runner: str | None = typer.Option(
        None, "--runner", help="host|docker|qemu-user|hw (default: host)."
    ),
    isa: str | None = typer.Option(None, "--isa", help="ISA label (default: host machine)."),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Dry-run: compose overlays → resolve options → write plan.json."""
    session = _session(config)
    try:
        job = session.plan(
            target,
            toolchain_id=toolchain,
            preset_name=flags,
            extra_cflags=cflag,
            extra_cxxflags=cxxflag,
            runner=runner,
            isa=isa,
            backend=backend,
            cc_override=cc,
            cxx_override=cxx,
        )
    except BackendError as exc:
        console.print(f"[red]UNAVAILABLE[/red]: {exc}")
        raise typer.Exit(code=2) from exc
    tc = session.toolchains.get(job.toolchain_id)
    console.print_json(json.dumps(job.as_artifact_dict(session.root, tc), indent=2))


@app.command("run")
def run_app(
    target: str = typer.Argument(..., help="type/name or type/name@version"),
    toolchain: str | None = typer.Option(None, "--toolchain", "-T"),
    flags: str | None = typer.Option(None, "--flags", "-F", help="Preset registry key."),
    backend: str = typer.Option(
        "cpu",
        "--backend",
        "-B",
        help="Execution backend: cpu|hip|opencl|vulkan (concrete; not 'gpu').",
    ),
    cflag: list[str] = typer.Option([], "--cflag"),
    cxxflag: list[str] = typer.Option([], "--cxxflag"),
    cc: str | None = typer.Option(
        None,
        "--cc",
        help="Override C compiler path (or set CSFARM_CC). Zero-edit local LLVM.",
    ),
    cxx: str | None = typer.Option(
        None,
        "--cxx",
        help="Override C++ compiler path (or set CSFARM_CXX).",
    ),
    runner: str | None = typer.Option(
        None, "--runner", help="host|docker|qemu-user|hw (default: host)."
    ),
    isa: str | None = typer.Option(None, "--isa", help="ISA label (default: host machine)."),
    skip_test: bool = typer.Option(False, "--skip-test"),
    skip_perf: bool = typer.Option(False, "--skip-perf"),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Fetch → build → test → timed workload; write results/run/.../run.json + csperf.json."""
    session = _session(config)
    try:
        job = session.run(
            target,
            toolchain_id=toolchain,
            preset_name=flags,
            extra_cflags=cflag,
            extra_cxxflags=cxxflag,
            skip_test=skip_test,
            skip_perf=skip_perf,
            runner=runner,
            isa=isa,
            backend=backend,
            cc_override=cc,
            cxx_override=cxx,
        )
    except BackendError as exc:
        console.print(f"[red]UNAVAILABLE[/red]: {exc}")
        raise typer.Exit(code=2) from exc
    tc = session.toolchains.get(job.toolchain_id)
    console.print_json(json.dumps(job.as_artifact_dict(session.root, tc), indent=2))
    if job.status == "unavailable":
        raise typer.Exit(code=2)
    if not job.ok:
        raise typer.Exit(code=1)


def _fmt_flags(vals: list[str] | tuple[str, ...]) -> str:
    return " ".join(vals) if vals else "—"


@app.command("flags")
def list_flags(
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Show option-bag layers + preset registry (overlay kinds)."""
    session = _session(config)
    cc = session.defaults.compiler

    console.print(
        f"[bold]Overlay {OverlayKind.ALL.value}[/bold]  CC={cc.cc}  "
        f"CFLAGS={_fmt_flags(cc.all.cflags)!r}  CXXFLAGS={_fmt_flags(cc.all.cxxflags)!r}"
    )

    if cc.types:
        ttable = Table(title=f"Overlay {OverlayKind.TYPE.value} (compiler.types)")
        ttable.add_column("Type", style="cyan")
        ttable.add_column("CFLAGS")
        ttable.add_column("CXXFLAGS")
        for name in sorted(cc.types, key=str.casefold):
            fs = cc.types[name]
            ttable.add_row(name, _fmt_flags(fs.cflags), _fmt_flags(fs.cxxflags))
        console.print(ttable)

    if cc.apps:
        atable = Table(title=f"Overlay {OverlayKind.FARM_APP.value} (compiler.apps)")
        atable.add_column("App", style="cyan")
        atable.add_column("CFLAGS")
        atable.add_column("CXXFLAGS")
        for name in sorted(cc.apps, key=str.casefold):
            fs = cc.apps[name]
            atable.add_row(name, _fmt_flags(fs.cflags), _fmt_flags(fs.cxxflags))
        console.print(atable)

    ptable = Table(title="Preset registry (replace_base overlays)")
    ptable.add_column("Preset", style="cyan")
    ptable.add_column("CFLAGS")
    ptable.add_column("CXXFLAGS")
    ptable.add_column("LDFLAGS")
    for name, preset in session.presets.items():
        ptable.add_row(
            name,
            _fmt_flags(preset.cflags),
            _fmt_flags(preset.cxxflags),
            _fmt_flags(preset.ldflags),
        )
    console.print(ptable)

    console.print("\nCompose: " + " → ".join(k.value for k in OverlayKind))
    console.print("Patterns: docs/ARCHITECTURE.md (LLVM option bags / PyTorch registry)")


@app.command("registries")
def registries_cmd(
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Dump editable toolchain hub + preset/app registries."""
    session = _session(config)
    hub = session.defaults.toolchains
    console.print_json(
        json.dumps(
            {
                "toolchains": {
                    "default": hub.default,
                    "enabled": hub.enabled,
                    "matrix_uses": session.enabled_toolchains(),
                    "available": session.toolchains.keys(),
                    "details": session.toolchain_details(),
                    "customize": "Edit configs/default.yaml → toolchains.enabled / define, "
                    "or files under configs/toolchains/",
                },
                "presets": session.presets.keys(),
                "apps": session.apps.keys(),
            },
            indent=2,
        )
    )


@app.command("matrix-plan")
def matrix_plan(
    type: str | None = typer.Option(None, "--type", "-t"),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Emit matrix jobs: apps × toolchains × flag_presets × backends (intersect)."""
    session = _session(config)
    jobs = session.matrix_jobs(type)
    console.print_json(
        json.dumps(
            {
                "toolchains": session.enabled_toolchains(),
                "flag_presets": session.defaults.matrix.flag_presets,
                "backends": session.defaults.matrix.backends,
                "jobs": jobs,
                "count": len(jobs),
            },
            indent=2,
        )
    )


@app.command("validate-recipe")
def validate_recipe_cmd(
    target: str | None = typer.Argument(
        None,
        help="type/name[@ver]; omit with --tier1 to validate the trusted core.",
    ),
    tier1: bool = typer.Option(False, "--tier1", help="Validate all apps in configs/tier1.yaml."),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Load recipe(s) via Pydantic; exit 1 on malformed definitions."""
    from csfarm.tier1_guard import load_tier1

    session = _session(config)
    failures: list[str] = []
    targets: list[str] = []
    if tier1:
        for entry in load_tier1(session.root / "configs" / "tier1.yaml")["apps"]:
            targets.append(f"{entry['id']}@{entry['version']}")
    elif target:
        targets.append(target)
    else:
        console.print("Pass a target or --tier1")
        raise typer.Exit(code=2)

    for t in targets:
        try:
            app_ref, ver = session.catalog.parse_target(t)
            version, recipe = app_ref.load_recipe(ver)
            if not recipe.build.system:
                failures.append(f"{t}: missing build.system")
            if not recipe.source.url and (recipe.source.kind or "") != "local":
                failures.append(f"{t}: missing source.url")
            console.print(f"[green]ok[/green] {app_ref.id}@{version} ({recipe.build.system})")
        except Exception as exc:  # noqa: BLE001 — surface any load error
            failures.append(f"{t}: {exc}")
            console.print(f"[red]fail[/red] {t}: {exc}")

    # Soft JSON Schema check when jsonschema is installed (dev extra)
    schema_path = _repo_root() / "schemas" / "recipe.schema.json"
    if schema_path.is_file() and not failures:
        try:
            import jsonschema
        except ImportError:
            jsonschema = None  # type: ignore[assignment]
        if jsonschema is not None:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            for t in targets:
                app_ref, ver = session.catalog.parse_target(t)
                recipe_path = (
                    app_ref.versions_dir()
                    / (ver or app_ref.identity.default_version)
                    / "recipe.json"
                )
                data = json.loads(recipe_path.read_text(encoding="utf-8"))
                try:
                    jsonschema.validate(instance=data, schema=schema)
                except jsonschema.ValidationError as exc:
                    failures.append(f"{t} schema: {exc.message}")
                    console.print(f"[red]fail[/red] {t} schema: {exc.message}")

    if failures:
        raise typer.Exit(code=1)


@app.command("doctor")
def doctor_cmd(
    config: Path | None = typer.Option(None, "--config", "-c"),
    require_gpu: str | None = typer.Option(
        None,
        "--require-gpu",
        help="Probe backend readiness (hip|opencl|vulkan); exit 2 if not ok_for_run.",
    ),
) -> None:
    """Check host tools, catalog, and optional qemu/csperf/GPU readiness."""
    from csfarm.readiness import probe_backend

    session = _session(config)
    checks = run_doctor(session.root)
    table = Table(title="csfarm doctor")
    table.add_column("Check")
    table.add_column("Need")
    table.add_column("OK")
    table.add_column("Detail")
    for c in checks:
        table.add_row(c.name, "req" if c.required else "opt", "yes" if c.ok else "no", c.detail)
    console.print(table)
    if require_gpu:
        try:
            report = probe_backend(require_gpu)
        except BackendError as exc:
            console.print(f"[red]UNAVAILABLE[/red]: {exc}")
            raise typer.Exit(code=2) from exc
        console.print_json(json.dumps(report.as_dict(), indent=2))
        if not report.ok_for_run:
            raise typer.Exit(code=2)
    if not doctor_ok(checks):
        raise typer.Exit(code=1)


@app.command("compare")
def compare_cmd(
    old: Path = typer.Argument(..., help="Older batch report.json"),
    new: Path = typer.Argument(..., help="Newer batch report.json"),
) -> None:
    """Diff two batch reports (regressions / improvements)."""
    diff = compare_reports(load_report(old), load_report(new))
    console.print_json(json.dumps(diff, indent=2))
    if diff["regressed"]:
        raise typer.Exit(code=1)


@app.command("report")
def report_cmd(
    src: Path = typer.Argument(..., help="batch report.json"),
    out: Path | None = typer.Option(None, "--out", "-o", help="Write .md or .html"),
) -> None:
    """Render a markdown (or HTML) dashboard from a batch report."""
    data = load_report(src)
    if out:
        write_dashboard(data, out)
        console.print(f"Wrote {out}")
    else:
        console.print(dashboard_markdown(data))


if __name__ == "__main__":
    app()
