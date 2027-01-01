import json
import pathlib
import sys

import pytest

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.cost import CostRecord, CostStoreError, CostTracker, compute_cost
from tanjiro.remediation import (
    RemediationSession,
    RemediationStatus,
    candidate_patch,
    create_fixture,
)
from tanjiro.runner import run_cli


def test_compute_cost_independent_of_correctness():
    # Cost reflects duration + retries, not correctness.
    assert compute_cost(1.0, 0) == 1.0 + 0.0 + 0.01
    assert compute_cost(0.0, 2) == 1.0 + 1.0 + 0.0
    # Different durations/retries -> different cost; status irrelevant.
    assert compute_cost(5.0, 1) > compute_cost(1.0, 0)


def test_record_basic():
    tracker = CostTracker()
    rec = tracker.record("run1", "A", "success", 0.5, retries=0, latency_ms=12.0)
    assert rec.run_id == "run1"
    assert rec.item_id == "A"
    assert rec.status == "success"
    assert rec.duration_sec == 0.5
    assert rec.retries == 0
    assert rec.latency_ms == 12.0
    assert rec.cost_units > 0
    assert rec.verified is False


def test_repeated_execution_does_not_corrupt(tmp_path):
    path = tmp_path / "cost.json"
    t1 = CostTracker(path)
    t1.record("run1", "A", "failure", 1.0, retries=0, detail="first")
    t1.record("run1", "A", "failure", 1.0, retries=0, detail="second")
    # Second tracker loads prior records; counts accumulate, not overwrite.
    t2 = CostTracker(path)
    assert len(t2.records) == 2
    assert t2.records[0].detail == "first"
    t2.record("run1", "A", "failure", 1.0, retries=0, detail="third")
    t3 = CostTracker(path)
    assert [item.detail for item in t3.records] == ["first", "second", "third"]


def test_idempotency_repeat_run_count(tmp_path):
    path = tmp_path / "cost.json"
    tracker = CostTracker(path)
    tracker.record("run1", "A", "success", 0.5)
    tracker.record("run1", "A", "success", 0.5)
    tracker.record("run2", "A", "failure", 2.0)
    assert tracker.repeat_run_count("run1") == 2
    assert tracker.repeat_run_count("run2") == 1


def test_record_success_and_failure():
    tracker = CostTracker()
    tracker.record_cli_result(
        "r1", "A", {"status": "ok", "exit_code": 0, "duration_sec": 0.1}
    )
    tracker.record_cli_result(
        "r2", "B", {"status": "failed", "exit_code": 1, "duration_sec": 0.2}
    )
    assert tracker.success_count() == 1
    assert tracker.failure_count() == 1


def test_farm_status_aliases_are_counted():
    tracker = CostTracker()
    tracker.record_cli_result(
        "r1", "A", {"status": "ok", "exit_code": 0, "duration_sec": 0.1}
    )
    tracker.record_cli_result(
        "r2", "B", {"status": "failed", "exit_code": 1, "duration_sec": 0.2}
    )
    tracker.record("r3", "C", "ok", 0.1)
    tracker.record("r4", "D", "failed", 0.2)
    assert tracker.success_count() == 1
    assert tracker.failure_count() == 2


def test_caller_success_label_is_not_verified():
    tracker = CostTracker()
    tracker.record("r1", "A", "success", 0.1)
    tracker.record("r2", "B", "ok", 0.1)
    assert tracker.success_count() == 0
    assert tracker.failure_count() == 0


def test_per_item_latency_and_cost():
    tracker = CostTracker()
    tracker.record("r1", "A", "success", 1.0, latency_ms=5.0)
    tracker.record("r1", "B", "failure", 2.0, latency_ms=8.0)
    a_recs = tracker.by_item("A")
    assert len(a_recs) == 1
    assert a_recs[0].latency_ms == 5.0
    b_recs = tracker.by_item("B")
    assert b_recs[0].latency_ms == 8.0


def test_summary():
    tracker = CostTracker()
    tracker.record_cli_result(
        "r1", "A", {"status": "ok", "exit_code": 0, "duration_sec": 1.0}
    )
    tracker.record_cli_result(
        "r2", "B", {"status": "failed", "exit_code": 1, "duration_sec": 2.0}
    )
    s = tracker.summary()
    assert s["total_records"] == 2
    assert s["success"] == 1
    assert s["failure"] == 1
    assert s["unique_runs"] == 2
    assert s["total_cost_units"] > 0


def test_atomic_persist_no_partial(tmp_path):
    path = tmp_path / "cost.json"
    tracker = CostTracker(path)
    tracker.record("r1", "A", "failure", 0.5)
    # File must be valid JSON after write.
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    assert len(data) == 1


def _assert_unreadable_file_is_preserved(path: pathlib.Path, payload: str) -> None:
    path.write_text(payload, encoding="utf-8")
    before = path.read_bytes()
    tracker = CostTracker(path)
    assert tracker.records == []
    assert tracker.load_error
    with pytest.raises(CostStoreError):
        tracker.record("r1", "A", "success", 0.5, detail="replacement")
    assert path.read_bytes() == before


def test_corrupt_file_starts_fresh(tmp_path):
    """A corrupt cost file must be preserved, not replaced by the next record."""
    path = tmp_path / "cost.json"
    _assert_unreadable_file_is_preserved(path, "{not json")


