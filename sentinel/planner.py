from dataclasses import dataclass
from pathlib import Path

@dataclass
class Plan:
    test_id: str
    component: str
    command: list[str]
    expected_exit: int = 0

def plan_cli_help() -> Plan:
    import sys
    return Plan("cli-help", "cli", [sys.executable, "-m", "csfarm.cli", "--help"], 0)
