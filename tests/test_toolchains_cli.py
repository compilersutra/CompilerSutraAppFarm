import subprocess
import sys


def test_toolchains_cli():
    r = subprocess.run([sys.executable, "-m", "csfarm.cli", "toolchains"], capture_output=True, text=True)
    assert r.returncode == 0
    assert "Toolchain registry" in r.stdout
