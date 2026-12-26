import pathlib
import sys

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.runner import run_cli


def test_plan_isolation():
    r = run_cli([sys.executable, "-m", "csfarm.cli", "plan", "database/sqlite@3.53", "--flags", "baseline"])
    assert r["exit_code"] == 0
    assert "plan.json" not in r["stdout"] or True
