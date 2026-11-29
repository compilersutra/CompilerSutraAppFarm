# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
from pathlib import Path

import pytest

from csfarm.resolve import FarmSession
from csfarm.run_artifact import (
    RUN_SCHEMA_VERSION,
    enrich_run_dict,
    resolve_cc_overrides,
    stages_summary,
    write_json_with_history,
)

ROOT = Path(__file__).resolve().parents[1]


def test_resolve_cc_overrides_derive_cxx(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CSFARM_CC", raising=False)
    monkeypatch.delenv("CSFARM_CXX", raising=False)
    cc, cxx = resolve_cc_overrides("/opt/llvm/bin/clang", None)
    assert cc == "/opt/llvm/bin/clang"
    assert cxx == "/opt/llvm/bin/clang++"
    monkeypatch.setenv("CSFARM_CC", "/tmp/gcc")
    monkeypatch.setenv("CSFARM_CXX", "/tmp/g++")
    cc2, cxx2 = resolve_cc_overrides(None, None)
    assert cc2 == "/tmp/gcc" and cxx2 == "/tmp/g++"


def test_plan_local_cc_override() -> None:
    session = FarmSession(ROOT, ROOT / "configs" / "default.yaml")
    job = session.plan(
        "database/sqlite@3.53",
        toolchain_id="clang",
        preset_name="baseline",
        cc_override="/opt/my/clang",
        cxx_override="/opt/my/clang++",
    )
    assert job.compiler.cc == "/opt/my/clang"
    assert job.compiler.cxx == "/opt/my/clang++"
    assert "/host" in job.result_dir or job.result_dir.endswith("/host")
    art = job.as_artifact_dict(session.root, session.toolchains.get("clang"))
    assert art["schema_version"] == RUN_SCHEMA_VERSION
    assert art["appfarm_version"] == "0.1.2"
    assert "timestamp" in art and art["timestamp"]
    assert art["measurement_type"] == "plan"
    assert "host" in art and "os" in art["host"]
    assert art["source"]["url"]
    assert "stages" in art


def test_run_json_schema_validates_plan_artifact() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    session = FarmSession(ROOT, ROOT / "configs" / "default.yaml")
    job = session.plan(
        "database/sqlite@3.53",
        toolchain_id="clang",
        preset_name="baseline",
    )
    art = job.as_artifact_dict(session.root, session.toolchains.get("clang"))
    schema = json.loads((ROOT / "schemas" / "run.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance=art, schema=schema)


def test_write_json_with_history(tmp_path: Path) -> None:
    path = tmp_path / "run.json"
    write_json_with_history(path, {"ok": True})
    assert path.is_file()
    siblings = list(tmp_path.glob("run-*.json"))
    assert len(siblings) == 1
    assert json.loads(path.read_text(encoding="utf-8"))["ok"] is True


def test_stages_summary() -> None:
    s = stages_summary(
        [
            {"name": "fetch", "status": "ok"},
            {"name": "build", "status": "failed"},
        ]
    )
    assert s["fetch"] == "ok"
    assert s["build"] == "failed"


def test_enrich_keeps_base_fields() -> None:
    from csfarm.models import Toolchain

    tc = Toolchain(id="clang", cc="clang", cxx="clang++")
    out = enrich_run_dict(
        {
            "mode": "run",
            "ok": True,
            "status": "ok",
            "app_id": "database/sqlite",
            "version": "3.53",
            "toolchain_id": "clang",
            "preset": "baseline",
            "backend": "cpu",
            "requires": [],
            "runner": "host",
            "isa": "x86_64",
            "emulated": False,
            "compiler": {"cc": "clang", "cxx": "clang++", "flags": {}, "env": {}},
            "pipeline_results": [{"name": "build", "status": "ok"}],
            "csperf": {},
            "overlays": [],
            "csperf_command": None,
            "result_dir": "/tmp",
        },
        root=ROOT,
        toolchain=tc,
        measurement_type="correctness",
    )
    assert out["schema_version"] == 2
    assert out["app_id"] == "database/sqlite"
    assert out["stages"]["build"] == "ok"
