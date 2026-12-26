import sys, pathlib, tempfile
sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.runner import run_cli

def test_two_runs_independent():
    r1 = run_cli([sys.executable, "-m", "csfarm.cli", "version"])
    r2 = run_cli([sys.executable, "-m", "csfarm.cli", "version"])
    assert r1["exit_code"] == 0
    assert r2["exit_code"] == 0
    assert r1["stdout"] == r2["stdout"]
    assert r1["stderr"] == ""
    assert r2["stderr"] == ""
