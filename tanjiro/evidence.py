"""Per-item A–F quality evidence for Tanjiro Phase 3 reliability guarantees.

Tracks independent evidence for each remediation guarantee instead of a single
aggregate result:

- A: Run-scoped workspace isolation.
- B: Fetch-cache locking and recovery.
- C: Run-scoped reports.
- D: Cleanup and retention.
- E: Environment isolation.
- F: Concurrent recipe execution.

Each item reports independently with one of PASS, FAIL, MISSING, NOT_RUN. An
item whose test module is missing is MISSING (never PASS). An item that was
never executed stays NOT_RUN and counts as red for backward-compatible scoring,
so green + red always equals total. The overall result is PASS only when every
item has been executed and passed.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any


class EvidenceStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    MISSING = "MISSING"
    NOT_RUN = "NOT_RUN"


@dataclass
class EvidenceItem:
    id: str
    name: str
    status: EvidenceStatus = EvidenceStatus.NOT_RUN
    detail: str = ""
    test_module: str = ""
    test_node: str = ""
    evidence_path: str | None = None
    executed: bool = False

    def mark(self, status: EvidenceStatus, detail: str = "") -> EvidenceItem:
        self.status = status
        if detail:
            self.detail = detail
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status.value,
            "detail": self.detail,
            "test_module": self.test_module,
            "test_node": self.test_node,
            "evidence_path": self.evidence_path,
            "executed": self.executed,
        }


# Item id -> definition. Each maps to a proving test node in the A-F
# guarantee suite so execution runs exactly the test that proves the item.
_PROOF = "tests/tanjiro/test_l5_af_guarantees.py"
ITEMS: dict[str, EvidenceItem] = {
    "A": EvidenceItem(
        "A",
        "Run-scoped workspace isolation",
        test_module=_PROOF,
        test_node="test_a_workspace_isolation_no_leak",
    ),
    "B": EvidenceItem(
        "B",
        "Fetch-cache locking and recovery",
        test_module=_PROOF,
        test_node="test_b_cache_concurrent_one_winner_and_no_partial",
    ),
    "C": EvidenceItem(
        "C",
        "Run-scoped reports",
        test_module=_PROOF,
        test_node="test_c_reports_are_run_scoped_no_merge",
    ),
    "D": EvidenceItem(
        "D",
        "Cleanup and retention",
        test_module=_PROOF,
        test_node="test_d_cleanup_preserves_protected_and_refuses_unowned",
    ),
    "E": EvidenceItem(
        "E",
        "Environment isolation",
        test_module=_PROOF,
        test_node="test_e_env_isolation_no_leak_and_overlay",
    ),
    "F": EvidenceItem(
        "F",
        "Concurrent recipe execution",
        test_module=_PROOF,
        test_node="test_f_concurrent_execution_isolated_and_correct",
    ),
}


_REPO_ROOT = Path(__file__).resolve().parents[1]


def _test_exists(test_module: str) -> bool:
    candidate = Path(test_module)
    if not candidate.is_absolute():
        candidate = _REPO_ROOT / candidate
    return candidate.exists()


class QualityEvidence:
    """Container for per-item quality evidence."""

    def __init__(self, items: dict[str, EvidenceItem] | None = None) -> None:
        self.items: dict[str, EvidenceItem] = {}
        source = items or ITEMS
        for item_id, item in source.items():
            self.items[item_id] = EvidenceItem(
                item.id,
                item.name,
                item.status,
                item.detail,
                item.test_module,
                item.test_node,
                item.evidence_path,
                item.executed,
            )

    def record(
        self, item_id: str, status: EvidenceStatus, detail: str = ""
    ) -> EvidenceItem:
        item = self.items.get(item_id)
        if item is None:
            raise KeyError(f"unknown evidence item: {item_id}")
        # A bare record is a claim, not evidence: only NOT_RUN or MISSING may be
        # recorded directly. PASS and FAIL can only come from execute(), which
        # actually runs the mapped test. This prevents a caller from marking all
        # items PASS without running any tests (the false-PASS hole).
        if status in (EvidenceStatus.PASS, EvidenceStatus.FAIL):
            raise ValueError(
                f"record() cannot set {status.value}; use execute() to run the "
                f"mapped test and record its real result"
            )
        item.mark(status, detail)
        item.executed = False
        return item

    def _default_runner(self, item_id: str) -> EvidenceStatus:
        import subprocess
        import sys

        module = self.items[item_id].test_module
        if not module or not _test_exists(module):
            return EvidenceStatus.MISSING
        target = module
        if self.items[item_id].test_node:
            target = f"{module}::{self.items[item_id].test_node}"
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", target, "-q"],
            capture_output=True,
            text=True,
        )
        return EvidenceStatus.PASS if proc.returncode == 0 else EvidenceStatus.FAIL

    def execute(self, item_id: str) -> EvidenceItem:
        """Run the item's mapped test and record the real result.

        Only an executed item can contribute a PASS to the aggregate, and the
        mapped test is always the one that runs, so a caller cannot mark items
        PASS without executing their tests.
        """
        item = self.items[item_id]
        status = self._default_runner(item_id)
        item.status = status
        item.executed = True
        return item

    def execute_all(self) -> QualityEvidence:
        for item_id in self.items:
            self.execute(item_id)
        return self

    def item(self, item_id: str) -> EvidenceItem | None:
        item = self.items.get(item_id)
        if item is None:
            return None
        status = self._resolve_status(item_id)
        # Report the honest resolved status, preserving the stored claim.
        if status != item.status:
            return EvidenceItem(
                item.id,
                item.name,
                status,
                item.detail,
                item.test_module,
                item.test_node,
                item.evidence_path,
                item.executed,
            )
        return item

    def _resolve_status(self, item_id: str) -> EvidenceStatus:
        item = self.items[item_id]
        # A missing test module can never produce PASS; it is MISSING.
        if not item.test_module or not _test_exists(item.test_module):
            return EvidenceStatus.MISSING
        # An unexecuted item (e.g. a bare record(PASS) claim) is NOT_RUN and
        # never counts as a PASS in the aggregate.
        if not item.executed:
            return EvidenceStatus.NOT_RUN
        return item.status

    def aggregate(self) -> dict[str, Any]:
        """Return backward-compatible aggregate plus per-item evidence.

        Shape:
          {
            "items": {id: {id,name,status,detail,test_module,evidence_path}},
            "summary": {"pass","fail","missing","not_run","total"},
            "overall": "PASS"|"FAIL",
            "green": <count of PASS>,   # backward-compatible
            "red": <count of non-PASS>,  # FAIL + NOT_RUN + MISSING, so green+red==total
            "total": <count>,
          }
        """
        per_item: dict[str, Any] = {}
        counts = {s.value: 0 for s in EvidenceStatus}
        for item_id in sorted(self.items):
            status = self._resolve_status(item_id)
            item = self.items[item_id]
            entry = item.to_dict()
            entry["status"] = status.value
            per_item[item_id] = entry
            counts[status.value] += 1
        total = sum(counts.values())
        # Overall is PASS only when every item was executed and passed.
        overall = "PASS" if total > 0 and counts["PASS"] == total else "FAIL"
        # Backward-compatible scoring: anything that is not a confirmed PASS is red,
        # so green + red always equals total and never-run checks are never hidden.
        red = counts["FAIL"] + counts["NOT_RUN"] + counts["MISSING"]
        return {
            "items": per_item,
            "summary": {
                "pass": counts["PASS"],
                "fail": counts["FAIL"],
                "missing": counts["MISSING"],
                "not_run": counts["NOT_RUN"],
                "total": total,
            },
            "overall": overall,
            "green": counts["PASS"],
            "red": red,
            "total": total,
        }
