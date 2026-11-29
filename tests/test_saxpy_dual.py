# SPDX-License-Identifier: Apache-2.0
"""M1-09: hpc/saxpy dual-backend resolve + CPU run smoke."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from csfarm.backends import resolve_recipe_for_backend
from csfarm.catalog import Catalog
from csfarm.models import Recipe
from csfarm.resolve import FarmSession

ROOT = Path(__file__).resolve().parents[1]


def test_saxpy_app_declares_cpu_hip():
    cat = Catalog(ROOT / "apps")
    app = cat.get("hpc/saxpy")
    assert set(app.identity.backends) == {"cpu", "hip"}
    ver, recipe = app.load_recipe("0.1.0")
    assert ver == "0.1.0"
    assert "cpu" in recipe.targets and "hip" in recipe.targets
    assert recipe.source.kind == "local"


def test_saxpy_targets_no_fallback():
    data = json.loads(
        (ROOT / "apps/hpc/saxpy/versions/0.1.0/recipe.json").read_text(encoding="utf-8")
    )
    recipe = Recipe.model_validate(data)
    cpu = resolve_recipe_for_backend(recipe, "cpu")
    hip = resolve_recipe_for_backend(recipe, "hip")
    assert cpu.test.command[2] == "cpu"
    assert hip.test.command[2] == "hip"
    assert hip.perf.csperf.backend == "hip"


@pytest.mark.integration
def test_saxpy_cpu_run_ok():
    session = FarmSession(ROOT, ROOT / "configs" / "default.yaml")
    job = session.run(
        "hpc/saxpy@0.1.0",
        toolchain_id="clang",
        preset_name="baseline",
        backend="cpu",
        skip_perf=True,
    )
    assert job.ok
    assert job.backend == "cpu"
    assert job.status == "ok"


@pytest.mark.integration
def test_saxpy_hip_unavailable_no_cpu_fallback():
    session = FarmSession(ROOT, ROOT / "configs" / "default.yaml")
    job = session.run(
        "hpc/saxpy@0.1.0",
        toolchain_id="clang",
        preset_name="baseline",
        backend="hip",
        skip_perf=True,
    )
    # This host has hipcc but no /dev/kfd in the agent environment.
    if job.status == "unavailable":
        assert job.backend == "hip"
        assert job.ok is False
        assert job.pipeline_results[0]["name"] == "readiness"
        return
    # Real GPU lab: full HIP path should pass test.
    assert job.ok
    assert job.backend == "hip"
    assert job.status == "ok"
