import json
import pathlib
import sys

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.evidence import EvidenceStatus, QualityEvidence, run_quality_evidence


def _passing_module(tmp_path, name="pass_module.py"):
    path = tmp_path / name
    path.write_text("def test_always_pass():\n    assert True\n", encoding="utf-8")
    return str(path)


def _failing_module(tmp_path, name="fail_module.py"):
    path = tmp_path / name
    path.write_text("def test_always_fail():\n    assert False\n", encoding="utf-8")
    return str(path)


def _remap(ev, item_id, module, node="test_always_pass"):
    item = ev.items[item_id]
    item.test_module = module
    item.test_node = node
    item.test_nodes = [node] if node else []
    ev._receipts.pop(item_id, None)


def test_each_item_reports_independently():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS, "two runs isolated")
    ev.record("B", EvidenceStatus.FAIL, "lock timed out")
    ev.record("C", EvidenceStatus.NOT_RUN)
    assert ev.item("A").status == EvidenceStatus.NOT_RUN
    assert ev.item("B").status == EvidenceStatus.FAIL
    assert ev.item("C").status == EvidenceStatus.NOT_RUN
    assert ev.items["A"].to_dict()["status"] == ev.item("A").to_dict()["status"]
    assert ev.items["B"].to_dict()["status"] == "FAIL"


def test_supported_statuses(tmp_path):
    ev = QualityEvidence()
    _remap(ev, "A", _passing_module(tmp_path))
    ev.execute("A")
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
    ev.items["A"].test_node = ""
    ev.items["A"].test_nodes = []
    ev.record("A", EvidenceStatus.PASS, "claimed")
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert ev.items["A"].to_dict()["status"] == "MISSING"
    assert ev.item("A").status == EvidenceStatus.MISSING
    assert agg["summary"]["missing"] == 1
    assert agg["overall"] == "FAIL"


def test_directory_test_module_is_missing_not_pass():
    ev = QualityEvidence()
    ev.items["A"].test_module = "tests/tanjiro"
    ev.items["A"].test_node = ""
    ev.items["A"].test_nodes = []
    ev.record("A", EvidenceStatus.PASS, "claimed")
    ev.items["A"].status = EvidenceStatus.PASS
    ev.items["A"].executed = True
    agg = ev.aggregate()
    assert agg["items"]["A"]["status"] == "MISSING"
    assert ev.items["A"].to_dict()["status"] == "MISSING"
    assert ev.item("A").to_dict()["status"] == "MISSING"
    assert agg["overall"] == "FAIL"
    ev.execute("A")
    assert ev.item("A").status == EvidenceStatus.MISSING


def test_to_dict_agrees_with_item_after_injected_pass():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS, "claimed without running")
    reported = ev.item("A")
    stored = ev.items["A"].to_dict()
    assert reported.status == EvidenceStatus.NOT_RUN
    assert reported.to_dict()["status"] == "NOT_RUN"
    assert stored["status"] == "NOT_RUN"
    assert stored["status"] == reported.to_dict()["status"]
    assert ev.aggregate()["items"]["A"]["status"] == "NOT_RUN"
    assert ev.aggregate()["overall"] == "FAIL"


def test_missing_module_to_dict_agrees_after_injected_pass():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS, "claimed without running")
    ev.items["A"].test_module = "tests/tanjiro/does_not_exist.py"
    ev.items["A"].test_node = ""
    ev.items["A"].test_nodes = []
    reported = ev.item("A")
    assert reported.status == EvidenceStatus.MISSING
    assert reported.to_dict()["status"] == "MISSING"
    assert ev.items["A"].to_dict()["status"] == "MISSING"
    assert ev.aggregate()["overall"] == "FAIL"


def test_mark_executed_and_stored_fields_cannot_make_overall_pass():
    ev = QualityEvidence()
    for item_id in ev.items:
        ev.mark_executed(item_id, EvidenceStatus.PASS, "injected")
    assert ev.aggregate()["overall"] == "FAIL"
    assert ev.aggregate()["green"] == 0

    ev = QualityEvidence()
    for item in ev.items.values():
        item.status = EvidenceStatus.PASS
        item.executed = True
    agg = ev.aggregate()
    assert agg["overall"] == "FAIL"
    assert agg["green"] == 0
    for item_id in ev.items:
        assert ev.items[item_id].to_dict()["status"] != "PASS"
        assert ev.item(item_id).status != EvidenceStatus.PASS


def test_aggregate_backward_compatible():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS)
    ev.record("B", EvidenceStatus.FAIL)
    ev.record("C", EvidenceStatus.PASS)
    agg = ev.aggregate()
    assert "green" in agg and "red" in agg and "total" in agg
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


