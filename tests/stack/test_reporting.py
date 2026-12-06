# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path

from csfarm.patterns import CompilerOptions, CsperfOptions, FlagOptions
from csfarm.resolve import FarmSession, ResolvedCompileJob
from csfarm.stack.prefix import StackPrefix
from csfarm.stack.reporting import component_entry, write_stack_run_json

ROOT = Path(__file__).resolve().parents[2]


def _job(*, app_id: str = "networking/curl", ok: bool = True) -> ResolvedCompileJob:
    return ResolvedCompileJob(
        app_id=app_id,
        version="8.11.1",
        toolchain_id="clang",
        preset="sanitize",
        compiler=CompilerOptions(
            cc="clang",
            cxx="clang++",
            flags=FlagOptions(cflags=("-O1", "-fsanitize=address,undefined")),
        ),
        csperf=CsperfOptions(enabled=False),
        overlays=[],
        pipeline_results=[
            {"name": "fetch", "status": "ok", "detail": ""},
            {"name": "build", "status": "ok", "detail": ""},
            {"name": "test", "status": "ok", "detail": ""},
        ],
        csperf_command=None,
        result_dir="/tmp/app",
        mode="run",
        ok=ok,
        status="ok" if ok else "failed",
        source={"kind": "archive", "url": "https://example.test/curl.tgz", "ref": "8.11.1"},
        source_checksum="abc123",
    )


def test_stack_run_json_has_real_source_and_stages(tmp_path: Path) -> None:
    farm = FarmSession(ROOT, ROOT / "configs" / "default.yaml")
    prefix = StackPrefix(tmp_path / "stack")
    prefix.ensure()
    app_job = _job()
    zlib_job = ResolvedCompileJob(
        app_id="compression/zlib",
        version="1.3.1",
        toolchain_id="clang",
        preset="sanitize",
        compiler=app_job.compiler,
        csperf=CsperfOptions(enabled=False),
        overlays=[],
        pipeline_results=[
            {"name": "build", "status": "ok", "detail": ""},
            {"name": "install", "status": "ok", "detail": ""},
            {"name": "test", "status": "ok", "detail": ""},
        ],
        csperf_command=None,
        result_dir="/tmp/zlib",
        mode="run",
        ok=True,
        status="ok",
        source={"kind": "git", "url": "https://github.com/madler/zlib.git", "ref": "v1.3.1"},
        source_checksum="def456",
    )
    deps = [
        component_entry(
            name="zlib",
            version="1.3.1",
            catalog_ref="compression/zlib@1.3.1",
            job=zlib_job,
        )
    ]
    app_result = {
        "build": "PASS",
        "link": "PASS",
        "test": "PASS",
        "install": "NOT_RUN",
        "status": "PASS",
        "compiler": {
            "cc": "clang",
            "cxx": "clang++",
            "cflags": ["-O1", "-fsanitize=address,undefined"],
            "cxxflags": [],
            "ldflags": [],
        },
    }
    out = write_stack_run_json(
        farm=farm,
        path=tmp_path / "run.json",
        run_id="test-run",
        application="networking/curl",
        version="8.11.1",
        toolchain_id="clang",
        flags_preset="sanitize",
        prefix=prefix,
        dependencies=deps,
        application_result=app_result,
        final_status="PASS",
        failure_reason=None,
        compiler_consistent=True,
        application_job=app_job,
    )
    assert out["source"]["url"] == "https://example.test/curl.tgz"
    assert out["source_checksum"] == "abc123"
    assert out["stages"]["closure"] == "PASS"
    assert out["stages"]["application_test"] == "PASS"
    assert out["stages"]["final"] == "PASS"
    assert len(out["sources"]) == 2
    assert out["sources"][0]["component"] == "zlib"
    assert out["sources"][0]["url"].endswith("zlib.git")
    assert out["sources"][1]["component"] == "networking/curl"
