# SPDX-License-Identifier: Apache-2.0
"""StackSession — orchestrate closure builds around existing FarmSession runners."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from csfarm.resolve import FarmSession, ResolvedCompileJob
from csfarm.stack.builder import (
    app_build_options,
    compilers_match,
    dep_configure_args,
    expected_compiler_fingerprint,
    openssl_stack_commands,
    preset_flags_present,
    rewrite_app_configure_args,
    run_stack_component,
    verify_curl_prefix_link,
    verify_openssl_in_prefix,
    verify_zlib_in_prefix,
)
from csfarm.stack.manifest import (
    StackManifest,
    StackManifestError,
    load_stack_manifest,
    stack_manifest_path,
    validate_stack_manifest,
)
from csfarm.stack.prefix import StackPrefix
from csfarm.stack.reporting import component_entry, write_stack_run_json
from csfarm.stack.resolver import ResolvedStack, ResolverError, resolve_stack

ProgressFn = Callable[[str], None]


class StackSessionError(RuntimeError):
    """StackFarm execution failure (manifest / resolve / orchestration)."""


def _job_stage_line(job: ResolvedCompileJob) -> str:
    bits: list[str] = []
    for row in job.pipeline_results:
        name = str(row.get("name", "?"))
        status = str(row.get("status", "?"))
        bits.append(f"{name}={status}")
    return ", ".join(bits) if bits else "(no stages)"


def _emit_job_debug(progress: ProgressFn | None, label: str, job: ResolvedCompileJob) -> None:
    """Extra log lines for --debug (verbosity only; not a separate build type)."""
    if progress is None:
        return
    progress(f"  debug {label}: result_dir={job.result_dir}")
    progress(
        f"  debug {label}: CC={job.compiler.cc} "
        f"CFLAGS={' '.join(job.compiler.flags.cflags)!r}"
    )
    for row in job.pipeline_results:
        name = str(row.get("name", "?"))
        status = str(row.get("status", "?"))
        detail = str(row.get("detail") or "").strip()
        if len(detail) > 240:
            detail = detail[:237] + "..."
        progress(f"  debug {label}: stage {name}={status}" + (f" — {detail}" if detail else ""))
    logs = Path(job.result_dir) / "logs"
    if logs.is_dir():
        for log in sorted(logs.glob("*.log")):
            try:
                size = log.stat().st_size
            except OSError:
                size = -1
            progress(f"  debug {label}: log {log} ({size} bytes)")
            if size > 0 and size <= 4000:
                try:
                    tail = log.read_text(encoding="utf-8", errors="replace")[-1200:]
                except OSError:
                    continue
                for line in tail.strip().splitlines()[-12:]:
                    progress(f"  debug {label}| {line}")
            elif size > 4000:
                try:
                    text = log.read_text(encoding="utf-8", errors="replace")
                    tail = text[-1200:]
                except OSError:
                    continue
                progress(f"  debug {label}: --- tail {log.name} ---")
                for line in tail.strip().splitlines()[-20:]:
                    progress(f"  debug {label}| {line}")


@dataclass
class StackRunResult:
    ok: bool
    final_status: str
    run_id: str
    result_dir: Path
    artifact: dict[str, Any]
    resolved: ResolvedStack
    dependency_jobs: dict[str, ResolvedCompileJob] = field(default_factory=dict)
    application_job: ResolvedCompileJob | None = None
    failure_reason: str | None = None


class StackSession:
    """One application + one toolchain + one flag set across the declared closure."""

    def __init__(self, farm: FarmSession) -> None:
        self.farm = farm

    def load(self, target: str, *, require_certified: bool = True) -> tuple[StackManifest, ResolvedStack]:
        app_ref, ver_hint = self.farm.catalog.parse_target(target)
        version, _ = app_ref.load_recipe(ver_hint)
        path = stack_manifest_path(app_ref, version)
        try:
            manifest = load_stack_manifest(path)
            validate_stack_manifest(
                manifest,
                catalog=self.farm.catalog,
                require_certified=require_certified,
            )
            resolved = resolve_stack(manifest)
        except (StackManifestError, ResolverError) as exc:
            raise StackSessionError(str(exc)) from exc
        return manifest, resolved

    def run(
        self,
        target: str,
        *,
        toolchain_id: str | None = None,
        preset_name: str | None = None,
        extra_cflags: list[str] | None = None,
        extra_cxxflags: list[str] | None = None,
        cc_override: str | None = None,
        cxx_override: str | None = None,
        runner: str | None = None,
        isa: str | None = None,
        skip_test: bool = False,
        skip_perf: bool = True,
        require_certified: bool = True,
        progress: ProgressFn | None = None,
        debug: bool = False,
    ) -> StackRunResult:
        def _progress(msg: str) -> None:
            if progress is not None:
                progress(msg)

        manifest, resolved = self.load(target, require_certified=require_certified)
        tid = toolchain_id or self.farm.defaults.toolchains.default
        preset = preset_name or "default"
        run_id = f"{manifest.application.replace('/', '-')}-{manifest.version}-{tid}-{preset}"
        workspace = (
            self.farm.root
            / self.farm.defaults.farm.work_root
            / "stack"
            / run_id
        )
        result_root = (
            self.farm.root
            / self.farm.defaults.farm.results_root
            / "stack"
            / manifest.application
            / manifest.version
            / tid
            / preset
        )
        result_root.mkdir(parents=True, exist_ok=True)
        prefix = StackPrefix(workspace)
        prefix.ensure()

        dep_entries: list[dict[str, Any]] = []
        dep_jobs: dict[str, ResolvedCompileJob] = {}
        reference_job: ResolvedCompileJob | None = None
        compiler_consistent = True
        failure_reason: str | None = None
        final_status = "PASS"
        app_job: ResolvedCompileJob | None = None
        link_provenance: dict[str, Any] | None = None
        # Sanitize preset must keep ASan/UBSan on every target component.
        required_needles: list[str] = []
        if (preset_name or "").lower() == "sanitize":
            required_needles.append("-fsanitize=")

        _progress(f"stack run {run_id}")
        _progress(f"plan: {' → '.join(resolved.full_plan)}")
        _progress(f"prefix: {prefix.prefix}")
        _progress(f"toolchain: {tid}  flags: {preset}")
        if debug:
            _progress("debug: verbose log messages on (same build; not a separate debug build)")
            _progress(f"debug: workspace={workspace}")
            _progress(f"debug: results={result_root}")

        # --- dependencies in topological order ---
        total = len(resolved.build_order)
        for index, name in enumerate(resolved.build_order, start=1):
            node = resolved.graph.nodes[name]
            if node.role == "host_tool":
                # Host tools stay native; MVP records NOT_RUN for target rebuild.
                _progress(f"[{index}/{total}] {name}: skip (host_tool)")
                dep_entries.append(
                    component_entry(
                        name=name,
                        version=node.version,
                        catalog_ref=node.catalog_ref,
                        job=None,
                        reason="host_tool_skipped_mvp",
                    )
                )
                continue
            if not node.catalog_ref:
                failure_reason = "DEPENDENCY_UNAVAILABLE"
                final_status = "UNAVAILABLE"
                _progress(f"[{index}/{total}] {name}: UNAVAILABLE (missing catalog_ref)")
                dep_entries.append(
                    component_entry(
                        name=name,
                        version=node.version,
                        catalog_ref=None,
                        job=None,
                        reason="missing catalog_ref",
                    )
                )
                # Mark remaining deps + app NOT_RUN
                for rest in resolved.build_order[resolved.build_order.index(name) + 1 :]:
                    rn = resolved.graph.nodes[rest]
                    dep_entries.append(
                        component_entry(
                            name=rest,
                            version=rn.version,
                            catalog_ref=rn.catalog_ref,
                            job=None,
                            reason="NOT_RUN",
                        )
                    )
                break

            stack_node = manifest.dependency_map()[name]
            build_args = dep_configure_args(stack_node, prefix.prefix)
            build_cmds = (
                openssl_stack_commands(prefix.prefix) if name == "openssl" else None
            )
            child_results = result_root / "deps" / name
            _progress(
                f"[{index}/{total}] {name}@{node.version}: building "
                f"({node.catalog_ref}) …"
            )
            job = run_stack_component(
                self.farm,
                catalog_ref=node.catalog_ref,
                toolchain_id=tid,
                preset_name=preset_name,
                prefix=prefix,
                install=True,
                build_args_override=build_args if stack_node.build_system == "configure" else None,
                build_commands_override=build_cmds,
                skip_test=skip_test,
                skip_perf=skip_perf,
                extra_cflags=extra_cflags,
                extra_cxxflags=extra_cxxflags,
                cc_override=cc_override,
                cxx_override=cxx_override,
                runner=runner,
                isa=isa,
                result_dir=child_results,
            )
            dep_jobs[name] = job
            _progress(
                f"[{index}/{total}] {name}: "
                f"{'PASS' if job.ok else 'FAIL'} ({_job_stage_line(job)})"
            )
            if debug:
                _emit_job_debug(progress, name, job)
            mismatch = False
            mismatch_reason = "compiler_mismatch"
            if reference_job is None:
                reference_job = job
            elif not compilers_match(reference_job, job):
                mismatch = True
            if required_needles and not preset_flags_present(job, required_needles):
                mismatch = True
                mismatch_reason = "missing_preset_flags"
            if mismatch:
                compiler_consistent = False
                failure_reason = "COMPILER_MISMATCH"
                final_status = "FAIL"
                _progress(f"[{index}/{total}] {name}: FAIL ({mismatch_reason})")
                dep_entries.append(
                    component_entry(
                        name=name,
                        version=node.version,
                        catalog_ref=node.catalog_ref,
                        job=job,
                        reason=mismatch_reason,
                        extra={"fingerprint": expected_compiler_fingerprint(job)},
                    )
                )
                for rest in resolved.build_order[resolved.build_order.index(name) + 1 :]:
                    rn = resolved.graph.nodes[rest]
                    dep_entries.append(
                        component_entry(
                            name=rest,
                            version=rn.version,
                            catalog_ref=rn.catalog_ref,
                            job=None,
                            reason="NOT_RUN",
                        )
                    )
                break

            if not job.ok:
                failure_reason = "DEPENDENCY_BUILD_FAILED"
                final_status = "FAIL"
                detail = ""
                for row in reversed(job.pipeline_results):
                    if str(row.get("status")) == "failed":
                        detail = str(row.get("detail") or "")[:200]
                        break
                if detail:
                    _progress(f"[{index}/{total}] {name}: detail: {detail}")
                dep_entries.append(
                    component_entry(
                        name=name,
                        version=node.version,
                        catalog_ref=node.catalog_ref,
                        job=job,
                        reason=failure_reason,
                    )
                )
                for rest in resolved.build_order[resolved.build_order.index(name) + 1 :]:
                    rn = resolved.graph.nodes[rest]
                    dep_entries.append(
                        component_entry(
                            name=rest,
                            version=rn.version,
                            catalog_ref=rn.catalog_ref,
                            job=None,
                            reason="NOT_RUN",
                        )
                    )
                break

            extra: dict[str, Any] = {}
            if name == "zlib":
                zcheck = verify_zlib_in_prefix(prefix)
                extra["prefix_artifacts"] = zcheck
                if not zcheck["ok"]:
                    failure_reason = "DEPENDENCY_INSTALL_MISSING"
                    final_status = "FAIL"
                    dep_entries.append(
                        component_entry(
                            name=name,
                            version=node.version,
                            catalog_ref=node.catalog_ref,
                            job=job,
                            reason=failure_reason,
                            extra=extra,
                        )
                    )
                    break
            elif name == "openssl":
                ocheck = verify_openssl_in_prefix(prefix)
                extra["prefix_artifacts"] = ocheck
                if not ocheck["ok"]:
                    failure_reason = "DEPENDENCY_INSTALL_MISSING"
                    final_status = "FAIL"
                    dep_entries.append(
                        component_entry(
                            name=name,
                            version=node.version,
                            catalog_ref=node.catalog_ref,
                            job=job,
                            reason=failure_reason,
                            extra=extra,
                        )
                    )
                    break

            dep_entries.append(
                component_entry(
                    name=name,
                    version=node.version,
                    catalog_ref=node.catalog_ref,
                    job=job,
                    extra=extra or None,
                )
            )
        else:
            # loop completed without break — build application
            app_ref = f"{manifest.application}@{manifest.version}"
            if manifest.application_build and manifest.application_build.catalog_ref:
                app_ref = manifest.application_build.catalog_ref
            app_args = rewrite_app_configure_args(
                app_build_options(manifest),
                prefix=prefix.prefix,
                application_dependencies=list(manifest.application_dependencies),
            )
            _progress(
                f"app {manifest.application}@{manifest.version}: building against prefix …"
            )
            app_job = run_stack_component(
                self.farm,
                catalog_ref=app_ref,
                toolchain_id=tid,
                preset_name=preset_name,
                prefix=prefix,
                install=False,
                build_args_override=app_args,
                skip_test=skip_test,
                skip_perf=skip_perf,
                extra_cflags=extra_cflags,
                extra_cxxflags=extra_cxxflags,
                cc_override=cc_override,
                cxx_override=cxx_override,
                runner=runner,
                isa=isa,
                result_dir=result_root / "application",
            )
            _progress(
                f"app {manifest.application}: "
                f"{'PASS' if app_job.ok else 'FAIL'} ({_job_stage_line(app_job)})"
            )
            if debug:
                _emit_job_debug(progress, "app", app_job)
            if reference_job is not None and not compilers_match(reference_job, app_job):
                compiler_consistent = False
                failure_reason = "COMPILER_MISMATCH"
                final_status = "FAIL"
            elif not app_job.ok:
                # Distinguish build vs test
                stages = {str(r.get("name")): str(r.get("status")) for r in app_job.pipeline_results}
                if stages.get("build") == "failed":
                    failure_reason = "APPLICATION_BUILD_FAILED"
                elif stages.get("test") == "failed":
                    failure_reason = "APPLICATION_TEST_FAILED"
                else:
                    failure_reason = "APPLICATION_FAILED"
                final_status = "FAIL"
            else:
                conf_args = ["./configure", *app_args]
                link_provenance = verify_curl_prefix_link(
                    build_dir=prefix.component_build_dir(app_ref),
                    prefix=prefix,
                    configure_args=conf_args,
                    libs=list(manifest.application_dependencies),
                )
                if not link_provenance.get("ok"):
                    ldd = link_provenance.get("ldd") or {}
                    if any(v == "system_or_other" for v in ldd.values()):
                        failure_reason = "SYSTEM_LIBRARY_FALLBACK"
                        final_status = "FAIL"

        # If we broke out of dep loop, application stays NOT_RUN
        if app_job is None and final_status != "PASS":
            _progress(f"app {manifest.application}: NOT_RUN ({failure_reason or final_status})")
        app_result = {
            "build": "NOT_RUN",
            "link": "NOT_RUN",
            "test": "NOT_RUN",
            "install": "NOT_RUN",
            "status": "NOT_RUN",
            "result_dir": "unavailable",
        }
        if app_job is not None:
            app_entry = component_entry(
                name=manifest.application.split("/")[-1],
                version=manifest.version,
                catalog_ref=f"{manifest.application}@{manifest.version}",
                job=app_job,
                reason=failure_reason,
                extra={"link_provenance": link_provenance} if link_provenance else None,
            )
            app_result = {
                "build": app_entry["build"],
                "link": (
                    "PASS"
                    if link_provenance and link_provenance.get("ok")
                    else (
                        "FAIL"
                        if failure_reason == "SYSTEM_LIBRARY_FALLBACK"
                        else ("PASS" if app_entry["build"] == "PASS" else "NOT_RUN")
                    )
                ),
                "test": app_entry["test"],
                "install": app_entry["install"],
                "status": app_entry["status"] if final_status == "PASS" else (
                    app_entry["status"] if app_job else "NOT_RUN"
                ),
                "result_dir": app_job.result_dir,
                "compiler": app_entry.get("compiler"),
                "pipeline_results": app_job.pipeline_results,
            }
            if final_status == "PASS" and app_job.ok:
                app_result["status"] = "PASS"

        if not compiler_consistent and final_status == "PASS":
            final_status = "FAIL"
            failure_reason = failure_reason or "COMPILER_MISMATCH"

        artifact = write_stack_run_json(
            farm=self.farm,
            path=result_root / "run.json",
            run_id=run_id,
            application=manifest.application,
            version=manifest.version,
            toolchain_id=tid,
            flags_preset=preset_name,
            prefix=prefix,
            dependencies=dep_entries,
            application_result=app_result,
            final_status=final_status,
            failure_reason=failure_reason,
            compiler_consistent=compiler_consistent,
            link_provenance=link_provenance,
            application_job=app_job,
            runner=runner or "host",
        )
        _progress(f"final: {final_status}  →  {result_root / 'run.json'}")
        return StackRunResult(
            ok=final_status == "PASS",
            final_status=final_status,
            run_id=run_id,
            result_dir=result_root,
            artifact=artifact,
            resolved=resolved,
            dependency_jobs=dep_jobs,
            application_job=app_job,
            failure_reason=failure_reason,
        )
