import sys, pathlib, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from sentinel.defects import Defect, validate_status
from sentinel.reporting import json_report, markdown_report
from sentinel.coverage import coverage
from sentinel.regression import compare

def test_defect():
    d = Defect(title="x")
    assert d.status == "OPEN"
    validate_status("FIXED")

def test_report():
    r = [{"test_id":"a","state":"COMPLETED"}]
    j = json_report("run1", r)
    m = markdown_report("run1", r)
    assert j["total"] == 1
    assert "run1" in m

def test_coverage():
    assert coverage(["a","b"], ["a"])["untested"] == 1

def test_regression():
    old = [{"test_id":"a"}]
    new = [{"test_id":"b"}]
    assert compare(old,new)["new"] == ["b"]
