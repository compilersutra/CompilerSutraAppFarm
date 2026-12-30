import json
import pathlib
import sys

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.cost import CostRecord, CostTracker, compute_cost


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


def test_repeated_execution_does_not_corrupt(tmp_path):
    path = tmp_path / "cost.json"
    t1 = CostTracker(path)
    t1.record("run1", "A", "success", 1.0, retries=0)
    t1.record("run1", "A", "success", 1.0, retries=0)
    # Second tracker loads prior records; counts accumulate, not overwrite.
    t2 = CostTracker(path)
    assert len(t2.records) == 2
    t2.record("run1", "A", "success", 1.0, retries=0)
    t3 = CostTracker(path)
    assert len(t3.records) == 3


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
    tracker.record("r1", "A", "success", 0.1)
    tracker.record("r2", "B", "failure", 0.2)
    assert tracker.success_count() == 1
    assert tracker.failure_count() == 1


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
    tracker.record("r1", "A", "success", 1.0)
    tracker.record("r2", "B", "failure", 2.0)
    s = tracker.summary()
    assert s["total_records"] == 2
    assert s["success"] == 1
    assert s["failure"] == 1
    assert s["unique_runs"] == 2
    assert s["total_cost_units"] > 0


def test_atomic_persist_no_partial(tmp_path):
    path = tmp_path / "cost.json"
    tracker = CostTracker(path)
    tracker.record("r1", "A", "success", 0.5)
    # File must be valid JSON after write.
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    assert len(data) == 1


def test_corrupt_file_starts_fresh(tmp_path):
    path = tmp_path / "cost.json"
    path.write_text("{not json", encoding="utf-8")
    tracker = CostTracker(path)
    assert tracker.records == []
    tracker.record("r1", "A", "success", 0.5)
    assert len(tracker.records) == 1


def test_to_dict_roundtrip():
    rec = CostRecord(run_id="r", item_id="A", status="success", duration_sec=1.0)
    d = rec.to_dict()
    assert d["run_id"] == "r"
    assert d["item_id"] == "A"
    assert d["status"] == "success"
