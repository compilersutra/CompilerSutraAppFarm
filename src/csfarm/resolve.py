# SPDX-License-Identifier: Apache-2.0
"""Resolve farm YAML + app/recipe into LLVM-style option bags via OverlayComposer."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from csfarm.backends import (
    BackendError,
    declared_app_backends,
    intersect_backends,
    normalize_farm_backend,
    resolve_recipe_for_backend,
    target_requires,
)
from csfarm.catalog import AppRef, Catalog
from csfarm.models import (
    CsperfConfig,
    FarmDefaults,
    FlagSet,
    Recipe,
    Toolchain,
    load_farm_defaults,
    load_toolchain,
)
from csfarm.patterns import (
    CompilerOptions,
    CsperfOptions,
    FlagOptions,
    FlagOverlay,
    JobContext,
    OverlayComposer,
    OverlayKind,
    Pipeline,
    Registry,
    StageStatus,
    default_plan_pipeline,
)
from csfarm.readiness import probe_backend
from csfarm.run_artifact import (
    UNAVAILABLE,
    classify_failure,
    enrich_run_dict,
    resolve_cc_overrides,
    write_json_with_history,
)
from csfarm.runner_meta import resolve_runner_meta
from csfarm.runners import default_run_pipeline, unsupported_platform


def flagset_to_options(fs: FlagSet) -> FlagOptions:
    return FlagOptions.from_lists(fs.cflags, fs.cxxflags, fs.ldflags)


@dataclass(frozen=True)
class ResolvedCompileJob:
    """Serializable job view — PyTorch state_dict analogue for one plan/run."""

    app_id: str
    version: str
    toolchain_id: str
    preset: str | None
    compiler: CompilerOptions
    csperf: CsperfOptions
    overlays: list[dict[str, object]]
    pipeline_results: list[dict[str, object]]
    csperf_command: list[str] | None
    result_dir: str
    run_id: str = ""
    per_run_result_dir: str = ""
    build_dir: str = ""
    mode: str = "plan"
    ok: bool = True
    runner: str = "host"
    isa: str = "x86_64"
    emulated: bool = False
    backend: str = "cpu"
    requires: tuple[str, ...] = ()
    status: str = "ok"  # ok | unavailable | failed | timeout
    source: dict[str, object] = field(default_factory=dict)
    source_checksum: str = UNAVAILABLE
    measurement_type: str = "correctness"

    def as_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "ok": self.ok,
            "status": self.status,
            "app_id": self.app_id,
            "version": self.version,
            "toolchain_id": self.toolchain_id,
            "preset": self.preset,
            "backend": self.backend,
            "requires": list(self.requires),
            "runner": self.runner,
            "isa": self.isa,
            "emulated": self.emulated,
            "identity": {
                "app_id": self.app_id,
                "version": self.version,
                "toolchain": self.toolchain_id,
                "flags": self.preset or "default",
                "backend": self.backend,
            },
            "environment": {
                "runner": self.runner,
                "isa": self.isa,
                "emulated": self.emulated,
            },
            "compiler": {
                "cc": self.compiler.cc,
                "cxx": self.compiler.cxx,
                "flags": self.compiler.flags.as_dict(),
                "env": self.compiler.env_map(),
            },
            "csperf": {
                "enabled": self.csperf.enabled,
                "backend": self.csperf.backend,
                "warmup_runs": self.csperf.warmup_runs,
                "repeat_runs": self.csperf.repeat_runs,
                "workload": list(self.csperf.workload),
            },
            "overlays": self.overlays,
            "pipeline_results": self.pipeline_results,
            "csperf_command": self.csperf_command,
            "result_dir": self.result_dir,
            "run_id": self.run_id,
            "per_run_result_dir": self.per_run_result_dir,
            "build_dir": self.build_dir,
        }

    def as_artifact_dict(self, root: Path, toolchain: Toolchain) -> dict[str, object]:
        """Full run/plan JSON including schema_version 2 provenance."""
        return enrich_run_dict(
            self.as_dict(),
            root=root,
            toolchain=toolchain,
            source=self.source or None,
            source_checksum=self.source_checksum,
            measurement_type=self.measurement_type,
        )


class FarmSession:
    """
    Session owning registries — like an LLVM ``LLVMContext`` + pass registry,
    or a PyTorch package hub for apps/toolchains/presets.
    """

    def __init__(self, root: Path, config_path: Path) -> None:
        self.root = root
        self.config_path = config_path
        self.defaults: FarmDefaults = load_farm_defaults(config_path)
        self.catalog = Catalog(root / self.defaults.farm.apps_root)

        self.toolchains: Registry[Toolchain] = Registry("toolchain")
        self.presets: Registry[FlagOptions] = Registry("preset")
        self.apps: Registry[AppRef] = Registry("app")

        self._load_toolchains()
        self._load_presets()
        self._load_apps()

    def _load_toolchains(self) -> None:
        hub = self.defaults.toolchains
        tc_dir = self.root / hub.dir
        if tc_dir.is_dir():
            for path in sorted(tc_dir.glob("*.yaml"), key=lambda p: p.stem.casefold()):
                if path.name.lower() == "readme.yaml":
                    continue
                tc = load_toolchain(path)
                self.toolchains.register(tc.id, tc, overwrite=True)

        # Inline define: overrides or adds (PyTorch registry overwrite)
        for key, tc in hub.define.items():
            # Ensure id matches registry key
            if tc.id != key:
                tc = tc.model_copy(update={"id": key})
            self.toolchains.register(key, tc, overwrite=True)

    def enabled_toolchains(self) -> list[str]:
        """Active toolchain ids from config (linguistic)."""
        return self.defaults.toolchains.matrix_toolchain_ids(self.defaults.matrix)

    def toolchain_details(self) -> dict[str, dict[str, object]]:
        details: dict[str, dict[str, object]] = {}
        for tid in self.toolchains:
            tc = self.toolchains.get(tid)
            details[tid] = {
                "display_name": tc.display_name,
                "description": tc.description,
                "cc": tc.resolved_cc(),
                "cxx": tc.resolved_cxx(),
                "cflags": tc.cflags,
                "cxxflags": tc.cxxflags,
                "ldflags": tc.ldflags,
                "env": tc.env,
                "file_enabled": tc.enabled,
                "in_enabled_list": tid in set(self.defaults.toolchains.enabled)
                | set(self.defaults.matrix.toolchains),
            }
        return details

    def _load_presets(self) -> None:
        for name in sorted(self.defaults.compiler.presets, key=str.casefold):
            preset = self.defaults.compiler.presets[name]
            self.presets.register(name, flagset_to_options(preset), overwrite=True)

    def _load_apps(self) -> None:
        for ref in self.catalog.iter_apps():
            self.apps.register(ref.id, ref, overwrite=True)

    def compose_flags(
        self,
        *,
        app: AppRef,
        recipe: Recipe,
        toolchain: Toolchain,
        preset_name: str | None = None,
        extra_cflags: list[str] | None = None,
        extra_cxxflags: list[str] | None = None,
        extra_ldflags: list[str] | None = None,
        cc_override: str | None = None,
        cxx_override: str | None = None,
    ) -> tuple[CompilerOptions, list[FlagOverlay]]:
        """Build CompilerOptions via OverlayComposer (LLVM option specificity)."""
        cc_cfg = self.defaults.compiler
        composer = OverlayComposer()

        # 1) ALL — generic for every app
        composer.add(
            FlagOverlay(
                kind=OverlayKind.ALL,
                key="all",
                flags=flagset_to_options(cc_cfg.all),
            )
        )

        # 2) PRESET — replaces base (like selecting -O3 pipeline)
        if preset_name:
            preset_flags = self.presets.get(preset_name)
            composer.add(
                FlagOverlay(
                    kind=OverlayKind.PRESET,
                    key=preset_name,
                    flags=preset_flags,
                    replace_base=True,
                )
            )

        # 3) Toolchain-local flags (configs/toolchains/<id>.yaml) — survive presets
        composer.add(
            FlagOverlay(
                kind=OverlayKind.ALL,
                key=f"toolchain:{toolchain.id}",
                flags=FlagOptions.from_lists(toolchain.cflags, toolchain.cxxflags, toolchain.ldflags),
            )
        )

        # 4) TYPE
        type_fs = cc_cfg.types.get(app.type, FlagSet())
        composer.add(
            FlagOverlay(kind=OverlayKind.TYPE, key=app.type, flags=flagset_to_options(type_fs))
        )

        # 5) FARM_APP
        farm_fs = cc_cfg.apps.get(app.id, FlagSet())
        composer.add(
            FlagOverlay(
                kind=OverlayKind.FARM_APP,
                key=app.id,
                flags=flagset_to_options(farm_fs),
            )
        )

        # 6) APP_JSON
        composer.add(
            FlagOverlay(
                kind=OverlayKind.APP_JSON,
                key=f"{app.id}#app.json",
                flags=flagset_to_options(app.identity.flags),
            )
        )

        # 7) RECIPE
        composer.add(
            FlagOverlay(
                kind=OverlayKind.RECIPE,
                key=f"{app.id}@{recipe.version}",
                flags=FlagOptions.from_lists(
                    recipe.toolchain.cflags,
                    recipe.toolchain.cxxflags,
                    recipe.toolchain.ldflags,
                ),
            )
        )

        # 8) CLI flags
        composer.add(
            FlagOverlay(
                kind=OverlayKind.CLI,
                key="cli",
                flags=FlagOptions.from_lists(extra_cflags, extra_cxxflags, extra_ldflags),
            )
        )

        merged, applied = composer.compose()

        cc = recipe.toolchain.cc or toolchain.resolved_cc() or cc_cfg.cc
        cxx = recipe.toolchain.cxx or toolchain.resolved_cxx() or cc_cfg.cxx
        cc = cc.replace("${CC}", toolchain.resolved_cc()).replace("${CXX}", toolchain.resolved_cxx())
        cxx = cxx.replace("${CC}", toolchain.resolved_cc()).replace("${CXX}", toolchain.resolved_cxx())

        ov_cc, ov_cxx = resolve_cc_overrides(cc_override, cxx_override)
        if ov_cc:
            cc = ov_cc
        if ov_cxx:
            cxx = ov_cxx

        opts = CompilerOptions(
            cc=cc,
            cxx=cxx,
            flags=merged,
            env=tuple(sorted(toolchain.env.items())),
        )
        return opts, applied

    @staticmethod
    def _source_meta(recipe: Recipe) -> dict[str, object]:
        kind = recipe.source.kind
        url = recipe.source.url or ""
        if not kind:
            if url.endswith(".git") or "github.com" in url or "gitlab.com" in url:
                kind = "git"
            elif any(url.endswith(ext) for ext in (".tar.gz", ".tgz", ".tar.xz", ".zip", ".tar.bz2")):
                kind = "archive"
            else:
                kind = UNAVAILABLE
        return {
            "kind": kind,
            "url": url or UNAVAILABLE,
            "ref": recipe.source.ref or "",
        }

    def compose_csperf(self, recipe: Recipe, farm: CsperfConfig | None = None) -> CsperfOptions:
        farm_cs = farm or self.defaults.csperf
        spec = recipe.perf.csperf if recipe.perf else None
        base = CsperfOptions(
            enabled=farm_cs.enabled,
            binary=farm_cs.binary,
            backend=farm_cs.backend,
            warmup_runs=farm_cs.warmup_runs,
            repeat_runs=farm_cs.repeat_runs,
            no_perf=farm_cs.no_perf,
            cpu_affinity=farm_cs.cpu_affinity,
            report_format=farm_cs.report_format,
            extra_args=tuple(farm_cs.extra_args),
            output_name=farm_cs.output_name,
        )
        if spec is None:
            return base.overlay(enabled=False)
        return base.overlay(
            enabled=base.enabled if spec.enabled is None else spec.enabled,
            backend=spec.backend or base.backend,
            warmup_runs=base.warmup_runs if spec.warmup_runs is None else spec.warmup_runs,
            repeat_runs=base.repeat_runs if spec.repeat_runs is None else spec.repeat_runs,
            no_perf=base.no_perf if spec.no_perf is None else spec.no_perf,
            cpu_affinity=base.cpu_affinity if spec.cpu_affinity is None else spec.cpu_affinity,
            report_format=spec.report_format or base.report_format,
            extra_args=base.extra_args + tuple(spec.extra_args),
            workload=tuple(spec.workload),
            input=spec.input,
        )

    def plan(
        self,
        target: str,
        *,
        toolchain_id: str | None = None,
        preset_name: str | None = None,
        extra_cflags: list[str] | None = None,
        extra_cxxflags: list[str] | None = None,
        pipeline: Pipeline | None = None,
        runner: str | None = None,
        isa: str | None = None,
        emulated: bool | None = None,
        backend: str | None = None,
        cc_override: str | None = None,
        cxx_override: str | None = None,
    ) -> ResolvedCompileJob:
        app, ver = self.catalog.parse_target(target)
        version, raw_recipe = app.load_recipe(ver)
        tid = toolchain_id or self.defaults.toolchains.default
        toolchain = self.toolchains.get(tid)
        run_meta = resolve_runner_meta(runner=runner, isa=isa, emulated=emulated)
        run_id = time.strftime("%Y%m%dT%H%M%S") + f"{time.time_ns() % 1_000_000_000:09d}"
        be = normalize_farm_backend(backend)
        app_bes = declared_app_backends(
            list(app.identity.backends), perf_backend=app.identity.perf_backend
        )
        if be not in app_bes and app.identity.backends:
            raise BackendError(
                f"backend {be!r} not declared in app.backends {app_bes} — NOT_APPLICABLE"
            )
        try:
            recipe = resolve_recipe_for_backend(raw_recipe, be)
        except BackendError:
            raise

        compiler, overlays = self.compose_flags(
            app=app,
            recipe=recipe,
            toolchain=toolchain,
            preset_name=preset_name,
            extra_cflags=extra_cflags,
            extra_cxxflags=extra_cxxflags,
            cc_override=cc_override,
            cxx_override=cxx_override,
        )
        csperf = self.compose_csperf(recipe)

        result_dir = str(
            self.root
            / self.defaults.farm.results_root
            / "plan"
            / app.type
            / app.name
            / version
            / tid
            / (preset_name or "default")
            / be
            / run_meta[0]
        )
        per_run_result_dir = str(Path(result_dir) / "runs" / run_id)

        build_dir = str(
            self.root
            / self.defaults.farm.work_root
            / run_id
            / tid
            / (preset_name or "default")
            / be
            / app.type
            / app.name
            / version
        )
        Path(build_dir).mkdir(parents=True, exist_ok=True)

        per_run_out = Path(per_run_result_dir)
        per_run_out.mkdir(parents=True, exist_ok=True)
        ctx = JobContext(
            app_id=app.id,
            version=version,
            toolchain_id=tid,
            compiler=compiler,
            csperf=csperf,
            result_dir=per_run_result_dir,
        )
        pipe = pipeline or default_plan_pipeline()
        pipe.run(ctx)

        overlay_dicts = [
            {
                "kind": o.kind.value,
                "key": o.key,
                "replace_base": o.replace_base,
                "flags": o.flags.as_dict(),
            }
            for o in overlays
        ]
        pipe_results = [
            {
                "name": r.name,
                "status": r.status.value,
                "detail": r.detail,
                "failure_kind": classify_failure(r.detail) if r.status == StageStatus.FAILED else None,
            }
            for r in ctx.results
        ]
        cmd = ctx.extras.get("csperf_command")
        job = ResolvedCompileJob(
            app_id=app.id,
            version=version,
            toolchain_id=tid,
            preset=preset_name,
            compiler=compiler,
            csperf=csperf,
            overlays=overlay_dicts,
            pipeline_results=pipe_results,
            csperf_command=list(cmd) if isinstance(cmd, list) else None,
            result_dir=result_dir,
            run_id=run_id,
            per_run_result_dir=per_run_result_dir,
            build_dir=build_dir,
            runner=run_meta[0],
            isa=run_meta[1],
            emulated=run_meta[2],
            backend=be,
            requires=tuple(target_requires(raw_recipe, be)),
            source=self._source_meta(recipe),
            measurement_type="plan",
        )

        # Persist plan artifacts (plan does NOT run csperf — no csperf.json yet)
        out = Path(result_dir)
        out.mkdir(parents=True, exist_ok=True)
        write_json_with_history(out / "plan.json", job.as_artifact_dict(self.root, toolchain))
        per_run_out = Path(per_run_result_dir)
        per_run_out.mkdir(parents=True, exist_ok=True)
        write_json_with_history(per_run_out / "plan.json", job.as_artifact_dict(self.root, toolchain))
        (out / "README.md").write_text(
            "\n".join(
                [
                    f"# Plan: {app.id}@{version}",
                    "",
                    f"- toolchain: `{tid}`",
                    f"- preset: `{preset_name or 'default'}`",
                    f"- backend: `{be}`",
                    f"- runner: `{run_meta[0]}`",
                    "",
                    "## Files",
                    "",
                    "| File | Meaning |",
                    "|------|---------|",
                    "| `plan.json` | Resolved flags + intended `csperf` argv (this command) |",
                    "| `csperf.json` | **Only after** a real `csperf run` — not created by `csfarm plan` |",
                    "",
                    "## Next",
                    "",
                    "```bash",
                    " ".join(job.csperf_command or ["# no csperf workload"]),
                    "```",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        return job

    def run(
        self,
        target: str,
        *,
        toolchain_id: str | None = None,
        preset_name: str | None = None,
        extra_cflags: list[str] | None = None,
        extra_cxxflags: list[str] | None = None,
        skip_test: bool = False,
        skip_perf: bool = False,
        pipeline: Pipeline | None = None,
        runner: str | None = None,
        isa: str | None = None,
        emulated: bool | None = None,
        backend: str | None = None,
        cc_override: str | None = None,
        cxx_override: str | None = None,
        build_dir: Path | None = None,
        result_dir: Path | None = None,
        ctx_extras: dict[str, object] | None = None,
    ) -> ResolvedCompileJob:
        """Fetch → build → test → timed workload (real execution pipeline)."""
        app, ver = self.catalog.parse_target(target)
        version, raw_recipe = app.load_recipe(ver)
        tid = toolchain_id or self.defaults.toolchains.default
        toolchain = self.toolchains.get(tid)
        preset = preset_name or "default"
        run_meta = resolve_runner_meta(runner=runner, isa=isa, emulated=emulated)
        run_id = time.strftime("%Y%m%dT%H%M%S") + f"{time.time_ns() % 1_000_000_000:09d}"
        be = normalize_farm_backend(backend)
        app_bes = declared_app_backends(
            list(app.identity.backends), perf_backend=app.identity.perf_backend
        )
        if be not in app_bes and app.identity.backends:
            raise BackendError(
                f"backend {be!r} not declared in app.backends {app_bes} — NOT_APPLICABLE"
            )
        recipe = resolve_recipe_for_backend(raw_recipe, be)

        compiler, overlays = self.compose_flags(
            app=app,
            recipe=recipe,
            toolchain=toolchain,
            preset_name=preset_name,
            extra_cflags=extra_cflags,
            extra_cxxflags=extra_cxxflags,
            cc_override=cc_override,
            cxx_override=cxx_override,
        )
        csperf = self.compose_csperf(recipe)

        result_dir = result_dir or (
            self.root
            / self.defaults.farm.results_root
            / "run"
            / app.type
            / app.name
            / version
            / tid
            / preset
            / be
            / run_meta[0]
        )
        per_run_result_dir = str(Path(result_dir) / "runs" / run_id)

        source_dir = (
            self.root
            / self.defaults.farm.cache_root
            / "sources"
            / app.type
            / app.name
            / version
        )
        # Fingerprint includes backend only when target build overrides differ — P0:
        # isolate by backend path segment to avoid concurrent cpu/hip races.
        build_dir = build_dir or (
            self.root
            / self.defaults.farm.work_root
            / run_id
            / tid
            / preset
            / be
            / app.type
            / app.name
            / version
        )

        result_dir.mkdir(parents=True, exist_ok=True)
        per_run_out = Path(per_run_result_dir)
        per_run_out.mkdir(parents=True, exist_ok=True)
        ready = probe_backend(be)
        (per_run_out / "readiness.json").write_text(
            json.dumps(ready.as_dict(), indent=2) + "\n", encoding="utf-8"
        )
        source_meta = self._source_meta(recipe)
        backend_unavailable = be != "cpu" and not ready.ok_for_run
        platform_unavailable = unsupported_platform(recipe, app.id)
        if backend_unavailable or platform_unavailable:
            # UNAVAILABLE — never fall back to CPU execution under a GPU label,
            # and do not fetch an app that cannot build on this host OS.
            unavailable_stage = (
                {"name": "readiness", "status": "unavailable", "detail": json.dumps(ready.as_dict())}
                if backend_unavailable
                else {"name": "platform", "status": "unavailable", "detail": platform_unavailable}
            )
            overlay_dicts = [
                {
                    "kind": o.kind.value,
                    "key": o.key,
                    "replace_base": o.replace_base,
                    "flags": o.flags.as_dict(),
                }
                for o in overlays
            ]
            job = ResolvedCompileJob(
                app_id=app.id,
                version=version,
                toolchain_id=tid,
                preset=preset_name,
                compiler=compiler,
                csperf=csperf,
                overlays=overlay_dicts,
                pipeline_results=[unavailable_stage],
                csperf_command=None,
                result_dir=str(result_dir),
                run_id=run_id,
                per_run_result_dir=per_run_result_dir,
                build_dir=str(build_dir),
                mode="run",
                ok=False,
                runner=run_meta[0],
                isa=run_meta[1],
                emulated=(backend_unavailable and ready.emulated_only) or run_meta[2],
                backend=be,
                requires=tuple(target_requires(raw_recipe, be)),
                status="unavailable",
                source=source_meta,
                measurement_type="correctness",
            )
            write_json_with_history(
                result_dir / "run.json", job.as_artifact_dict(self.root, toolchain)
            )
            per_run_out.mkdir(parents=True, exist_ok=True)
            write_json_with_history(
                per_run_out / "run.json", job.as_artifact_dict(self.root, toolchain)
            )
            return job

        ctx = JobContext(
            app_id=app.id,
            version=version,
            toolchain_id=tid,
            compiler=compiler,
            csperf=csperf,
            result_dir=per_run_result_dir,
        )
        ctx.extras.update(
            {
                "recipe": recipe,
                "recipe_dir": str(app.versions_dir() / version),
                "source_dir": str(source_dir),
                "build_dir": str(build_dir),
                "skip_test": skip_test,
                "skip_perf": skip_perf,
                "runner": run_meta[0],
                "isa": run_meta[1],
                "emulated": run_meta[2],
                "backend": be,
                "requires": target_requires(raw_recipe, be),
            }
        )
        if ctx_extras:
            ctx.extras.update(ctx_extras)

        pipe = pipeline or default_run_pipeline()
        pipe.run(ctx)

        ok = all(r.status != StageStatus.FAILED for r in ctx.results)
        overlay_dicts = [
            {
                "kind": o.kind.value,
                "key": o.key,
                "replace_base": o.replace_base,
                "flags": o.flags.as_dict(),
            }
            for o in overlays
        ]
        pipe_results = [
            {
                "name": r.name,
                "status": r.status.value,
                "detail": r.detail,
                "failure_kind": classify_failure(r.detail) if r.status == StageStatus.FAILED else None,
            }
            for r in ctx.results
        ]
        cmd = ctx.extras.get("csperf_command")
        checksum = ctx.extras.get("source_checksum")
        job = ResolvedCompileJob(
            app_id=app.id,
            version=version,
            toolchain_id=tid,
            preset=preset_name,
            compiler=compiler,
            csperf=csperf,
            overlays=overlay_dicts,
            pipeline_results=pipe_results,
            csperf_command=list(cmd) if isinstance(cmd, list) else None,
            result_dir=str(result_dir),
            run_id=run_id,
            per_run_result_dir=per_run_result_dir,
            build_dir=str(build_dir),
            mode="run",
            ok=ok,
            runner=run_meta[0],
            isa=run_meta[1],
            emulated=run_meta[2],
            backend=be,
            requires=tuple(target_requires(raw_recipe, be)),
            status="ok" if ok else "failed",
            source=source_meta,
            source_checksum=str(checksum) if checksum else UNAVAILABLE,
            measurement_type="correctness",
        )
        write_json_with_history(
            result_dir / "run.json", job.as_artifact_dict(self.root, toolchain)
        )
        per_run_out = Path(per_run_result_dir)
        per_run_out.mkdir(parents=True, exist_ok=True)
        write_json_with_history(
            per_run_out / "run.json", job.as_artifact_dict(self.root, toolchain)
        )
        return job

    def matrix_jobs(self, type_name: str | None = None) -> list[dict[str, object]]:
        """Expand apps × toolchains × flag_presets × backends (intersect app capability)."""
        apps = self.catalog.iter_apps(type_name)
        tc_ids = self.enabled_toolchains()
        matrix_bes = [
            normalize_farm_backend(b) for b in (self.defaults.matrix.backends or ["cpu"])
        ]
        jobs: list[dict[str, object]] = []
        for ref in apps:
            app_bes = declared_app_backends(
                list(ref.identity.backends), perf_backend=ref.identity.perf_backend
            )
            for be in intersect_backends(app_bes, matrix_bes):
                for tc in tc_ids:
                    for preset in self.defaults.matrix.flag_presets:
                        jobs.append(
                            {
                                "app": ref.id,
                                "version": ref.identity.default_version,
                                "toolchain": tc,
                                "flags": preset,
                                "backend": be,
                            }
                        )
        return jobs
