# SPDX-License-Identifier: Apache-2.0
"""csfarm stack — StackFarm CLI (init / validate / graph / run)."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from csfarm.backends import BackendError
from csfarm.resolve import FarmSession
from csfarm.stack.manifest import (
    StackManifestError,
    init_stack_manifest,
    load_stack_manifest,
    stack_manifest_path,
    validate_stack_manifest,
)
from csfarm.stack.resolver import ResolverError, resolve_stack
from csfarm.stack.session import StackSession, StackSessionError

stack_app = typer.Typer(
    name="stack",
    help="StackFarm: homogeneous dependency-closure rebuilds (opt-in).",
    no_args_is_help=True,
)
console = Console()


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _session(config: Path | None) -> FarmSession:
    cfg = config or (_repo_root() / "configs" / "default.yaml")
    return FarmSession(_repo_root(), cfg)


def _load_target(session: FarmSession, target: str):
    app_ref, ver_hint = session.catalog.parse_target(target)
    version, _ = app_ref.load_recipe(ver_hint)
    path = stack_manifest_path(app_ref, version)
    manifest = load_stack_manifest(path)
    warnings = validate_stack_manifest(manifest, catalog=session.catalog)
    return path, manifest, warnings


@stack_app.command("init")
def stack_init(
    target: str = typer.Argument(..., help="type/name or type/name@version"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing stack.json"),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Generate a draft stack.json from catalog + recipe hints (candidate, not certified)."""
    session = _session(config)
    try:
        path, manifest, notes = init_stack_manifest(session.catalog, target, force=force)
    except StackManifestError as exc:
        console.print(f"[red]FAIL[/red]: {exc}")
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]FAIL[/red]: {exc}")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]Wrote[/green] {path} (status={manifest.status})")
    for note in notes:
        console.print(f"  · {note}")
    console.print(
        "[dim]Review sources/checksums, then set status=certified before stack run.[/dim]"
    )


@stack_app.command("validate")
def stack_validate(
    target: str = typer.Argument(..., help="type/name or type/name@version"),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Validate stack.json against schema rules, catalog refs, and DAG resolvability."""
    session = _session(config)
    try:
        path, manifest, warnings = _load_target(session, target)
        resolved = resolve_stack(manifest)
    except (StackManifestError, ResolverError) as exc:
        console.print(f"[red]FAIL[/red]: {exc}")
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]FAIL[/red]: {exc}")
        raise typer.Exit(code=1) from exc

    console.print(f"[green]OK[/green] {path}")
    console.print(f"  application={manifest.application}@{manifest.version} status={manifest.status}")
    console.print(f"  deps={len(manifest.dependencies)} app_deps={manifest.application_dependencies}")
    console.print(f"  build_order: {' → '.join(resolved.build_order) or '(empty)'}")
    for w in warnings:
        console.print(f"[yellow]warn[/yellow] {w}")


@stack_app.command("graph")
def stack_graph(
    target: str = typer.Argument(..., help="type/name or type/name@version"),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Show dependency DAG and deterministic topological build order."""
    session = _session(config)
    try:
        _path, manifest, _warnings = _load_target(session, target)
        resolved = resolve_stack(manifest)
    except (StackManifestError, ResolverError) as exc:
        console.print(f"[red]FAIL[/red]: {exc}")
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]FAIL[/red]: {exc}")
        raise typer.Exit(code=1) from exc

    table = Table(title=f"Stack graph — {manifest.application}@{manifest.version}")
    table.add_column("#")
    table.add_column("Node")
    table.add_column("Version")
    table.add_column("Role")
    table.add_column("Catalog")
    table.add_column("Verified")
    for i, name in enumerate(resolved.build_order, start=1):
        dep = resolved.graph.nodes[name]
        table.add_row(
            str(i),
            dep.name,
            dep.version,
            dep.role,
            dep.catalog_ref or "—",
            "yes" if dep.verified else "no",
        )
    console.print(table)

    edges = resolved.graph.edges()
    app_short = manifest.application.split("/")[-1]
    if edges or resolved.graph.application_depends_on:
        console.print("edges (dependent → prerequisite):")
        for dep, prereq in edges:
            console.print(f"  {dep} → {prereq}")
        for name in sorted(resolved.graph.application_depends_on, key=str.casefold):
            console.print(f"  {app_short} → {name}")

    console.print(f"build_order: {' → '.join(resolved.build_order) or '(empty)'}")
    console.print(f"full_plan:   {' → '.join(resolved.full_plan)}")
    if resolved.host_tools:
        console.print(f"host_tools:  {', '.join(resolved.host_tools)}")
    console.print(f"target_libs: {', '.join(resolved.target_libs) or '(none)'}")


