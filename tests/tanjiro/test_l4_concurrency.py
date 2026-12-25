import sys, pathlib, threading
from concurrent.futures import ThreadPoolExecutor
sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.runner import run_cli

def test_concurrent_cli_isolated():
    def task(i):
        r = run_cli([sys.executable, "-m", "csfarm.cli", "version"])
        return r["stdout"], r["exit_code"]
    with ThreadPoolExecutor(max_workers=2) as ex:
        outs = list(ex.map(task, [1,2]))
    assert all(o[1] == 0 for o in outs)
    assert len(set(o[0] for o in outs)) == 1
