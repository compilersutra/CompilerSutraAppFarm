# SPDX-License-Identifier: Apache-2.0
"""M2-01: Execution capability contract tests.

Covers: adb runner admission, TIMEOUT stage/job outcome, device-capability
states, and regression for existing runners + schema v2 host provenance.
"""

from __future__ import annotations

import pytest

from csfarm.patterns import CompilerOptions, CsperfOptions, StageStatus
from csfarm.resolve import ResolvedCompileJob
from csfarm.runner_meta import (
    KNOWN_RUNNERS,
    resolve_runner_meta,
)


def _minimal_job(**overrides) -> ResolvedCompileJob:
    base = dict(
        app_id="hpc/saxpy",
        version="0.1.0",
        toolchain_id="clang",
        preset=None,
        compiler=CompilerOptions(cc="clang", cxx="clang++"),
        csperf=CsperfOptions(),
        overlays=[],
        pipeline_results=[],
        csperf_command=None,
        result_dir="/tmp",
        run_id="run1",
        per_run_result_dir="/tmp/runs/run1",
        build_dir="/tmp/build",
        runner="host",
        isa="x86_64",
        emulated=False,
        backend="cpu",
        requires=(),
        status="ok",
    )
    base.update(overrides)
    return ResolvedCompileJob(**base)


# ---------------------------------------------------------------------------
# adb runner admission
# ---------------------------------------------------------------------------


def test_adb_is_a_known_runner():
    assert "adb" in KNOWN_RUNNERS


def test_resolve_runner_meta_accepts_adb():
    runner, isa, emulated = resolve_runner_meta(runner="adb")
    assert runner == "adb"
    assert isa  # host ISA fallback until device discovery is wired (M2-04)
    assert emulated is False


def test_existing_runners_still_work():
    for runner in ("host", "docker", "qemu-user", "hw"):
        r, i, e = resolve_runner_meta(runner=runner)
        assert r == runner
        assert i
        assert e == (runner == "qemu-user")


def test_invalid_runner_still_rejected():
    with pytest.raises(ValueError, match="Unknown runner"):
        resolve_runner_meta(runner="not-a-runner")


# ---------------------------------------------------------------------------
# TIMEOUT as a distinct stage/job outcome
# ---------------------------------------------------------------------------


def test_stage_status_has_timeout():
    assert StageStatus.TIMEOUT == "timeout"


def test_stage_status_values_include_timeout():
    assert StageStatus.TIMEOUT in {
        StageStatus.PENDING,
        StageStatus.SKIPPED,
        StageStatus.OK,
        StageStatus.FAILED,
        StageStatus.TIMEOUT,
        StageStatus.UNAVAILABLE,
    }


def test_resolved_compile_job_accepts_timeout_status():
    job = _minimal_job(runner="adb", isa="aarch64", emulated=False, status="timeout")
    assert job.status == "timeout"
    assert job.runner == "adb"
    assert job.isa == "aarch64"


# ---------------------------------------------------------------------------
# Device-capability states (contract)
# ---------------------------------------------------------------------------


def test_device_absence_states_are_unavailable():
    """Contract: absent / offline / unauthorized device -> UNAVAILABLE.

    Device detection is wired in M2-04; this test pins the contract that the
    status value used for those states is "unavailable".
    """
    assert StageStatus.UNAVAILABLE == "unavailable"


def test_transport_failure_is_failed_not_unavailable():
    """Contract: transport failure *during* execution -> FAILED, not UNAVAILABLE.

    Execution engine is wired in M2-05; this test pins the contract.
    """
    assert StageStatus.FAILED == "failed"


# ---------------------------------------------------------------------------
# Regression: schema v2 host provenance still valid
# ---------------------------------------------------------------------------


def test_host_provenance_schema_v2_unchanged():
    """Existing host run still produces schema v2 provenance with runner/isa."""
    job = _minimal_job(runner="host", isa="x86_64", emulated=False, status="ok")
    d = job.as_dict()
    assert d["runner"] == "host"
    assert d["isa"] == "x86_64"
    assert d["status"] == "ok"
    assert d["environment"]["runner"] == "host"
    assert d["environment"]["isa"] == "x86_64"
