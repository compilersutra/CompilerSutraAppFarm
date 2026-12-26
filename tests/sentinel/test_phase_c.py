import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
import tempfile

from sentinel.assertions import assert_exit
from sentinel.evidence import save
from sentinel.executor import execute
from sentinel.lifecycle import State, transition
from sentinel.planner import plan_cli_help


def test_lifecycle_transition():
    assert transition(State.PLANNED, State.READY) == State.READY

def test_success():
    plan = plan_cli_help()
    res = execute(plan)
    assert assert_exit(res, 0)
    assert res["state"] == "COMPLETED"

def test_failure():
    from sentinel.planner import Plan
    plan = Plan("bad", "cli", ["definitely-missing"], 0)
    res = execute(plan)
    assert res["state"] == "BLOCKED"

def test_evidence():
    plan = plan_cli_help()
    res = execute(plan)
    with tempfile.TemporaryDirectory() as d:
        save(res, pathlib.Path(d))
        assert len(list(pathlib.Path(d).glob("*.json"))) == 1
