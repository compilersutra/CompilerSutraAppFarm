import pathlib
import sys

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.evidence import EvidenceItem, EvidenceStatus, QualityEvidence


def _passing_module(tmp_path, name="pass_module.py"):
    p = tmp_path / name
    p.write_text("def test_always_pass():\n    assert True\n")
    return str(p.relative_to(pathlib.Path.cwd())) if False else str(p)


def _make_evidence(tmp_path, modules):
    """Build a QualityEvidence whose items point at lightweight real test modules."""
    ev = QualityEvidence()
    for item_id, module in modules.items():
        ev.items[item_id].test_module = module
    return ev


def test_each_item_reports_independently():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS, "two runs isolated")
    ev.record("B", EvidenceStatus.FAIL, "lock timed out")
    ev.record("C", EvidenceStatus.NOT_RUN)
    assert ev.item("A").status == EvidenceStatus.NOT_RUN  # claimed but not executed
    assert ev.item("B").status == EvidenceStatus.FAIL
    assert ev.item("C").status == EvidenceStatus.NOT_RUN


def test_supported_statuses(tmp_path):
    ev = QualityEvidence()
    ev.items["A"].test_module = _passing_module(tmp_path)
    ev.mark_executed("A", EvidenceStatus.PASS, "ran")
    assert ev.item("A").status == EvidenceStatus.PASS
    ev.record("A", EvidenceStatus.FAIL)
    assert ev.item("A").status == EvidenceStatus.FAIL
    ev.record("A", EvidenceStatus.MISSING)
    assert ev.item("A").status == EvidenceStatus.MISSING
    ev.record("A", EvidenceStatus.NOT_RUN)
    assert ev.item("A").status == EvidenceStatus.NOT_RUN


def test_missing_test_never_passes():
    ev = QualityEvidence()
    ev.items["A"].test_module = "tests/tanjiro/does_not_exist.py"
    ev.record("A", EvidenceStatus.PASS, "claimed")
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert agg["summary"]["missing"] >= 1
    assert agg["overall"] == "FAIL"


def test_directory_test_module_is_missing_not_pass():
    """A directory test_module must not PASS (is_file() rejects directories)."""
    ev = QualityEvidence()
    ev.items["A"].test_module = "tests/tanjiro"  # a directory
    ev.record("A", EvidenceStatus.PASS, "claimed")
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert agg["overall"] == "FAIL"


def test_to_dict_agrees_with_item_after_injected_pass():
    """After an injected (unexecuted) PASS, to_dict() must show MISSING, not PASS."""
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS, "claimed without running")
    ev.items["A"].test_module = "tests/tanjiro/does_not_exist.py"
    reported = ev.item("A")
    assert reported.status == EvidenceStatus.MISSING
    assert reported.to_dict()["status"] == "MISSING"
    assert ev.items["A"].status == EvidenceStatus.PASS  # stored claim preserved
    assert ev.aggregate()["overall"] == "FAIL"


def test_aggregate_backward_compatible():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS)
    ev.record("B", EvidenceStatus.FAIL)
    ev.record("C", EvidenceStatus.PASS)
    # D, E, F remain NOT_RUN and count as red so green + red == total.
    agg = ev.aggregate()
    assert "green" in agg and "red" in agg and "total" in agg
    # record(PASS) is a claim, not a verified PASS: it does not count green.
    assert agg["green"] == 0
    assert agg["red"] == 6
    assert agg["total"] == 6
    assert agg["green"] + agg["red"] == agg["total"]


def test_all_not_run_yields_fail_overall():
    ev = QualityEvidence()
    agg = ev.aggregate()
    assert agg["summary"]["not_run"] == 6
    assert agg["green"] == 0
    assert agg["red"] == 6
    assert agg["green"] + agg["red"] == agg["total"]
    assert agg["overall"] == "FAIL"


def test_all_pass_requires_execution(tmp_path):
    """overall PASS requires the mapped tests to genuinely run and pass."""
    # record(PASS) alone must NOT yield overall PASS
    ev = QualityEvidence()
    for item_id in ev.items:
        ev.record(item_id, EvidenceStatus.PASS, "claimed")
    assert ev.aggregate()["overall"] == "FAIL"

    # Now actually execute lightweight passing modules
    modules = {item_id: _passing_module(tmp_path, f"p_{item_id}.py") for item_id in ev.items}
    ev = _make_evidence(tmp_path, modules)
    ev.execute_all()
    agg = ev.aggregate()
    assert agg["overall"] == "PASS"
    assert agg["green"] == 6
    assert agg["red"] == 0


def test_only_a_pass_rest_unrun_is_fail_overall(tmp_path):
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS, "claimed")
    agg = ev.aggregate()
    assert agg["summary"]["pass"] == 0  # claim is not executed
    assert agg["red"] == 6
    assert agg["overall"] == "FAIL"


def test_item_reports_missing_when_test_module_missing():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS, "claimed without running")
    ev.items["A"].test_module = "tests/tanjiro/does_not_exist.py"
    reported = ev.item("A")
    assert reported is not None
    assert reported.status == EvidenceStatus.MISSING
    assert ev.items["A"].status == EvidenceStatus.PASS
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert agg["summary"]["missing"] == 1
    assert agg["red"] == 6
    assert agg["green"] == 0
    assert agg["overall"] == "FAIL"


def test_aggregate_summary_counts():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS)
    ev.record("B", EvidenceStatus.FAIL)
    ev.record("C", EvidenceStatus.MISSING)
    ev.record("D", EvidenceStatus.NOT_RUN)
    agg = ev.aggregate()
    s = agg["summary"]
    # unverified PASS is NOT_RUN, FAIL/MISSING count, NOT_RUN counts
    assert s["total"] == 6
    assert s["pass"] == 0
    assert s["fail"] == 1
    assert s["missing"] == 1
    assert s["not_run"] == 4


def test_all_missing_yields_fail_overall(tmp_path):
    ev = QualityEvidence()
    for item in ev.items.values():
        item.test_module = "tests/tanjiro/nonexistent.py"
        item.status = EvidenceStatus.NOT_RUN
    agg = ev.aggregate()
    assert agg["overall"] == "FAIL"
    assert agg["summary"]["missing"] == 6
    assert agg["green"] == 0


def test_item_to_dict_shape(tmp_path):
    item = EvidenceItem("A", "Run-scoped workspace isolation")
    item.test_module = _passing_module(tmp_path)
    item.mark_executed(EvidenceStatus.PASS, "ok")
    d = item.to_dict()
    assert set(d) == {"id", "name", "status", "detail", "test_module", "evidence_path", "executed"}
    assert d["id"] == "A"
    assert d["status"] == "PASS"
    assert d["executed"] is True


def test_execute_sets_executed_and_reports_pass(tmp_path):
    ev = QualityEvidence()
    ev.items["A"].test_module = _passing_module(tmp_path)
    ev.execute("A")
    item = ev.item("A")
    assert item is not None
    assert item.status == EvidenceStatus.PASS
    assert item.executed is True
    assert ev.aggregate()["items"]["A"]["status"] == "PASS"


def test_execute_missing_module_is_missing(tmp_path):
    ev = QualityEvidence()
    ev.items["A"].test_module = str(tmp_path / "nope.py")
    ev.execute("A")
    assert ev.item("A").status == EvidenceStatus.MISSING
    assert ev.aggregate()["overall"] == "FAIL"
