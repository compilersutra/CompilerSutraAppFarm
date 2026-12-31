"""Prove each A-F remediation guarantee with real behavior (issue #91).

Each test exercises the actual Tanjiro/csfarm primitive that backs the guarantee
rather than a proxy, so the evidence mapping points at tests that prove it.
"""

import json
import os
import pathlib
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)

from tanjiro.cache import FetchCache  # noqa: E402
from tanjiro.runner import run_cli  # noqa: E402
from tanjiro.workspaces import (  # noqa: E402
    OWNER_FILE,
    PROTECTED_NAMES,
    cleanup_workspace,
    recover_stale_workspaces,
    workspace,
)


def _write(path: pathlib.Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _make_owned(
    root: pathlib.Path, name: str, created_at: float | None = None
) -> pathlib.Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": "proof",
        "prefix": name + "-",
        "pid": os.getpid(),
        "created_at": created_at if created_at is not None else time.time(),
        "path": str(d.resolve()),
    }
    (d / OWNER_FILE).write_text(json.dumps(meta), encoding="utf-8")
    return d


def _make_unowned(root: pathlib.Path, name: str) -> pathlib.Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "x.txt").write_text("x")
    return d


# --- A: run-scoped workspace isolation -------------------------------------
def test_a_workspace_isolation_no_leak():
    """Two concurrent remediations get isolated workspaces; nothing leaks."""
    with workspace() as a, workspace() as b:
        assert a != b
        (a / "owned.txt").write_text("from-a")
        (b / "owned.txt").write_text("from-b")
        assert (a / "owned.txt").read_text() == "from-a"
        assert (b / "owned.txt").read_text() == "from-b"
        assert "from-b" not in (a / "owned.txt").read_text()


# --- B: fetch-cache locking and recovery -----------------------------------
def test_b_cache_concurrent_one_winner_and_no_partial(tmp_path):
    """N parallel fetches of one artifact yield exactly one published copy."""
    cache = FetchCache(tmp_path / "cache")
    src = tmp_path / "source.txt"
    _write(src, b"concurrent data")
    url = src.as_uri()

    results = []

    def task(_):
        results.append(cache.fetch(url).read_bytes())

    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(task, range(8)))

    assert len(results) == 8
    assert all(r == b"concurrent data" for r in results)
    assert cache._published_path(url).read_bytes() == b"concurrent data"


def test_b_cache_interrupted_staging_recovered(tmp_path):
    """An interrupted download is cleaned before the next fetch (no partial)."""
    cache = FetchCache(tmp_path / "cache")
    src = tmp_path / "source.txt"
    _write(src, b"recovery data")
    url = src.as_uri()

    staging = cache._staging_path(url)
    staging.parent.mkdir(parents=True, exist_ok=True)
    staging.write_bytes(b"partial-garbage")

    published = cache.fetch(url)
    assert published.read_bytes() == b"recovery data"


# --- C: run-scoped reports -------------------------------------------------
def test_c_reports_are_run_scoped_no_merge(tmp_path):
    """Reports from separate runs are loaded per-run and never merged."""
    from csfarm.reports import load_report

    run1 = {"run": "run-1", "results": {"a": {"ok": True}}}
    run2 = {"run": "run-2", "results": {"b": {"ok": False}}}
    p1 = tmp_path / "run-1.json"
    p2 = tmp_path / "run-2.json"
    p1.write_text(json.dumps(run1), encoding="utf-8")
    p2.write_text(json.dumps(run2), encoding="utf-8")

    loaded1 = load_report(p1)
    loaded2 = load_report(p2)
    assert loaded1["run"] == "run-1"
    assert loaded2["run"] == "run-2"
    assert "run-2" not in json.dumps(loaded1)
    assert "run-1" not in json.dumps(loaded2)


# --- D: cleanup and retention with ownership boundaries ---------------------
def test_d_cleanup_preserves_protected_and_refuses_unowned(tmp_path):
    """Cleanup keeps cache/evidence/shared, never deletes an unowned dir."""
    d = _make_owned(tmp_path, "owned")
    for name in PROTECTED_NAMES:
        (d / name).mkdir()
        (d / name / "keep.txt").write_text("keep")
    (d / "owned.txt").write_text("owned")

    cleanup_workspace(d)
    # protected content survives (retention), owned content is gone
    for name in PROTECTED_NAMES:
        assert (d / name / "keep.txt").exists()
    assert not (d / "owned.txt").exists()

    unowned = _make_unowned(tmp_path, "not-owned")
    try:
        cleanup_workspace(unowned)
        raised = False
    except ValueError:
        raised = True
    assert raised, "cleanup must refuse an unowned directory"
    assert unowned.exists()


def test_d_recover_skips_unreadable_workspace(tmp_path):
    """Recovery must not raise PermissionError on an unreadable workspace."""
    d = _make_owned(tmp_path, "stale-unreadable", created_at=0)
    locked = d / "locked"
    locked.mkdir()
    (locked / "f").write_text("x")
    locked.chmod(0o000)
    try:
        # max_age_seconds=0 makes every owned dir "stale"; the unreadable
        # subdirectory must be skipped, not raise.
        recover_stale_workspaces(max_age_seconds=0)
    finally:
        locked.chmod(0o700)
        cleanup_workspace(d)


# --- E: environment isolation ----------------------------------------------
def test_e_env_isolation_no_leak_and_overlay():
    """isolated=True hides parent vars; overlay keeps unrelated parent vars."""
    os.environ["TANJIRO_PROBE"] = "parent"
    try:
        iso = run_cli(
            [
                sys.executable,
                "-c",
                "import os; print(os.environ.get('TANJIRO_PROBE','MISSING'))",
            ],
            env={"TANJIRO_ONLY": "x"},
            isolated=True,
        )
        assert iso["stdout"].strip() == "MISSING", (
            "isolated env leaked a parent variable"
        )

        over = run_cli(
            [
                sys.executable,
                "-c",
                "import os; print(os.environ.get('TANJIRO_ONLY','MISSING'),"
                " os.environ.get('TANJIRO_PROBE','MISSING'))",
            ],
            env={"TANJIRO_ONLY": "y"},
        )
        first, second = over["stdout"].split()
        assert first == "y" and second == "parent", (
            "overlay dropped an unrelated parent variable"
        )
    finally:
        del os.environ["TANJIRO_PROBE"]


# --- F: concurrent recipe execution ----------------------------------------
def test_f_concurrent_execution_isolated_and_correct():
    """Concurrent runs all succeed and produce consistent, isolated results."""

    def task(_):
        r = run_cli([sys.executable, "-m", "csfarm.cli", "version"])
        return r["exit_code"], r["stdout"]

    with ThreadPoolExecutor(max_workers=4) as ex:
        outs = list(ex.map(task, range(4)))

    assert all(code == 0 for code, _ in outs)
    assert len({out for _, out in outs}) == 1
