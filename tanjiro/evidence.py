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
    evidence_path: str | None = None
    executed: bool = False

    def mark(self, status: EvidenceStatus, detail: str = "") -> EvidenceItem:
        # A manual claim does not constitute execution; it is not a verified PASS.
        self.status = status
        if detail:
            self.detail = detail
        return self

    def mark_executed(self, status: EvidenceStatus, detail: str = "") -> EvidenceItem:
        """Record a genuine execution result (only execute() may call this)."""
        self.status = status
        self.executed = True
        if detail:
            self.detail = detail
        return self

    def to_dict(self) -> dict[str, Any]:
        # Resolve MISSING so to_dict agrees with item(): a missing/directory test
        # module can never be reported as PASS.
        status = self._resolve_status()
        return {
            "id": self.id,
            "name": self.name,
            "status": status.value,
            "detail": self.detail,
            "test_module": self.test_module,
            "evidence_path": self.evidence_path,
            "executed": self.executed,
        }

    def _resolve_status(self) -> EvidenceStatus:
        # A missing or directory test module can never produce PASS; it is MISSING.
        if not self.test_module or not _test_exists(self.test_module):
            return EvidenceStatus.MISSING
        return self.status


# Item id -> definition. Order is stable for reporting.
ITEMS: dict[str, EvidenceItem] = {
    "A": EvidenceItem(
        "A",
        "Run-scoped workspace isolation",
        test_module="tests/tanjiro/test_l4_real_isolation.py",
    ),
    "B": EvidenceItem(
        "B",
        "Fetch-cache locking and recovery",
        test_module="tests/tanjiro/test_l4_cache.py",
    ),
    "C": EvidenceItem(
        "C",
        "Run-scoped reports",
        test_module="tests/tanjiro/test_l3_reports.py",
    ),
    "D": EvidenceItem(
        "D",
        "Cleanup and retention",
        test_module="tests/tanjiro/test_l4_cleanup.py",
    ),
    "E": EvidenceItem(
        "E",
        "Environment isolation",
        test_module="tests/tanjiro/test_l2_failure_injection.py",
    ),
    "F": EvidenceItem(
        "F",
        "Concurrent recipe execution",
        test_module="tests/tanjiro/test_l4_concurrency.py",
    ),
}


_REPO_ROOT = Path(__file__).resolve().parents[1]


def _test_exists(test_module: str) -> bool:
    candidate = Path(test_module)
    if not candidate.is_absolute():
        candidate = _REPO_ROOT / candidate
    # Must be an existing regular file (a directory or missing path is not a valid test module)
    return candidate.is_file() and not candidate.is_dir()


class QualityEvidence:
    """Container for per-item quality evidence."""

    def __init__(self, items: dict[str, EvidenceItem] | None = None) -> None:
        self.items: dict[str, EvidenceItem] = {}
        source = items or ITEMS
        for item_id, item in source.items():
            self.items[item_id] = EvidenceItem(
                item.id, item.name, item.status, item.detail, item.test_module, item.evidence_path
            )

    def record(self, item_id: str, status: EvidenceStatus, detail: str = "") -> EvidenceItem:
        item = self.items.get(item_id)
        if item is None:
            raise KeyError(f"unknown evidence item: {item_id}")
        item.mark(status, detail)
        return item

    def item(self, item_id: str) -> EvidenceItem | None:
        item = self.items.get(item_id)
        if item is None:
            return None
        status = self._resolve_status(item_id)
        # Each item reports on its own: a missing test module forces MISSING
        # even when the caller recorded PASS. Return a resolved copy so the
        # stored claim is preserved but the reported status is honest.
        if status != item.status or status.value != "PASS" and not item.executed:
            return EvidenceItem(
                item.id, item.name, status, item.detail, item.test_module, item.evidence_path, item.executed
            )
        return item

    def _resolve_status(self, item_id: str) -> EvidenceStatus:
        item = self.items[item_id]
        # A missing or directory test module can never produce PASS; it is MISSING.
        if not item.test_module or not _test_exists(item.test_module):
            return EvidenceStatus.MISSING
        # A claimed PASS that was never actually executed is NOT a verified PASS.
        if item.status == EvidenceStatus.PASS and not item.executed:
            return EvidenceStatus.NOT_RUN
        return item.status

    def mark_executed(self, item_id: str, status: EvidenceStatus, detail: str = "") -> EvidenceItem:
        item = self.items.get(item_id)
        if item is None:
            raise KeyError(f"unknown evidence item: {item_id}")
        return item.mark_executed(status, detail)

    def execute(self, item_id: str) -> EvidenceItem | None:
        """Actually run the item's mapped test module and record the result.

        This is the only path that may set a verified PASS: it runs pytest on
        the item's test_module and records the real outcome.
        """
        item = self.items.get(item_id)
        if item is None:
            return None
        import subprocess
        import sys
        # A missing or directory test module is MISSING, not PASS.
        if not item.test_module or not _test_exists(item.test_module):
            item.mark_executed(EvidenceStatus.MISSING, "test module missing or not a file")
            return item
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", item.test_module, "-q"],
            cwd=str(_REPO_ROOT),
            capture_output=True, text=True, timeout=600,
        )
        if proc.returncode == 0:
            item.mark_executed(EvidenceStatus.PASS, "pytest passed")
        else:
            item.mark_executed(EvidenceStatus.FAIL, f"pytest exit {proc.returncode}")
        return item

    def execute_all(self) -> dict[str, Any]:
        """Execute every item's mapped test, then aggregate."""
        for item_id in sorted(self.items):
            self.execute(item_id)
        return self.aggregate()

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
        # Overall is PASS only when every item was genuinely executed and passed.
        overall = "PASS" if total > 0 and counts["PASS"] == total and all(
            self.items[i].executed for i in self.items
        ) else "FAIL"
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