import pathlib
import sys

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.workspaces import workspace


def test_cleanup():
    with workspace() as d:
        assert d.exists()
    assert not d.exists()
