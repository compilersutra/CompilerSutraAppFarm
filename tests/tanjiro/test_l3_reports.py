import json, pathlib, tempfile
sys_path = str(pathlib.Path(__file__).resolve().parents[2])
import sys; sys.path.insert(0, sys_path)
from csfarm.reports import load_report, junit_xml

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
