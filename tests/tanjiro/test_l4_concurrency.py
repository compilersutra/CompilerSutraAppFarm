import json
import pathlib
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.runner import run_cli

from csfarm.reports import load_report
from csfarm.resolve import FarmSession

REPO_ROOT = pathlib.Path(sys_path)


def test_concurrent_cli_isolated():
    def task(i):
        r = run_cli([sys.executable, "-m", "csfarm.cli", "version"])
        return r["stdout"], r["exit_code"]
    with ThreadPoolExecutor(max_workers=2) as ex:
        outs = list(ex.map(task, [1,2]))
    assert all(o[1] == 0 for o in outs)
    assert len(set(o[0] for o in outs)) == 1


def _write_trivial_app(root: pathlib.Path, name: str) -> None:
    app_dir = root / "apps" / "c" / name
    version_dir = app_dir / "versions" / "1.0"
    tree = version_dir / "tree"
    tree.mkdir(parents=True, exist_ok=True)
    (tree / "hello.c").write_text("int main(void){return 0;}\n", encoding="utf-8")
    (app_dir / "app.json").write_text(
        json.dumps(
            {
                "id": f"c/{name}",
                "type": "c",
                "name": name,
                "languages": ["c"],
                "build_systems": ["custom"],
                "default_version": "1.0",
                "correctness": "smoke",
                "perf_backend": "cpu",
                "backends": ["cpu"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (version_dir / "recipe.json").write_text(
        json.dumps(
            {
                "version": "1.0",
                "source": {"kind": "local", "url": "tree", "ref": ""},
                "build": {
                    "system": "custom",
                    "commands": [
                        [
                            "sh",
                            "-c",
                            f'"$CC" -O2 -o hello hello.c && echo {name} > owner.txt && sleep 1',
                        ]
                    ],
                },
                "test": {"command": ["./hello"], "timeout_sec": 60},
                "perf": {"csperf": {"enabled": False}},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _write_farm_config(root: pathlib.Path) -> pathlib.Path:
    cfg = root / "farm.yaml"
    cfg.write_text(
        "farm:\n"
        "  apps_root: apps\n"
        "  cache_root: cache\n"
        "  work_root: work\n"
        "  results_root: results\n"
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
        "csperf:\n"
        "  enabled: false\n",
        encoding="utf-8",
    )
    return cfg


def test_concurrent_recipe_execution_isolated(tmp_path):
    """F: two real recipe executions run concurrently and stay isolated."""
    root = tmp_path / "farm"
    _write_trivial_app(root, "alpha")
    _write_trivial_app(root, "beta")
    cfg = _write_farm_config(root)
    session = FarmSession(root, cfg)

    def task(name: str):
        started = time.time()
        job = session.run(f"c/{name}@1.0", preset_name="default", skip_perf=True)
        return name, job, started, time.time()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [
            future.result()
            for future in (pool.submit(task, "alpha"), pool.submit(task, "beta"))
        ]

    by_name = {name: (job, t0, t1) for name, job, t0, t1 in outcomes}
    alpha_job, alpha0, alpha1 = by_name["alpha"]
    beta_job, beta0, beta1 = by_name["beta"]

    assert alpha_job.ok and alpha_job.status == "ok"
    assert beta_job.ok and beta_job.status == "ok"
    assert alpha_job.run_id != beta_job.run_id
    assert alpha_job.build_dir != beta_job.build_dir
    assert alpha_job.per_run_result_dir != beta_job.per_run_result_dir
    assert (pathlib.Path(alpha_job.build_dir) / "owner.txt").read_text().strip() == "alpha"
    assert (pathlib.Path(beta_job.build_dir) / "owner.txt").read_text().strip() == "beta"

    alpha_report = load_report(pathlib.Path(alpha_job.per_run_result_dir) / "run.json")
    beta_report = load_report(pathlib.Path(beta_job.per_run_result_dir) / "run.json")
    assert alpha_report["run_id"] == alpha_job.run_id
    assert beta_report["run_id"] == beta_job.run_id
    assert "c/beta" not in json.dumps(alpha_report)
    assert "c/alpha" not in json.dumps(beta_report)
    assert max(alpha0, beta0) < min(alpha1, beta1)

