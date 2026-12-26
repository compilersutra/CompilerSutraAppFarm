import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from tanjiro.runner import run_cli


def test_help():
    r = run_cli([sys.executable, "-m", "csfarm.cli", "--help"])
    assert r["exit_code"] == 0
    assert "Usage" in r["stdout"]

def test_invalid_command():
    r = run_cli([sys.executable, "-m", "csfarm.cli", "nope"])
    assert r["exit_code"] != 0

def test_toolchains_command():
    r = run_cli([sys.executable, "-m", "csfarm.cli", "toolchains"])
    assert r["exit_code"] == 0
    assert "Toolchain registry" in r["stdout"]
