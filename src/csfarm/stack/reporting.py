# SPDX-License-Identifier: Apache-2.0
"""Parent stack-run.json aggregation (honest NOT_RUN / FAIL / PASS)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from csfarm import __version__
from csfarm.resolve import FarmSession, ResolvedCompileJob
from csfarm.run_artifact import (
    RUN_SCHEMA_VERSION,
    UNAVAILABLE,
    compiler_version_banner,
    farm_git_sha,
    host_info,
    utc_timestamp,
    write_json_with_history,
)
from csfarm.stack.prefix import StackPrefix

Status = str  # PASS | FAIL | NOT_RUN | UNAVAILABLE


def _stage_status(job: ResolvedCompileJob | None, stage: str) -> Status:
    if job is None:
        return "NOT_RUN"
    if job.status == "unavailable":
        return "UNAVAILABLE"
    by_name = {str(r.get("name")): str(r.get("status")) for r in job.pipeline_results}
    raw = by_name.get(stage)
    if raw is None:
        return "NOT_RUN"
    if raw == "ok":
        return "PASS"
    if raw == "failed":
        return "FAIL"
    if raw == "skipped":
        return "NOT_RUN"
    if raw == "unavailable":
        return "UNAVAILABLE"
    return raw.upper() if raw else "NOT_RUN"


def component_entry(
    *,
    name: str,
    version: str,
    catalog_ref: str | None,
    job: ResolvedCompileJob | None,
    reason: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": name,
        "version": version,
        "catalog_ref": catalog_ref or UNAVAILABLE,
        "build": _stage_status(job, "build"),
        "install": _stage_status(job, "install"),
        "test": _stage_status(job, "test"),
        "result_dir": job.result_dir if job else UNAVAILABLE,
        "status": (
            "PASS"
            if job and job.ok
            else ("FAIL" if job and job.status == "failed" else ("UNAVAILABLE" if job else "NOT_RUN"))
        ),
    }
    if job is not None:
        entry["compiler"] = {
            "cc": job.compiler.cc,
            "cxx": job.compiler.cxx,
            "cflags": list(job.compiler.flags.cflags),
            "cxxflags": list(job.compiler.flags.cxxflags),
            "ldflags": list(job.compiler.flags.ldflags),
        }
        entry["pipeline_results"] = job.pipeline_results
        entry["source"] = job.source or {
            "kind": UNAVAILABLE,
            "url": UNAVAILABLE,
            "ref": UNAVAILABLE,
        }
        entry["source_checksum"] = job.source_checksum or UNAVAILABLE
    if reason:
        entry["reason"] = reason
    if extra:
        entry.update(extra)
    return entry


def _stack_stages(
    dependencies: list[dict[str, Any]],
    application_result: dict[str, Any],
    *,
    final_status: Status,
) -> dict[str, str]:
    """Parent stages describe the closure experiment, not a single-app pipeline."""
    dep_statuses = [str(d.get("status", "NOT_RUN")) for d in dependencies]
    if not dependencies:
        closure = "NOT_RUN"
    elif any(s == "FAIL" for s in dep_statuses):
        closure = "FAIL"
    elif any(s == "UNAVAILABLE" for s in dep_statuses):
        closure = "UNAVAILABLE"
    elif any(s == "NOT_RUN" for s in dep_statuses):
        closure = "NOT_RUN" if final_status != "PASS" else "PASS"
    else:
        closure = "PASS"
    return {
        "closure": closure,
        "application_build": str(application_result.get("build", "NOT_RUN")),
        "application_link": str(application_result.get("link", "NOT_RUN")),
        "application_test": str(application_result.get("test", "NOT_RUN")),
        "final": final_status,
    }


def _closure_sources(
    dependencies: list[dict[str, Any]],
    application: str,
    version: str,
    application_job: ResolvedCompileJob | None,
) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for dep in dependencies:
        src = dep.get("source")
        if isinstance(src, dict):
            sources.append(
                {
                    "component": dep.get("name"),
                    "catalog_ref": dep.get("catalog_ref"),
                    **src,
                    "source_checksum": dep.get("source_checksum", UNAVAILABLE),
                }
            )
        else:
            sources.append(
                {
                    "component": dep.get("name"),
                    "catalog_ref": dep.get("catalog_ref", UNAVAILABLE),
                    "kind": UNAVAILABLE,
                    "url": UNAVAILABLE,
                    "ref": UNAVAILABLE,
                    "source_checksum": UNAVAILABLE,
                }
            )
    if application_job is not None:
        sources.append(
            {
                "component": application,
                "catalog_ref": f"{application}@{version}",
                **(application_job.source or {"kind": UNAVAILABLE, "url": UNAVAILABLE, "ref": UNAVAILABLE}),
                "source_checksum": application_job.source_checksum or UNAVAILABLE,
            }
        )
    else:
        sources.append(
            {
                "component": application,
                "catalog_ref": f"{application}@{version}",
                "kind": UNAVAILABLE,
                "url": UNAVAILABLE,
                "ref": UNAVAILABLE,
                "source_checksum": UNAVAILABLE,
                "note": "application NOT_RUN",
            }
        )
    return sources


def write_stack_run_json(
    *,
    farm: FarmSession,
    path: Path,
    run_id: str,
    application: str,
    version: str,
    toolchain_id: str,
    flags_preset: str | None,
    prefix: StackPrefix,
    dependencies: list[dict[str, Any]],
    application_result: dict[str, Any],
    final_status: Status,
    failure_reason: str | None,
    compiler_consistent: bool,
    link_provenance: dict[str, Any] | None = None,
    application_job: ResolvedCompileJob | None = None,
    runner: str = "host",
) -> dict[str, Any]:
    toolchain = farm.toolchains.get(toolchain_id)
    compiler_block: dict[str, Any] | None = None
    if isinstance(application_result.get("compiler"), dict):
        compiler_block = dict(application_result["compiler"])
    elif dependencies:
        for dep in dependencies:
            if isinstance(dep.get("compiler"), dict):
                compiler_block = dict(dep["compiler"])
                break
    if compiler_block is not None:
        cc = str(compiler_block.get("cc") or "")
        compiler_block["version"] = compiler_version_banner(toolchain, cc)

    # Primary source = application under test when it ran; else honest unavailable.
    if application_job is not None and application_job.source:
        primary_source = dict(application_job.source)
        primary_checksum = application_job.source_checksum or UNAVAILABLE
    else:
        primary_source = {
            "kind": UNAVAILABLE,
            "url": UNAVAILABLE,
            "ref": UNAVAILABLE,
            "note": "stack parent has no single source; see sources[]",
        }
        primary_checksum = UNAVAILABLE

    payload: dict[str, Any] = {
        "schema_version": RUN_SCHEMA_VERSION,
        "mode": "stack",
        "run_id": run_id,
        "ok": final_status == "PASS",
        "final_status": final_status,
        "failure_reason": failure_reason if failure_reason else None,
        "application": {"name": application, "version": version},
        "toolchain": {
            "id": toolchain_id,
            "flags_preset": flags_preset or "default",
        },
        "prefix": str(prefix.prefix),
        "compiler_consistent": compiler_consistent,
        "compiler": compiler_block,
        "closure": {
            "status": final_status if final_status != "PASS" else "PASS",
            "dependencies": dependencies,
        },
        "application_result": application_result,
        "link_provenance": link_provenance or {"status": UNAVAILABLE},
        "status": "ok"
        if final_status == "PASS"
        else ("unavailable" if final_status == "UNAVAILABLE" else "failed"),
        "appfarm_version": __version__,
        "timestamp": utc_timestamp(),
        "farm_git_sha": farm_git_sha(farm.root),
        "host": host_info(),
        "measurement_type": "correctness",
        "runner": runner,
        "runner_detail": "native" if runner == "host" else UNAVAILABLE,
        "stages": _stack_stages(dependencies, application_result, final_status=final_status),
        "source": primary_source,
        "source_checksum": primary_checksum,
        "sources": _closure_sources(dependencies, application, version, application_job),
    }
    write_json_with_history(path, payload)
    return payload
