import os
import pathlib
import sys
import time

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

def test_timeout_captures_partial_stdout():
    """Timeout result must preserve partial stdout printed before the timeout."""
    r = run_cli([sys.executable, "-u", "-c", "print('partial stdout', flush=True); import time; time.sleep(10)"], timeout=1)
    assert r["status"] == "timeout"
    assert "partial stdout" in r["stdout"]

def test_timeout_captures_partial_stderr():
    """Timeout result must preserve partial stderr printed before the timeout."""
    r = run_cli([sys.executable, "-u", "-c", "import sys; print('partial stderr', file=sys.stderr, flush=True); import time; time.sleep(10)"], timeout=1)
    assert r["status"] == "timeout"
    assert "partial stderr" in r["stderr"]

def test_timeout_exit_code_is_none():
    """Timeout result must keep exit_code None (preserves main's classification)."""
    r = run_cli([sys.executable, "-c", "import time; time.sleep(10)"], timeout=1)
    assert r["status"] == "timeout"
    assert r["exit_code"] is None

def test_missing_output():
    r = run_cli([sys.executable, "-c", "print('nope')"])
    assert "expected" not in r["stdout"]

def test_invalid_cwd():
    r = run_cli([sys.executable, "-c", "print('ok')"], cwd="/definitely/missing/cwd")
    assert r["status"] == "failed"
    assert r["exit_code"] is None

def test_timeout_kills_child_process(tmp_path):
    """When a command spawns a child that sleeps, the child is killed on timeout."""
    child_script = tmp_path / "sleep_child.py"
    child_script.write_text("import time; time.sleep(60)\n")
    marker = tmp_path / "child_pid.txt"
    parent_code = (
        f"import subprocess, time, sys\n"
        f"child = subprocess.Popen([sys.executable, {str(child_script)!r}])\n"
        f"open({str(marker)!r}, 'w').write(str(child.pid))\n"
        f"time.sleep(60)\n"
    )
    r = run_cli([sys.executable, "-c", parent_code], timeout=1)
    assert r["status"] == "timeout"
    time.sleep(0.5)
    assert marker.exists(), "child PID marker was never written"
    child_pid = int(marker.read_text().strip())
    try:
        os.kill(child_pid, 0)
        raise AssertionError(f"child process {child_pid} survived timeout")
    except ProcessLookupError:
        pass  # Good — child was killed

def test_timeout_kills_grandchild_process(tmp_path):
    """When a command spawns a child that spawns a grandchild, all are killed on timeout."""
    gc_script = tmp_path / "sleep_gc.py"
    gc_script.write_text("import time; time.sleep(60)\n")
    child_script = tmp_path / "spawn_gc.py"
    marker = tmp_path / "grandchild_pid.txt"
    child_script.write_text(
        f"import subprocess, time, sys\n"
        f"gc = subprocess.Popen([sys.executable, {str(gc_script)!r}])\n"
        f"open({str(marker)!r}, 'w').write(str(gc.pid))\n"
        f"time.sleep(60)\n"
    )
    r = run_cli([sys.executable, str(child_script)], timeout=1)
    assert r["status"] == "timeout"
    time.sleep(0.5)
    assert marker.exists(), "grandchild PID marker was never written"
    gc_pid = int(marker.read_text().strip())
    try:
        os.kill(gc_pid, 0)
        raise AssertionError(f"grandchild process {gc_pid} survived timeout")
    except ProcessLookupError:
        pass  # Good — grandchild was killed


def test_large_stdout():
    """Large stdout is bounded in memory and flagged as truncated."""
    big = "A" * 5000
    r = run_cli([sys.executable, "-c", f"print('{big}')"], max_output=100)
    assert r["status"] == "ok"
    assert len(r["stdout"]) <= 120  # 100 + truncation marker
    assert r["stdout_truncated"] is True
    assert r["truncated"] is True
    assert "truncated" in r["stdout"]