@stack_app.command("run")
def stack_run(
    target: str = typer.Argument(..., help="type/name or type/name@version"),
    toolchain: str | None = typer.Option(None, "--toolchain", "-T"),
    flags: str | None = typer.Option(None, "--flags", "-F", help="Preset registry key."),
    cflag: list[str] = typer.Option([], "--cflag"),
    cxxflag: list[str] = typer.Option([], "--cxxflag"),
    cc: str | None = typer.Option(None, "--cc", help="Override C compiler path."),
    cxx: str | None = typer.Option(None, "--cxx", help="Override C++ compiler path."),
    runner: str | None = typer.Option(None, "--runner"),
    isa: str | None = typer.Option(None, "--isa"),
    skip_test: bool = typer.Option(False, "--skip-test"),
    skip_perf: bool = typer.Option(True, "--skip-perf/--perf", help="Skip perf (default on)."),
    allow_draft: bool = typer.Option(
        False, "--allow-draft", help="Allow status=draft manifests (not for claims)."
    ),
    json_out: bool = typer.Option(
        False, "--json", help="Print full run.json artifact at the end."
    ),
    debug: bool = typer.Option(
        False,
        "--debug",
        help="Verbose log messages (stage details + log tails). Same build; not a debug build.",
    ),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Suppress live progress lines."),
    config: Path | None = typer.Option(None, "--config", "-c"),
) -> None:
    """Build the declared dependency closure under one toolchain + flag set."""
    if quiet and debug:
        console.print("[yellow]warn[/yellow]: --quiet overrides --debug progress output")
    session = _session(config)
    stack = StackSession(session)

    def _progress(msg: str) -> None:
        if quiet:
            return
        # Escape Rich markup so paths / [1/2] counters print literally.
        text = msg.replace("[", "\\[")
        lower = msg.lower()
        if lower.startswith("debug ") or " debug " in lower or lower.startswith("  debug"):
            console.print(f"[dim]{text}[/dim]")
        elif ": fail" in lower or lower.startswith("final: fail"):
            console.print(f"[red]{text}[/red]")
        elif ": pass" in lower or lower.startswith("final: pass"):
            console.print(f"[green]{text}[/green]")
        elif "building" in lower or "plan:" in lower or "stack run" in lower:
            console.print(f"[cyan]{text}[/cyan]")
        else:
            console.print(text)

    try:
        result = stack.run(
            target,
            toolchain_id=toolchain,
            preset_name=flags,
            extra_cflags=cflag,
            extra_cxxflags=cxxflag,
            cc_override=cc,
            cxx_override=cxx,
            runner=runner,
            isa=isa,
            skip_test=skip_test,
            skip_perf=skip_perf,
            require_certified=not allow_draft,
            progress=None if quiet else _progress,
            debug=debug,
        )
    except StackSessionError as exc:
        console.print(f"[red]FAIL[/red]: {exc}")
        raise typer.Exit(code=1) from exc
    except BackendError as exc:
        console.print(f"[red]UNAVAILABLE[/red]: {exc}")
        raise typer.Exit(code=2) from exc
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]FAIL[/red]: {exc}")
        raise typer.Exit(code=1) from exc

    color = "green" if result.ok else "red"
    console.print(f"[{color}]{result.final_status}[/{color}] stack run {result.run_id}")
    console.print(f"  result: {result.result_dir / 'run.json'}")
    if result.failure_reason:
        console.print(f"  reason: {result.failure_reason}")
    for name, job in result.dependency_jobs.items():
        st = "PASS" if job.ok else "FAIL"
        console.print(f"  dep {name}: {st}")
    if result.application_job is not None:
        st = "PASS" if result.application_job.ok else "FAIL"
        console.print(f"  app: {st}")
    else:
        console.print("  app: NOT_RUN")
    if json_out:
        console.print_json(json.dumps(result.artifact, indent=2))
    if result.final_status == "UNAVAILABLE":
        raise typer.Exit(code=2)
    if not result.ok:
        raise typer.Exit(code=1)
