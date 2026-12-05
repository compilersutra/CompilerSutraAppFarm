# SPDX-License-Identifier: Apache-2.0
"""Integration: stack run curl closure (zlib → curl) under one toolchain."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from csfarm.resolve import FarmSession
from csfarm.stack.session import StackSession

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.integration
def test_stack_run_curl_zlib_baseline() -> None:
    farm = FarmSession(ROOT, ROOT / "configs" / "default.yaml")
    result = StackSession(farm).run(
        "networking/curl@8.11.1",
        toolchain_id="clang",
        preset_name="baseline",
        skip_perf=True,
    )
    assert result.final_status == "PASS", result.failure_reason
    assert result.ok
    assert set(result.dependency_jobs) >= {"zlib", "openssl"}
    assert result.dependency_jobs["zlib"].ok
    assert result.dependency_jobs["openssl"].ok
    assert result.application_job is not None and result.application_job.ok
    path = result.result_dir / "run.json"
    assert path.is_file()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["mode"] == "stack"
    assert data["final_status"] == "PASS"
    assert data["compiler_consistent"] is True
    assert data["application_result"]["test"] == "PASS"
    names = [d["name"] for d in data["closure"]["dependencies"]]
    assert names == ["zlib", "openssl"]
    for name in names:
        entry = next(d for d in data["closure"]["dependencies"] if d["name"] == name)
        assert entry["build"] == "PASS"
        assert entry["install"] == "PASS"