def test_all_pass_requires_mapped_execution(tmp_path):
    ev = QualityEvidence()
    for item_id in ev.items:
        ev.record(item_id, EvidenceStatus.PASS, "claimed")
    assert ev.aggregate()["overall"] == "FAIL"

    modules = {
        item_id: _passing_module(tmp_path, f"p_{item_id}.py") for item_id in ev.items
    }
    for item_id, module in modules.items():
        _remap(ev, item_id, module)
    ev.execute_all()
    agg = ev.aggregate()
    assert agg["overall"] == "PASS"
    assert agg["green"] == 6
    assert agg["red"] == 0


def test_default_mapped_proofs_can_pass():
    ev = QualityEvidence()
    ev.execute_all()
    agg = ev.aggregate()
    assert agg["overall"] == "PASS"
    assert agg["green"] == 6
    assert agg["red"] == 0
    for item_id, entry in agg["items"].items():
        assert entry["status"] == "PASS"
        assert (
            ev.items[item_id].to_dict()["status"] == ev.item(item_id).to_dict()["status"]
        )
        receipt = ev.execution(item_id)
        assert receipt["executed"] is True
        assert receipt["returncode"] == 0
        command = " ".join(receipt["command"])
        assert ev.items[item_id].test_module in command


def test_only_a_pass_rest_unrun_is_fail_overall():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS, "claimed")
    agg = ev.aggregate()
    assert agg["summary"]["pass"] == 0
    assert agg["red"] == 6
    assert agg["overall"] == "FAIL"


def test_item_reports_missing_when_test_module_missing():
    ev = QualityEvidence()
    ev.record("A", EvidenceStatus.PASS, "claimed without running")
    ev.items["A"].test_module = "tests/tanjiro/does_not_exist.py"
    ev.items["A"].test_node = ""
    ev.items["A"].test_nodes = []
    reported = ev.item("A")
    assert reported is not None
    assert reported.status == EvidenceStatus.MISSING
    assert ev.items["A"].to_dict()["status"] == "MISSING"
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
    summary = agg["summary"]
    assert summary["total"] == 6
    assert summary["pass"] == 0
    assert summary["fail"] == 1
    assert summary["missing"] == 1
    assert summary["not_run"] == 4


def test_all_missing_yields_fail_overall():
    ev = QualityEvidence()
    for item in ev.items.values():
        item.test_module = "tests/tanjiro/nonexistent.py"
        item.test_node = ""
        item.test_nodes = []
        item.status = EvidenceStatus.NOT_RUN
    agg = ev.aggregate()
    assert agg["overall"] == "FAIL"
    assert agg["summary"]["missing"] == 6
    assert agg["green"] == 0


def test_item_to_dict_shape(tmp_path):
    ev = QualityEvidence()
    _remap(ev, "A", _passing_module(tmp_path))
    ev.execute("A")
    payload = ev.items["A"].to_dict()
    assert set(payload) == {
        "id",
        "name",
        "status",
        "detail",
        "test_module",
        "test_node",
        "evidence_path",
        "executed",
    }
    assert payload["id"] == "A"
    assert payload["status"] == "PASS"
    assert payload["executed"] is True
    assert payload == ev.item("A").to_dict()


def test_execute_sets_executed_and_reports_pass(tmp_path):
    ev = QualityEvidence()
    _remap(ev, "A", _passing_module(tmp_path))
    ev.execute("A")
    item = ev.item("A")
    assert item is not None
    assert item.status == EvidenceStatus.PASS
    assert item.executed is True
    assert ev.aggregate()["items"]["A"]["status"] == "PASS"
    assert ev.items["A"].to_dict()["status"] == "PASS"


def test_execute_missing_module_is_missing(tmp_path):
    ev = QualityEvidence()
    ev.items["A"].test_module = str(tmp_path / "nope.py")
    ev.items["A"].test_node = ""
    ev.items["A"].test_nodes = []
    ev.execute("A")
    assert ev.item("A").status == EvidenceStatus.MISSING
    assert ev.items["A"].to_dict()["status"] == "MISSING"
    assert ev.aggregate()["overall"] == "FAIL"


def test_execute_failing_module_is_fail(tmp_path):
    ev = QualityEvidence()
    _remap(ev, "A", _failing_module(tmp_path), node="test_always_fail")
    ev.execute("A")
    assert ev.item("A").status == EvidenceStatus.FAIL
    assert ev.aggregate()["overall"] == "FAIL"


def test_runner_emits_executed_af_evidence(tmp_path):
    out = tmp_path / "af-evidence.json"
    payload = run_quality_evidence(out)
    assert out.is_file()
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["aggregate"]["overall"] == "PASS"
    assert loaded["aggregate"]["green"] == 6
    assert set(loaded["items"]) == {"A", "B", "C", "D", "E", "F"}
    for item_id in loaded["items"]:
        assert loaded["execution"][item_id]["executed"] is True
        assert loaded["items"][item_id]["status"] == "PASS"
    assert payload["aggregate"]["overall"] == "PASS"
