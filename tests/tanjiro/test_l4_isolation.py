import sys, pathlib, tempfile, os
sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.workspaces import workspace
from tanjiro.runner import run_cli

def test_unique_workspaces():
    with workspace() as a, workspace() as b:
        assert a != b
        (a/"x").write_text("1")
        assert (b/"x").exists() is False

def test_repeated_cli_no_stale():
    r1 = run_cli([sys.executable, "-m", "csfarm.cli", "version"])
    r2 = run_cli([sys.executable, "-m", "csfarm.cli", "version"])
    assert r1["stdout"] == r2["stdout"]
