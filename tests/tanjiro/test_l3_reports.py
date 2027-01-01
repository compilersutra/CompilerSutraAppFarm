import json
import pathlib

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
import sys

sys.path.insert(0, sys_path)
from csfarm.reports import junit_xml, load_report
from csfarm.resolve import FarmSession

REPO_ROOT = pathlib.Path(sys_path)


def test_load_report(tmp_path):
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"results":{"a":{"ok":True}},"green":1,"red":0,"total":1}))
    d = load_report(p)
    assert d["green"] == 1

def test_junit_xml():
    r = {"results":{"a":{"ok":True,"seconds":1},"b":{"ok":False,"seconds":2,"error":"x"}}}
    xml = junit_xml(r)
    assert "<testsuite" in xml
    assert 'name="a"' in xml
    assert "<failure" in xml


def _write_trivial_farm(root: pathlib.Path, name: str = "alpha") -> pathlib.Path:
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
                    "commands": [["sh", "-c", '"$CC" -O2 -o hello hello.c']],
                },
                "test": {"command": ["./hello"], "timeout_sec": 60},
                "perf": {"csperf": {"enabled": False}},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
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


def test_reports_are_run_scoped_farm_artifacts(tmp_path):
    """C: reports come from real farm runs and stay scoped to that run."""
    root = tmp_path / "farm"
    cfg = _write_trivial_farm(root)
    session = FarmSession(root, cfg)

    job1 = session.run("c/alpha@1.0", preset_name="default", skip_perf=True)
    assert job1.ok and job1.status == "ok"
    run1_dir = pathlib.Path(job1.per_run_result_dir)
    latest1 = pathlib.Path(job1.result_dir) / "run.json"
    scoped1 = run1_dir / "run.json"
    assert scoped1.is_file()
    assert latest1.is_file()
    assert "results/run/" in str(scoped1).replace("\\", "/")
    report1 = load_report(scoped1)
    assert report1["run_id"] == job1.run_id
    assert report1["ok"] is True
    (run1_dir / "run1-marker.txt").write_text("run1", encoding="utf-8")

    job2 = session.run("c/alpha@1.0", preset_name="default", skip_perf=True)
    assert job2.ok and job2.status == "ok"
    run2_dir = pathlib.Path(job2.per_run_result_dir)
    scoped2 = run2_dir / "run.json"
    latest2 = pathlib.Path(job2.result_dir) / "run.json"
    assert scoped2.is_file()
    assert latest2.is_file()
    report2 = load_report(scoped2)
    latest_report = load_report(latest2)

    assert job1.run_id != job2.run_id
    assert job1.per_run_result_dir != job2.per_run_result_dir
    assert report2["run_id"] == job2.run_id
    assert latest_report["run_id"] == job2.run_id
    assert job1.run_id not in json.dumps(report2)
    assert job2.run_id not in json.dumps(report1)
    assert load_report(scoped1)["run_id"] == job1.run_id
    assert not (run2_dir / "run1-marker.txt").exists()
    assert (run1_dir / "run1-marker.txt").exists()

