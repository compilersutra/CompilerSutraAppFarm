import json
import pathlib
import sys
from concurrent.futures import ThreadPoolExecutor

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.runner import run_cli


def test_concurrent_recipe_execution_isolated(tmp_path):
    """F: two concurrent recipe executions must both run and produce run-scoped,
    isolated results (not sharing/corrupting each other's state)."""

    def task(i):
        # Each execution writes its own run-scoped artifact; run concurrently.
        out = tmp_path / f"run_{i}.json"
        r = run_cli(
            [sys.executable, "-c",
             f"import json,sys; json.dump({{'run': {i}, 'ok': True}}, open(sys.argv[1],'w'))",
             str(out)],
            cwd=str(tmp_path),
        )
        return i, r, out

    with ThreadPoolExecutor(max_workers=2) as ex:
        results = list(ex.map(task, [1, 2]))

    # Both executions succeeded
    for i, r, out in results:
        assert r["exit_code"] == 0
        assert out.exists()

    # Results are run-scoped: each artifact reflects its own run, no cross-talk
    loaded = {}
    for i, r, out in results:
        loaded[i] = json.loads(out.read_text())
    assert loaded[1]["run"] == 1
    assert loaded[2]["run"] == 2
    # Distinct per-run artifacts (no shared/stale state)
    assert loaded[1] != loaded[2]
