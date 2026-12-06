# SPDX-License-Identifier: Apache-2.0
"""M1 P0: backend contracts, target resolution, no CPU fallback."""

from __future__ import annotations

import pytest

from csfarm.backends import (
    BackendError,
    declared_app_backends,
    intersect_backends,
    normalize_farm_backend,
    resolve_recipe_for_backend,
)
from csfarm.models import Recipe


def _legacy_cpu_recipe() -> Recipe:
    return Recipe.model_validate(
        {
            "version": "1.0",
            "source": {"kind": "archive", "url": "https://example.com/a.tgz", "ref": ""},
            "build": {"system": "cmake", "args": ["-DFOO=1"]},
            "test": {"command": ["./bench", "--cpu"], "timeout_sec": 60},
            "perf": {
                "csperf": {
                    "enabled": True,
                    "backend": "cpu",
                    "workload": ["./bench", "--cpu", "--iters", "5"],
                }
            },
        }
    )


def _dual_recipe() -> Recipe:
    return Recipe.model_validate(
        {
            "schema_version": 2,
            "version": "1.2.0",
            "source": {"kind": "archive", "url": "https://example.com/fft.tgz", "ref": ""},
            "build": {"system": "cmake", "args": ["-DENABLE_CPU=ON", "-DENABLE_HIP=ON"]},
            "test": {"command": ["./build/bench", "--device", "cpu", "--smoke"]},
            "perf": {
                "csperf": {
                    "enabled": True,
                    "backend": "cpu",
                    "workload": ["./build/bench", "--device", "cpu", "--iters", "20"],
                }
            },
            "targets": {
                "cpu": {
                    "test": {
                        "command": ["./build/bench", "--device", "cpu", "--smoke"],
                        "timeout_sec": 120,
                    },
                    "perf": {
                        "csperf": {
                            "backend": "cpu",
                            "workload": ["./build/bench", "--device", "cpu", "--iters", "20"],
                        }
                    },
                },
                "hip": {
                    "requires": ["runtime:hip", "device:gpu"],
                    "test": {
                        "command": ["./build/bench", "--device", "hip", "--smoke"],
                        "timeout_sec": 180,
                    },
                    "perf": {
                        "csperf": {
                            "backend": "hip",
                            "workload": ["./build/bench", "--device", "hip", "--iters", "20"],
                        }
                    },
                },
            },
        }
    )


def test_normalize_rejects_gpu_alias():
    with pytest.raises(BackendError, match="concrete"):
        normalize_farm_backend("gpu")


def test_normalize_cpu_default():
    assert normalize_farm_backend(None) == "cpu"
    assert normalize_farm_backend("HIP") == "hip"


def test_legacy_cpu_ok_hip_unavailable():
    r = _legacy_cpu_recipe()
    cpu = resolve_recipe_for_backend(r, "cpu")
    assert cpu.test is not None
    assert cpu.test.command[0] == "./bench"
    with pytest.raises(BackendError, match="no targets"):
        resolve_recipe_for_backend(r, "hip")


def test_dual_targets_authoritative_no_fallback():
    r = _dual_recipe()
    cpu = resolve_recipe_for_backend(r, "cpu")
    hip = resolve_recipe_for_backend(r, "hip")
    assert cpu.test.command[2] == "cpu"
    assert hip.test.command[2] == "hip"
    assert hip.perf.csperf.backend == "hip"
    assert hip.perf.csperf.workload[2] == "hip"
    with pytest.raises(BackendError, match="UNAVAILABLE"):
        resolve_recipe_for_backend(r, "opencl")


def test_intersect_never_invents():
    assert intersect_backends(["cpu", "hip"], ["cpu", "hip", "opencl"]) == ["cpu", "hip"]
    assert intersect_backends(["cpu"], ["hip"]) == []


def test_declared_app_backends_default():
    assert declared_app_backends([]) == ["cpu"]
    assert declared_app_backends(["hip", "cpu"]) == ["cpu", "hip"]
