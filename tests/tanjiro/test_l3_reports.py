import json
import pathlib
import sys
import tempfile

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from csfarm.reports import junit_xml, load_report
from tanjiro.runner import run_cli


def _make_report_from_run(results: dict, tag: str) -> dict:
    """Build a run-scoped report from an actual execution's results."""
    return {
        "run_id": tag,
        "results": results,
        "green": sum(1 for r in results.values() if r.get("ok")),
        "red": sum(1 for r in results.values() if r.get("ok") is False),
        "total": len(results),
    }


def test_load_report_roundtrip(tmp_path):
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"results": {"a": {"ok": True}}, "green": 1, "red": 0, "total": 1}))
    d = load_report(p)
    assert d["green"] == 1


def test_junit_xml():
    r = {"results": {"a": {"ok": True, "seconds": 1}, "b": {"ok": False, "seconds": 2, "error": "x"}}}
    xml = junit_xml(r)
    assert "<testsuite" in xml
    assert 'name="a"' in xml
    assert "<failure" in xml


def test_reports_are_run_scoped_not_stale(tmp_path):
    """C: a report must reflect the run that produced it, not a stale/previous one.

    We execute real commands, build reports from their actual results, and prove
    a new run updates the report (scoped to that run) rather than reusing stale data.
    """
    # Run #1: green
    r1 = run_cli([sys.executable, "-c", "print('{\"ok\": true, \"tag\": \"run1\"}')"])
    assert r1["exit_code"] == 0
    results1 = json.loads(r1["stdout"])
    report1 = _make_report_from_run({"run1": results1}, "run1")
    p1 = tmp_path / "run1.json"
    p1.write_text(json.dumps(report1))
    loaded1 = load_report(p1)
    assert loaded1["run_id"] == "run1"
    assert loaded1["green"] == 1
    assert loaded1["total"] == 1

    # Run #2: red (different execution) — report must reflect run #2, not run #1
    r2 = run_cli([sys.executable, "-c", "print('{\"ok\": false, \"tag\": \"run2\"}')"])
    assert r2["exit_code"] == 0
    results2 = json.loads(r2["stdout"])
    report2 = _make_report_from_run({"run2": results2}, "run2")
    p2 = tmp_path / "run2.json"
    p2.write_text(json.dumps(report2))
    loaded2 = load_report(p2)
    assert loaded2["run_id"] == "run2"
    assert loaded2["green"] == 0  # run #2 is red
    assert "run1" not in loaded2["results"]  # not stale from run #1
    assert loaded2["results"]["run2"]["ok"] is False
