import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from sentinel.assertions import assert_exit
from sentinel.executor import execute
from sentinel.planner import Plan


def test_cli_list():
    import sys as _sys
    plan = Plan("cli-list", "cli", [_sys.executable, "-m", "csfarm.cli", "list"], 0)
    res = execute(plan)
    assert assert_exit(res, 0)
    assert "App registry" in res["stdout"]

def test_cli_toolchains():
    import sys as _sys
    plan = Plan("cli-toolchains", "cli", [_sys.executable, "-m", "csfarm.cli", "toolchains"], 0)
    res = execute(plan)
    assert assert_exit(res, 0)

def test_invalid_command():
    import sys as _sys
    plan = Plan("cli-invalid", "cli", [_sys.executable, "-m", "csfarm.cli", "nope"], 1)
    res = execute(plan)
    assert res["exit_code"] != 0
