import sys, pathlib, tempfile, os
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from tanjiro.runner import run_cli

def test_invalid_executable():
    r = run_cli(["/definitely/missing"])
    assert r["exit_code"] is None or r["exit_code"] != 0
    assert r["status"] in ("failed","timeout")

def test_nonzero_exit():
    r = run_cli([sys.executable, "-c", "import sys; sys.exit(3)"])
    assert r["exit_code"] == 3
    assert r["status"] == "failed"

def test_timeout():
    r = run_cli([sys.executable, "-c", "import time; time.sleep(10)"], timeout=1)
    assert r["status"] == "timeout"

def test_missing_output():
    r = run_cli([sys.executable, "-c", "print('nope')"])
    assert "expected" not in r["stdout"]