def test_large_stderr():
    """Large stderr is bounded in memory and flagged as truncated."""
    big = "B" * 5000
    r = run_cli([sys.executable, "-c", f"import sys; print('{big}', file=sys.stderr)"], max_output=100)
    assert r["status"] == "ok"
    assert len(r["stderr"]) <= 120
    assert r["stderr_truncated"] is True
    assert r["truncated"] is True

def test_no_truncation_small_output():
    """Small output is not truncated."""
    r = run_cli([sys.executable, "-c", "print('small')"])
    assert r["status"] == "ok"
    assert r["stdout"] == "small\n"
    assert r["stdout_truncated"] is False
    assert r["stderr_truncated"] is False
    assert r["truncated"] is False

def test_log_path_writes_full_output(tmp_path):
    """When log_path is given, the complete (untruncated) output is written to the log."""
    log = tmp_path / "output.log"
    big = "C" * 5000
    r = run_cli([sys.executable, "-c", f"print('{big}')"], max_output=100, log_path=log)
    assert r["status"] == "ok"
    assert r["stdout_truncated"] is True
    assert r["log_path"] == str(log)
    assert log.exists()
    content = log.read_text()
    assert big in content  # full output preserved in log
    assert "truncated_stdout=True" in content

def test_log_path_none_by_default():
    """log_path defaults to None and is returned as None."""
    r = run_cli([sys.executable, "-c", "print('hi')"])
    assert r["log_path"] is None

def test_truncation_metadata_on_timeout():
    """Truncation metadata is recorded even on timeout."""
    big = "D" * 5000
    r = run_cli([sys.executable, "-u", "-c", f"print('{big}', flush=True); import time; time.sleep(10)"], timeout=1, max_output=100)
    assert r["status"] == "timeout"
    assert r["stdout_truncated"] is True
    assert r["truncated"] is True


def test_missing_exe_records_error_in_stderr():
    """Missing executable records the error in stderr instead of silently losing it."""
    r = run_cli(["/definitely/missing"])
    assert r["status"] == "failed"
    assert r["stderr"] != ""  # error message preserved


def test_env_overlay_preserves_unrelated_parent_variables():
    """Overlay mode (default) keeps unrelated parent variables."""
    os.environ["TANJIRO_PARENT_ONLY"] = "keep_me"
    try:
        r = run_cli(
            [
                sys.executable,
                "-c",
                "import os; print(os.environ.get('TANJIRO_PARENT_ONLY', 'MISSING')); "
                "print(os.environ.get('TANJIRO_OVERLAY_ONLY', 'MISSING'))",
            ],
            env={"TANJIRO_OVERLAY_ONLY": "val"},
        )
        assert r["status"] == "ok"
        lines = r["stdout"].splitlines()
        assert lines[0] == "keep_me"          # unrelated parent var survives
        assert lines[1] == "val"              # overlay var added
    finally:
        del os.environ["TANJIRO_PARENT_ONLY"]


def test_isolated_env_does_not_leak_parent_variables():
    """Isolated env (isolated=True) replaces os.environ: no parent leakage."""
    os.environ["TANJIRO_PARENT_ONLY"] = "secret_value"
    try:
        r = run_cli(
            [
                sys.executable,
                "-c",
                "import os; print(os.environ.get('TANJIRO_PARENT_ONLY', 'MISSING')); "
                "print(os.environ.get('OTHER_VAR', 'MISSING'))",
            ],
            env={"OTHER_VAR": "val"},
            isolated=True,
        )
        assert r["status"] == "ok"
        lines = r["stdout"].splitlines()
        assert lines[0] == "MISSING"          # parent-only var does NOT leak
        assert lines[1] == "val"              # provided var is present
    finally:
        del os.environ["TANJIRO_PARENT_ONLY"]


def test_isolated_env_has_no_parent_path():
    """Isolated env does not inherit parent PATH; provided env is exact."""
    r = run_cli(
        [sys.executable, "-c", "import os; print(os.environ.get('PATH', 'MISSING'))"],
        env={"SOME_VAR": "x"},
        isolated=True,
    )
    assert r["status"] == "ok"
    assert r["stdout"].strip() == "MISSING"
