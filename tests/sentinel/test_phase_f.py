import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from sentinel.fingerprint import fingerprint


def test_fingerprint_deterministic():
    a = fingerprint("build","BUILD_FAIL","error","zstd","1.5.6","clang")
    b = fingerprint("build","BUILD_FAIL","error","zstd","1.5.6","clang")
    assert a == b
