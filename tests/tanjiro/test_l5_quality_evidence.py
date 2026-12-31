import pathlib
import sys

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.evidence import EvidenceItem, EvidenceStatus, QualityEvidence


def _execute(
    ev: QualityEvidence, results: dict[str, EvidenceStatus]
) -> QualityEvidence:
    """Record items as executed with the given results (the gate's runner)."""
    ev._default_runner = lambda iid: results.get(iid, EvidenceStatus.NOT_RUN)
    for item_id in results:
        ev.execute(item_id)
    return ev


def test_each_item_reports_independently():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.NOT_RUN, "two runs isolated")
    ev.record("B", EvidenceStatus.NOT_RUN, "lock timed out")
    ev.record("C", EvidenceStatus.NOT_RUN)
    _execute(
        ev,
        {
            "A": EvidenceStatus.PASS,
            "B": EvidenceStatus.FAIL,
            "C": EvidenceStatus.NOT_RUN,
        },
    )
    assert ev.item("A").status == EvidenceStatus.PASS
    assert ev.item("B").status == EvidenceStatus.FAIL
    assert ev.item("C").status == EvidenceStatus.NOT_RUN
    # recording/executing B does not affect A or C
    assert ev.item("A").detail == "two runs isolated"
    assert ev.item("B").detail == "lock timed out"
    assert ev.item("C").detail == ""


def test_supported_statuses():
    ev = QualityEvidence()
    for status in (
        EvidenceStatus.PASS,
        EvidenceStatus.FAIL,
        EvidenceStatus.MISSING,
        EvidenceStatus.NOT_RUN,
    ):
        ev._default_runner = lambda iid, s=status: s
        ev.execute("A")
        assert ev.item("A").status == status


def test_record_rejects_pass_and_fail():
    """record() must not allow PASS/FAIL; only execute() can set those."""
    ev = QualityEvidence()
    for status in (EvidenceStatus.PASS, EvidenceStatus.FAIL):
        try:
            ev.record("A", status, "should not be allowed")
        except ValueError:
            pass
        else:
            raise AssertionError(f"record() accepted {status.value} without execution")
    # record(NOT_RUN) and record(MISSING) are fine.
    ev.record("A", EvidenceStatus.NOT_RUN)
    assert ev.items["A"].status == EvidenceStatus.NOT_RUN
    assert ev.items["A"].executed is False
    # record(MISSING) is accepted as a claim; resolution depends on test module.
    ev.items["B"].test_module = "tests/tanjiro/does_not_exist.py"
    ev.record("B", EvidenceStatus.MISSING)
    assert ev.items["B"].status == EvidenceStatus.MISSING
    assert ev.items["B"].executed is False


def test_missing_test_never_passes():
    ev = QualityEvidence()
    # point A at a nonexistent test module then record NOT_RUN;
    # aggregate must still treat it as MISSING because the test is absent.
    ev.items["A"].test_module = "tests/tanjiro/does_not_exist.py"
    ev.record("A", EvidenceStatus.NOT_RUN, "claimed")
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert agg["summary"]["missing"] >= 1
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


def test_aggregate_backward_compatible():
    ev = QualityEvidence()
    _execute(
        ev,
        {"A": EvidenceStatus.PASS, "B": EvidenceStatus.FAIL, "C": EvidenceStatus.PASS},
    )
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


def test_all_pass_yields_pass_overall():
    """When every item is executed and passes, overall PASS."""
    ev = QualityEvidence()
    _execute(ev, {iid: EvidenceStatus.PASS for iid in ev.items})
    agg = ev.aggregate()
    assert agg["overall"] == "PASS"
    assert agg["green"] == 6
    assert agg["red"] == 0


def test_only_a_pass_rest_unrun_is_fail_overall():
    """Marking a single item PASS while the rest are unrun must not pass overall."""
    ev = QualityEvidence()
    _execute(ev, {"A": EvidenceStatus.PASS})
    agg = ev.aggregate()
    assert agg["summary"]["pass"] == 1
    assert agg["summary"]["not_run"] == 5
    assert agg["green"] == 1
    assert agg["red"] == 5
    assert agg["green"] + agg["red"] == agg["total"]
    assert agg["overall"] == "FAIL"


def test_item_reports_missing_when_test_module_missing():
    """Each item reports on its own: a missing test module forces item-level MISSING."""
    ev = QualityEvidence()
    _execute(
        ev,
        {
            "B": EvidenceStatus.PASS,
            "C": EvidenceStatus.PASS,
            "D": EvidenceStatus.PASS,
            "E": EvidenceStatus.PASS,
            "F": EvidenceStatus.PASS,
        },
    )
    ev.items["A"].test_module = "tests/tanjiro/does_not_exist.py"
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert agg["summary"]["missing"] == 1
    assert agg["red"] == 1
    assert agg["green"] == 5
    assert agg["overall"] == "FAIL"


def test_aggregate_summary_counts():
    ev = QualityEvidence()
    _execute(ev, {"A": EvidenceStatus.PASS, "B": EvidenceStatus.FAIL})
    ev.items["C"].test_module = "tests/tanjiro/does_not_exist.py"
    agg = ev.aggregate()
    s = agg["summary"]
    assert s["pass"] >= 1
    assert s["fail"] >= 1
    assert s["missing"] >= 1
    assert s["not_run"] >= 1
    assert s["total"] == 6


def test_all_missing_yields_fail_overall(tmp_path, monkeypatch):
    ev = QualityEvidence()
    for item in ev.items.values():
        item.test_module = "tests/tanjiro/nonexistent.py"
        item.status = EvidenceStatus.NOT_RUN
    agg = ev.aggregate()
    assert agg["overall"] == "FAIL"
    assert agg["summary"]["missing"] == 6
    assert agg["green"] == 0


def test_item_to_dict_shape():
    item = EvidenceItem("A", "Run-scoped workspace isolation")
    item.mark(EvidenceStatus.PASS, "ok")
    d = item.to_dict()
    assert set(d) == {
        "id",
        "name",
        "status",
        "detail",
        "test_module",
        "test_node",
        "evidence_path",
        "executed",
    }
    assert d["id"] == "A"
    assert d["status"] == "PASS"
    assert d["executed"] is False
