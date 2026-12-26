import json
import pathlib
import sys

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.workspaces import workspace

from csfarm.reports import load_report


def test_stale_report_isolation():
    with workspace() as a, workspace() as b:
        (a/"report.json").write_text(json.dumps({"results":{"a":{"ok":True}},"green":1,"red":0,"total":1}))
        rb = load_report(b/"report.json") if (b/"report.json").exists() else None
        assert rb is None
