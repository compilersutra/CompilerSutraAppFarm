import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from sentinel.discovery import discover_components
from sentinel.inventory import inventory
from sentinel.models import Status

def test_discovery():
    comps = discover_components(pathlib.Path("."))
    assert "cli.py" in comps

def test_inventory():
    inv = inventory(["cli.py"])
    assert inv["cli.py"] == "NOT_TESTED"
