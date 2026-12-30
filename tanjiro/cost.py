"""Idempotency and remediation cost tracking for Tanjiro Phase 3.

Tracks repeated remediation attempts without corrupting prior evidence. Cost is
modelled as a separate concern from correctness: a remediation may succeed
cheaply or fail expensively, and those are recorded independently.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class CostRecord:
    run_id: str
    item_id: str
    status: str                 # "success" | "failure"
    duration_sec: float
    retries: int = 0
    latency_ms: float = 0.0
    cost_units: float = 0.0
    timestamp: float = field(default_factory=time.time)
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Cost is computed independently of correctness.
# cost_units = base_per_attempt + per_retry + per_second_of_duration.
# Correctness (PASS/FAIL) is never derived from cost.
BASE_ATTEMPT_COST = 1.0
PER_RETRY_COST = 0.5
PER_SECOND_COST = 0.01


def compute_cost(duration_sec: float, retries: int) -> float:
    return BASE_ATTEMPT_COST + retries * PER_RETRY_COST + duration_sec * PER_SECOND_COST


class CostTracker:
    """Append-only cost tracker that never corrupts prior evidence."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.records: list[CostRecord] = []
        if path is not None and path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self.records = [CostRecord(**r) for r in data]
            except (json.JSONDecodeError, TypeError, KeyError):
                # Corrupt file: start fresh, do not crash.
                self.records = []

    def record(
        self,
        run_id: str,
        item_id: str,
        status: str,
        duration_sec: float,
        retries: int = 0,
        latency_ms: float = 0.0,
        detail: str = "",
    ) -> CostRecord:
        rec = CostRecord(
            run_id=run_id,
            item_id=item_id,
            status=status,
            duration_sec=duration_sec,
            retries=retries,
            latency_ms=latency_ms,
            cost_units=compute_cost(duration_sec, retries),
            detail=detail,
        )
        self.records.append(rec)
        self._persist()
        return rec

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps([r.to_dict() for r in self.records], indent=2) + "\n"
        # Atomic write: temp file + rename so concurrent readers never see partial.
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.path)

    def total_cost(self) -> float:
        return sum(r.cost_units for r in self.records)

    def by_item(self, item_id: str) -> list[CostRecord]:
        return [r for r in self.records if r.item_id == item_id]

    def success_count(self) -> int:
        return sum(1 for r in self.records if r.status == "success")

    def failure_count(self) -> int:
        return sum(1 for r in self.records if r.status == "failure")

    def repeat_run_count(self, run_id: str) -> int:
        return sum(1 for r in self.records if r.run_id == run_id)

    def summary(self) -> dict[str, Any]:
        return {
            "total_records": len(self.records),
            "success": self.success_count(),
            "failure": self.failure_count(),
            "total_cost_units": self.total_cost(),
            "unique_runs": len({r.run_id for r in self.records}),
        }
