# SPDX-License-Identifier: Apache-2.0
from csfarm.readiness import probe_backend


def test_cpu_readiness_ok():
    r = probe_backend("cpu")
    assert r.backend == "cpu"
    assert r.ok_for_run is True
    assert r.as_dict()["readiness"]["toolchain"] == "available"


def test_hip_readiness_dict_shape():
    r = probe_backend("hip")
    d = r.as_dict()
    assert d["backend"] == "hip"
    assert set(d["readiness"]) == {"toolchain", "runtime", "device", "execution"}
    # On this lab hipcc may be missing → not ok_for_run; never pretend CPU.
    assert isinstance(r.ok_for_run, bool)
