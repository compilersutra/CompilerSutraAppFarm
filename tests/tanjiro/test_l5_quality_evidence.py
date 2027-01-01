import json
import pathlib
import subprocess
import sys

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)

import pytest  # noqa: E402
from tanjiro.evidence import (  # noqa: E402
    EvidenceItem,
    EvidenceStatus,
    QualityEvidence,
    run_quality_evidence,
)
from tanjiro.runner import emit_quality_evidence  # noqa: E402


def _write_module(path: pathlib.Path, tests: dict[str, str]) -> pathlib.Path:
    """Write a real pytest module with the given test bodies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n\n\n".join(f"def {name}():\n    {stmt}" for name, stmt in tests.items())
    path.write_text(body + "\n", encoding="utf-8")
    return path


def _wire(ev: QualityEvidence, module: pathlib.Path, mapping: dict[str, str]) -> None:
    for item_id, node in mapping.items():
        ev.configure(item_id, test_module=str(module), test_node=node)


def _six_passing_module(tmp_path: pathlib.Path) -> pathlib.Path:
    return _write_module(
        tmp_path / "test_six.py",
        {
            "test_a": "assert True",
            "test_b": "assert True",
            "test_c": "assert True",
            "test_d": "assert True",
            "test_e": "assert True",
            "test_f": "assert True",
        },
    )


def test_each_item_reports_independently(tmp_path):
    module = _write_module(
        tmp_path / "test_indep.py",
        {
            "test_a": "assert True",
            "test_b": "assert False",
            "test_c": "assert True",
            "test_d": "assert True",
            "test_e": "assert True",
            "test_f": "assert True",
        },
    )
    ev = QualityEvidence()
    _wire(ev, module, {item: f"test_{item.lower()}" for item in "ABCDEF"})

    ev.execute("A")
    assert ev.item("A").status == EvidenceStatus.PASS
    ev.execute("B")
    assert ev.item("B").status == EvidenceStatus.FAIL
    # Executing B did not affect A.
    assert ev.item("A").status == EvidenceStatus.PASS
    ev.execute("C")
    assert ev.item("C").status == EvidenceStatus.PASS
    assert ev.item("B").status == EvidenceStatus.FAIL
    # Unexecuted items stay NOT_RUN and were never executed.
    assert ev.item("D").status == EvidenceStatus.NOT_RUN
    assert ev.item("D").executed is False

    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "PASS"
    assert agg["items"]["A"]["detail"] == "passed"
    assert agg["items"]["B"]["status"] == "FAIL"
    assert agg["items"]["C"]["status"] == "PASS"
    assert agg["items"]["D"]["status"] == "NOT_RUN"
    assert agg["green"] == 2  # A, C
    assert agg["red"] == 4  # B + D, E, F
    assert agg["green"] + agg["red"] == agg["total"] == 6


def test_supported_statuses(tmp_path):
    module = _write_module(
        tmp_path / "test_status.py",
        {"test_ok": "assert True", "test_bad": "assert False"},
    )
    ev = QualityEvidence()
    ev.configure("A", test_module=str(module), test_node="test_ok")
    ev.configure("B", test_module=str(module), test_node="test_bad")
    ev.configure("C", test_module="tests/tanjiro/does_not_exist.py")

    ev.execute("A")
    ev.execute("B")
    ev.execute("C")

    assert ev.item("A").status == EvidenceStatus.PASS
    assert ev.item("B").status == EvidenceStatus.FAIL
    assert ev.item("C").status == EvidenceStatus.MISSING

    agg = ev.aggregate()
    assert agg["summary"]["pass"] == 1
    assert agg["summary"]["fail"] == 1
    assert agg["summary"]["missing"] == 1
    assert agg["summary"]["not_run"] == 3  # D, E, F never executed
    assert agg["summary"]["total"] == 6
    assert agg["overall"] == "FAIL"


def test_record_rejects_pass_and_fail():
    """record() must not allow PASS/FAIL; only execute() can set those."""
    ev = QualityEvidence()
    for status in (EvidenceStatus.PASS, EvidenceStatus.FAIL):
        with pytest.raises(ValueError):
            ev.record("A", status, "should not be allowed")
    # record(NOT_RUN) is fine.
    ev.record("A", EvidenceStatus.NOT_RUN)
    assert ev.item("A").status == EvidenceStatus.NOT_RUN
    assert ev.item("A").executed is False
    # record(MISSING) is a claim only: for an existing module it must not
    # fabricate MISSING (honest resolution is NOT_RUN, never executed).
    ev.configure("B", test_module="tests/tanjiro/test_l5_quality_evidence.py")
    ev.record("B", EvidenceStatus.MISSING)
    assert ev.item("B").status == EvidenceStatus.NOT_RUN
    assert ev.item("B").executed is False
    # On a genuinely missing module, MISSING is resolved from the filesystem.
    ev.configure("C", test_module="tests/does_not_exist.py")
    ev.record("C", EvidenceStatus.MISSING)
    assert ev.item("C").status == EvidenceStatus.MISSING
    assert ev.item("C").executed is False


def test_missing_test_never_passes(tmp_path):
    ev = QualityEvidence()
    missing = tmp_path / "does_not_exist.py"
    ev.configure("A", test_module=str(missing))
    ev.record("A", EvidenceStatus.NOT_RUN, "claimed")
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert agg["summary"]["missing"] >= 1
    assert agg["overall"] == "FAIL"


def test_directory_test_module_never_passes(tmp_path):
    """A directory test_module must be MISSING, never collected as PASS."""
    d = tmp_path / "testdir"
    d.mkdir()
    (d / "test_real.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    ev = QualityEvidence()
    ev.configure("A", test_module=str(d))
    ev.execute("A")
    assert ev.item("A").status == EvidenceStatus.MISSING
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert agg["green"] == 0
    assert agg["overall"] == "FAIL"


def test_bare_record_all_pass_is_not_overall_pass():
    """The false-PASS guard: record() rejects PASS/FAIL, so nothing can be
    marked PASS without execute() running the mapped test. All items stay
    NOT_RUN, so overall is FAIL."""
    ev = QualityEvidence()
    for item_id in ev.items:
        ev.record(item_id, EvidenceStatus.NOT_RUN, "claimed without running")
    agg = ev.aggregate()
    assert agg["overall"] == "FAIL"
    assert agg["green"] == 0
    assert agg["red"] == 6
    assert all(not ev.items[i].executed for i in ev.items)


def test_aggregate_backward_compatible(tmp_path):
    module = _write_module(
        tmp_path / "test_bc.py",
        {"test_a": "assert True", "test_b": "assert False", "test_c": "assert True"},
    )
    ev = QualityEvidence()
    _wire(ev, module, {"A": "test_a", "B": "test_b", "C": "test_c"})
    ev.execute("A")
    ev.execute("B")
    ev.execute("C")
    # D, E, F remain NOT_RUN (unexecuted) and count as red so green + red == total.
    agg = ev.aggregate()
    assert "green" in agg and "red" in agg and "total" in agg
    assert agg["green"] == 2
    assert agg["red"] == 4  # B (fail) + D, E, F (not run)
    assert agg["total"] == 6
    assert agg["green"] + agg["red"] == agg["total"]
    assert agg["overall"] == "FAIL"


def test_all_not_run_yields_fail_overall():
    """Never-run checks must never surface as an overall PASS."""
    ev = QualityEvidence()
    agg = ev.aggregate()
    assert agg["summary"]["not_run"] == 6
    assert agg["green"] == 0
    assert agg["red"] == 6
    assert agg["green"] + agg["red"] == agg["total"]
    assert agg["overall"] == "FAIL"


def test_all_pass_yields_pass_overall(tmp_path):
    """When every item is executed and passes, overall PASS."""
    module = _six_passing_module(tmp_path)
    ev = QualityEvidence()
    _wire(ev, module, {item: f"test_{item.lower()}" for item in "ABCDEF"})
    ev.execute_all()
    agg = ev.aggregate()
    assert agg["overall"] == "PASS"
    assert agg["green"] == 6
    assert agg["red"] == 0
    for item_id in "ABCDEF":
        execution = ev.execution(item_id)
        assert execution["executed"] is True
        assert execution["returncode"] == 0
        assert execution["nonce"]


def test_only_a_pass_rest_unrun_is_fail_overall(tmp_path):
    """Marking a single item PASS while the rest are unrun must not pass overall."""
    module = _write_module(tmp_path / "test_one.py", {"test_a": "assert True"})
    ev = QualityEvidence()
    ev.configure("A", test_module=str(module), test_node="test_a")
    ev.execute("A")
    agg = ev.aggregate()
    assert agg["summary"]["pass"] == 1
    assert agg["summary"]["not_run"] == 5
    assert agg["green"] == 1
    assert agg["red"] == 5
    assert agg["green"] + agg["red"] == agg["total"]
    assert agg["overall"] == "FAIL"


def test_item_reports_missing_when_test_module_missing(tmp_path):
    """Each item reports on its own: a missing test module forces item-level MISSING."""
    module = _six_passing_module(tmp_path)
    ev = QualityEvidence()
    _wire(ev, module, {item: f"test_{item.lower()}" for item in "ABCDEF"})
    ev.execute_all()
    assert all(ev.item(i).status == EvidenceStatus.PASS for i in "ABCDEF")

    # Reconfigure A away from a real module; configure() invalidates its receipt.
    ev.configure("A", test_module=str(tmp_path / "gone.py"))
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert agg["summary"]["missing"] == 1
    assert agg["red"] == 1
    assert agg["green"] == 5
    assert agg["overall"] == "FAIL"
    # item() and aggregate() must agree exactly.
    assert ev.item("A").to_dict() == agg["items"]["A"]


def test_aggregate_summary_counts(tmp_path):
    module = _write_module(
        tmp_path / "test_counts.py",
        {"test_a": "assert True", "test_b": "assert False", "test_e": "assert True", "test_f": "assert True"},
    )
    ev = QualityEvidence()
    ev.configure("A", test_module=str(module), test_node="test_a")
    ev.configure("B", test_module=str(module), test_node="test_b")
    ev.configure("C", test_module=str(tmp_path / "missing.py"))
    ev.configure("E", test_module=str(module), test_node="test_e")
    ev.configure("F", test_module=str(module), test_node="test_f")
    for item_id in ("A", "B", "E", "F"):
        ev.execute(item_id)
    # D is never executed.
    agg = ev.aggregate()
    s = agg["summary"]
    assert s["pass"] == 3  # A, E, F
    assert s["fail"] == 1  # B
    assert s["missing"] == 1  # C
    assert s["not_run"] == 1  # D
    assert s["total"] == 6
    assert agg["green"] == 3 and agg["red"] == 3
    assert agg["green"] + agg["red"] == agg["total"]
    assert agg["overall"] == "FAIL"


def test_all_missing_yields_fail_overall(tmp_path):
    ev = QualityEvidence()
    missing = str(tmp_path / "nonexistent.py")
    for item_id in ev.items:
        ev.configure(item_id, test_module=missing)
    for item_id in ev.items:
        ev.execute(item_id)
    agg = ev.aggregate()
    assert agg["overall"] == "FAIL"
    assert agg["summary"]["missing"] == 6
    assert agg["green"] == 0


def test_stale_receipt_becomes_not_run(tmp_path):
    """A PASS receipt must not survive a change to the mapped test module."""
    module = _write_module(tmp_path / "test_stale.py", {"test_a": "assert True"})
    ev = QualityEvidence()
    ev.configure("A", test_module=str(module), test_node="test_a")
    ev.execute("A")
    assert ev.item("A").status == EvidenceStatus.PASS
    # Change the module after the run; the old PASS is stale.
    module.write_text(module.read_text(encoding="utf-8") + "\n# changed after run\n", encoding="utf-8")
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "NOT_RUN"
    assert agg["green"] == 0
    assert agg["overall"] == "FAIL"


def test_public_items_are_read_only_copies():
    """Mutating the public view must not forge a PASS or change the definition."""
    ev = QualityEvidence()
    view = ev.items
    view["A"].mark(EvidenceStatus.PASS, "forged")
    view["A"].test_module = "does/not/exist.py"
    # A fresh view still reflects the honest internal state.
    assert ev.item("A").status == EvidenceStatus.NOT_RUN
    assert ev.item("A").executed is False
    assert ev.items["A"].status == EvidenceStatus.NOT_RUN
    assert ev.aggregate()["items"]["A"]["status"] == "NOT_RUN"


def test_to_dict_agrees_with_item(tmp_path):
    module = _write_module(
        tmp_path / "test_agree.py",
        {"test_a": "assert True", "test_b": "assert False"},
    )
    ev = QualityEvidence()
    ev.configure("A", test_module=str(module), test_node="test_a")
    ev.configure("B", test_module=str(module), test_node="test_b")
    ev.configure("C", test_module=str(tmp_path / "missing.py"))
    ev.execute("A")
    ev.execute("B")
    ev.execute("C")
    agg = ev.aggregate()
    for item_id in "ABCDEF":
        assert ev.item(item_id).to_dict() == agg["items"][item_id]


def test_constructed_pass_items_are_not_executed(tmp_path):
    """Pre-marked PASS items in the constructor cannot yield overall PASS.

    The constructor keeps definitions only; receipts come exclusively from
    execute() running the mapped tests.
    """
    proof = "tests/tanjiro/test_l5_af_guarantees.py"
    nodes = {
        "A": ["test_a_workspace_isolation_no_leak"],
        "B": [
            "test_b_cache_concurrent_one_winner_and_no_partial",
            "test_b_cache_interrupted_staging_recovered",
        ],
        "C": ["test_c_reports_are_run_scoped_no_merge"],
        "D": [
            "test_d_cleanup_preserves_protected_and_refuses_unowned",
            "test_d_recover_skips_unreadable_workspace",
        ],
        "E": ["test_e_env_isolation_no_leak_and_overlay"],
        "F": ["test_f_concurrent_execution_isolated_and_correct"],
    }
    items = {
        item_id: EvidenceItem(
            item_id,
            f"{item_id} proof",
            status=EvidenceStatus.PASS,
            executed=True,
            test_module=proof,
            test_nodes=nodes[item_id],
        )
        for item_id in "ABCDEF"
    }
    ev = QualityEvidence(items)
    agg = ev.aggregate()
    assert agg["overall"] == "FAIL"
    assert agg["green"] == 0
    assert all(agg["items"][i]["status"] == "NOT_RUN" for i in "ABCDEF")


def test_item_to_dict_shape():
    item = EvidenceItem(
        "A",
        "Run-scoped workspace isolation",
        test_module="tests/tanjiro/test_l5_af_guarantees.py",
        test_nodes=["test_a_workspace_isolation_no_leak"],
    )
    item.mark(EvidenceStatus.PASS, "ok")
    d = item.to_dict()
    assert set(d) == {
        "id",
        "name",
        "status",
        "detail",
        "test_module",
        "test_node",
        "test_nodes",
        "evidence_path",
        "executed",
    }
    assert d["id"] == "A"
    assert d["status"] == "PASS"
    assert d["test_node"] == "test_a_workspace_isolation_no_leak"
    assert d["test_nodes"] == ["test_a_workspace_isolation_no_leak"]
    assert d["executed"] is False


def test_real_run_emits_af_evidence(tmp_path):
    """A real run of the A-F suite emits per-item PASS receipts and JSON.

    This exercises execute() end-to-end (no injected runner) for all six items,
    including the real farm runs for C and F.
    """
    out = tmp_path / "af-evidence.json"
    payload = run_quality_evidence(out)

    agg = payload["aggregate"]
    assert agg["overall"] == "PASS"
    assert agg["green"] == 6
    assert agg["red"] == 0
    assert set(agg["items"]) == set("ABCDEF")
    for item in agg["items"].values():
        assert item["status"] == "PASS"
        assert item["executed"] is True

    assert out.is_file()
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["aggregate"]["overall"] == "PASS"
    assert set(written["execution"]) == set("ABCDEF")
    for item_id in "ABCDEF":
        execution = written["execution"][item_id]
        assert execution["executed"] is True
        assert execution["returncode"] == 0
        assert any("pytest" in part for part in execution["command"])
        assert execution["nonce"]
        assert execution["module_sha256"] and execution["node_sha256"]


def test_cli_writes_executed_af_evidence(tmp_path):
    """python -m tanjiro.evidence --out PATH must write executed A-F evidence."""
    out = tmp_path / "cli-af-evidence.json"
    proc = subprocess.run(
        [sys.executable, "-m", "tanjiro.evidence", "--out", str(out)],
        cwd=sys_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.is_file(), proc.stdout + proc.stderr
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["aggregate"]["overall"] == "PASS"
    assert written["aggregate"]["green"] == 6
    assert set(written["execution"]) == set("ABCDEF")
    for item_id in "ABCDEF":
        execution = written["execution"][item_id]
        assert written["items"][item_id]["status"] == "PASS"
        assert written["items"][item_id]["executed"] is True
        assert execution["executed"] is True
        assert execution["returncode"] == 0
        assert any("pytest" in part for part in execution["command"])
        assert execution["nonce"]
    assert proc.returncode == 0


def test_cli_requires_out_and_writes_nothing_without_it(tmp_path):
    """A CLI invocation without --out must not pretend to emit a report."""
    proc = subprocess.run(
        [sys.executable, "-m", "tanjiro.evidence"],
        cwd=sys_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert list(tmp_path.iterdir()) == []


def test_runner_emits_executed_af_evidence(tmp_path):
    """The Tanjiro runner emit path writes executed A-F evidence."""
    out = tmp_path / "runner-af-evidence.json"
    payload = emit_quality_evidence(out)
    assert out.is_file()
    assert payload["aggregate"]["overall"] == "PASS"
    assert payload["aggregate"]["green"] == 6
    written = json.loads(out.read_text(encoding="utf-8"))
    for item_id in "ABCDEF":
        assert written["items"][item_id]["status"] == "PASS"
        assert written["execution"][item_id]["executed"] is True
        assert written["execution"][item_id]["returncode"] == 0