def test_non_list_cost_file_is_preserved(tmp_path):
    path = tmp_path / "cost.json"
    _assert_unreadable_file_is_preserved(
        path, json.dumps({"records": [{"detail": "keep-me"}]})
    )


def test_malformed_cost_record_is_preserved(tmp_path):
    path = tmp_path / "cost.json"
    payload = json.dumps(
        [{"run_id": "r", "item_id": "A", "status": "failed", "detail": "keep-missing"}]
    )
    _assert_unreadable_file_is_preserved(path, payload)


def test_extra_fields_do_not_drop_prior_records(tmp_path):
    path = tmp_path / "cost.json"
    tracker = CostTracker(path)
    tracker.record("r1", "A", "failure", 0.5, detail="keep-extra")
    data = json.loads(path.read_text(encoding="utf-8"))
    data[0]["note"] = "extra"
    path.write_text(json.dumps(data), encoding="utf-8")
    reloaded = CostTracker(path)
    assert reloaded.records[0].detail == "keep-extra"
    reloaded.record("r2", "A", "failure", 0.5, detail="later")
    kept = CostTracker(path)
    assert [item.detail for item in kept.records] == ["keep-extra", "later"]


def test_stale_tracker_does_not_drop_later_record(tmp_path):
    path = tmp_path / "cost.json"
    first = CostTracker(path)
    first.record("run-a", "A", "failure", 0.1, detail="writer-a-first")
    tracker_a = CostTracker(path)
    tracker_b = CostTracker(path)
    tracker_a.record("run-a", "A", "failure", 0.1, detail="writer-a-second")
    tracker_b.record("run-b", "B", "failure", 0.1, detail="writer-b-stale")
    kept = CostTracker(path)
    details = [item.detail for item in kept.records]
    assert details == ["writer-a-first", "writer-a-second", "writer-b-stale"]


def test_to_dict_roundtrip():
    rec = CostRecord(run_id="r", item_id="A", status="success", duration_sec=1.0)
    d = rec.to_dict()
    assert d["run_id"] == "r"
    assert d["item_id"] == "A"
    assert d["status"] == "success"


def test_run_cli_metrics_are_recorded(tmp_path):
    path = tmp_path / "cost.json"
    result = run_cli(["/bin/true"], timeout=10)
    tracker = CostTracker(path)
    rec = tracker.record_cli_result("cli-run", "true", result)
    assert rec.verified is True
    assert rec.duration_sec == result["duration_sec"]
    assert rec.latency_ms == result["duration_sec"] * 1000.0
    assert rec.retries == 0
    assert rec.status == "ok"
    assert tracker.success_count() == 1


def test_repeated_remediation_records_real_metrics(tmp_path):
    cost_path = tmp_path / "cost.json"
    fixture = create_fixture(tmp_path)
    patch = candidate_patch(tmp_path)
    session = RemediationSession(cost_path=cost_path)

    first = session.run(fixture=fixture, patch=patch)
    assert first.status == RemediationStatus.RESOLVED
    first_evidence = pathlib.Path(first.evidence_path)
    first_payload = first_evidence.read_text(encoding="utf-8")
    first_cost = json.loads(cost_path.read_text(encoding="utf-8"))
    assert first_cost
    assert first_evidence.is_file()

    second = session.run(fixture=fixture, patch=patch)
    assert second.status == RemediationStatus.RESOLVED
    assert first_evidence.read_text(encoding="utf-8") == first_payload
    assert pathlib.Path(second.evidence_path).is_file()
    assert second.evidence_path != first.evidence_path

    tracker = CostTracker(cost_path)
    session_records = tracker.by_item(fixture.name)
    assert len(session_records) == 2
    assert session_records[0].detail == "RESOLVED"
    assert session_records[1].detail == "RESOLVED"
    assert session_records[0].retries == 0
    assert session_records[1].retries == 1
    for rec in tracker.records:
        assert rec.duration_sec >= 0
        assert rec.latency_ms >= 0
        assert rec.retries >= 0
        assert rec.verified is True
    assert tracker.success_count() >= 2
    assert first.before["duration_sec"] >= 0
    before_records = [item for item in tracker.records if item.detail == "before"]
    assert before_records
    assert before_records[0].duration_sec == first.before["duration_sec"]
    assert before_records[0].status == "failed"
    after_records = [item for item in tracker.records if item.detail == "after"]
    assert after_records[0].status == "ok"
    assert after_records[0].duration_sec == first.after["duration_sec"]


def test_failed_remediation_records_failure(tmp_path):
    cost_path = tmp_path / "cost.json"
    fixture = create_fixture(tmp_path)
    bad_patch = tmp_path / "bad.diff"
    bad_patch.write_text(
        "--- a/nonexistent.c\n+++ b/nonexistent.c\n@@ -1 +1 @@\n-foo\n+bar\n",
        encoding="utf-8",
    )
    session = RemediationSession(cost_path=cost_path)
    result = session.run(fixture=fixture, patch=bad_patch)
    assert result.status == RemediationStatus.REJECTED
    tracker = CostTracker(cost_path)
    session_records = tracker.by_item(fixture.name)
    assert len(session_records) == 1
    assert session_records[0].verified is True
    assert session_records[0].status == "failed"
    assert tracker.success_count() == 0
    assert tracker.failure_count() >= 1
