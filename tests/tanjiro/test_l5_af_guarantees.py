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

from csfarm.resolve import FarmSession  # noqa: E402

REPO_ROOT = pathlib.Path(sys_path)


def _write(path: pathlib.Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


# --- real trivial farm app for C/F proofs -----------------------------------
_TRIVIAL_APP_META = {
    "type": "c",
    "languages": ["c"],
    "build_systems": ["custom"],
    "default_version": "1.0",
    "correctness": "smoke",
    "perf_backend": "cpu",
    "backends": ["cpu"],
    "description": "Trivial C app used to prove real farm run scoping.",
}


def _trivial_recipe(name: str, *, sleep: bool) -> dict:
    build = f'"$CC" -O2 -o hello hello.c && echo {name} > owner.txt'
    if sleep:
        build += " && sleep 1"
    return {
        "version": "1.0",
        "source": {"kind": "local", "url": "tree", "ref": ""},
        "build": {"system": "custom", "commands": [["sh", "-c", build]]},
        "test": {"command": ["./hello"], "timeout_sec": 60},
        "perf": {"csperf": {"enabled": False}},
    }


def _make_trivial_app(root: pathlib.Path, name: str, *, sleep: bool = False) -> None:
    app_dir = root / "apps" / "c" / name
    version_dir = app_dir / "versions" / "1.0"
    tree = version_dir / "tree"
    tree.mkdir(parents=True, exist_ok=True)
    (tree / "hello.c").write_text("int main(void){return 0;}\n", encoding="utf-8")
    app = {"id": f"c/{name}", "name": name, **_TRIVIAL_APP_META}
    (app_dir / "app.json").write_text(json.dumps(app, indent=2) + "\n", encoding="utf-8")
    (version_dir / "recipe.json").write_text(
        json.dumps(_trivial_recipe(name, sleep=sleep), indent=2) + "\n",
        encoding="utf-8",
    )


def _write_farm_config(root: pathlib.Path) -> pathlib.Path:
    cfg = (
        "farm:\n"
        "  apps_root: apps\n"
        "  cache_root: cache\n"
        "  work_root: work\n"
        "  results_root: results\n"
        "  sort: linguistic\n"
        "toolchains:\n"
        f"  dir: {REPO_ROOT / 'configs' / 'toolchains'}\n"
        "  default: clang\n"
        "  enabled:\n"
        "    - clang\n"
        "compiler:\n"
        "  presets:\n"
        "    default:\n"
        '      cflags: ["-O2"]\n'
        '      cxxflags: ["-O2"]\n'
        "      ldflags: []\n"
        "  all:\n"
        '    cflags: ["-O2"]\n'
        '    cxxflags: ["-O2"]\n'
        "    ldflags: []\n"
        "csperf:\n"
        "  enabled: false\n"
    )
    path = root / "farm.yaml"
    path.write_text(cfg, encoding="utf-8")
    return path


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
    """Two real runs of the same app produce distinct, non-merged reports."""
    from csfarm.reports import load_report

    root = tmp_path / "farm"
    _make_trivial_app(root, "alpha")
    cfg = _write_farm_config(root)
    session = FarmSession(root, cfg)

    job1 = session.run("c/alpha@1.0", preset_name="default", skip_perf=True)
    assert job1.ok and job1.status == "ok"
    run1_dir = pathlib.Path(job1.per_run_result_dir)
    build1 = pathlib.Path(job1.build_dir)
    (run1_dir / "run1-marker.txt").write_text("run1", encoding="utf-8")
    (build1 / "run1-marker.txt").write_text("run1", encoding="utf-8")
    rep1 = load_report(run1_dir / "run.json")
    assert rep1["run_id"] == job1.run_id
    assert rep1["ok"] is True

    job2 = session.run("c/alpha@1.0", preset_name="default", skip_perf=True)
    assert job2.ok and job2.status == "ok"
    run2_dir = pathlib.Path(job2.per_run_result_dir)
    build2 = pathlib.Path(job2.build_dir)
    rep2 = load_report(run2_dir / "run.json")
    assert rep2["run_id"] == job2.run_id
    assert rep2["ok"] is True

    # Distinct run ids and per-run/build directories; nothing is merged.
    assert job1.run_id != job2.run_id
    assert job1.per_run_result_dir != job2.per_run_result_dir
    assert job1.build_dir != job2.build_dir
    assert job2.run_id not in json.dumps(rep1)
    assert job1.run_id not in json.dumps(rep2)
    assert job1.build_dir not in json.dumps(rep2)
    assert job1.per_run_result_dir not in json.dumps(rep2)

    # The first run's marker must not leak into the second run's scope.
    assert not (run2_dir / "run1-marker.txt").exists()
    assert not (build2 / "run1-marker.txt").exists()
    assert (run1_dir / "run1-marker.txt").exists()
    assert (build1 / "run1-marker.txt").exists()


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
        # subdirectory must be skipped, not raise. Scope recovery to tmp_path so
        # it cannot touch unrelated workspaces under the system temp root.
        recover_stale_workspaces(max_age_seconds=0, root=tmp_path)
        # Recovery skipped the unreadable tree; it must still be owned.
        assert (d / OWNER_FILE).is_file()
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
def test_f_concurrent_execution_isolated_and_correct(tmp_path):
    """Two real recipe builds run concurrently and stay isolated/correct."""
    root = tmp_path / "farm"
    _make_trivial_app(root, "alpha", sleep=True)
    _make_trivial_app(root, "beta", sleep=True)
    cfg = _write_farm_config(root)
    session = FarmSession(root, cfg)

    def task(name: str):
        started = time.time()
        job = session.run(f"c/{name}@1.0", preset_name="default", skip_perf=True)
        return name, job, started, time.time()

    with ThreadPoolExecutor(max_workers=2) as ex:
        futures = [ex.submit(task, "alpha"), ex.submit(task, "beta")]
        outcomes = [future.result() for future in futures]

    by_name = {name: (job, t0, t1) for name, job, t0, t1 in outcomes}
    alpha_job, alpha0, alpha1 = by_name["alpha"]
    beta_job, beta0, beta1 = by_name["beta"]

    assert alpha_job.ok and alpha_job.status == "ok"
    assert beta_job.ok and beta_job.status == "ok"

    # Real, distinct run scopes per execution.
    assert alpha_job.run_id != beta_job.run_id
    assert alpha_job.build_dir != beta_job.build_dir
    assert alpha_job.per_run_result_dir != beta_job.per_run_result_dir

    # Each build contains its own owner marker, not the other app's.
    assert (pathlib.Path(alpha_job.build_dir) / "owner.txt").read_text().strip() == "alpha"
    assert (pathlib.Path(beta_job.build_dir) / "owner.txt").read_text().strip() == "beta"

    # Run reports are scoped and do not cross-contaminate.
    from csfarm.reports import load_report

    rep_alpha = load_report(pathlib.Path(alpha_job.per_run_result_dir) / "run.json")
    rep_beta = load_report(pathlib.Path(beta_job.per_run_result_dir) / "run.json")
    assert rep_alpha["run_id"] == alpha_job.run_id
    assert rep_beta["run_id"] == beta_job.run_id
    assert beta_job.run_id not in json.dumps(rep_alpha)
    assert alpha_job.run_id not in json.dumps(rep_beta)
    assert "c/beta" not in json.dumps(rep_alpha)
    assert "c/alpha" not in json.dumps(rep_beta)

    # The executions actually overlapped in time (concurrent, not sequential).
    assert max(alpha0, beta0) < min(alpha1, beta1)
