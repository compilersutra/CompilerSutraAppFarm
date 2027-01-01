"""Idempotency and remediation cost tracking for Tanjiro Phase 3.

Tracks repeated remediation attempts without corrupting prior evidence. Cost is
modelled as a separate concern from correctness: a remediation may succeed
cheaply or fail expensively, and those are recorded independently.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

SUCCESS_STATUSES = frozenset({"success", "ok", "pass", "passed", "resolved"})
FAILURE_STATUSES = frozenset(
    {"failure", "failed", "fail", "timeout", "rejected", "regression", "error"}
)


class CostStoreError(RuntimeError):
    """Raised when an existing cost file cannot be loaded safely."""


@dataclass
class CostRecord:
    run_id: str
    item_id: str
    status: str
    duration_sec: float
    retries: int = 0
    latency_ms: float = 0.0
    cost_units: float = 0.0
    timestamp: float = field(default_factory=time.time)
    detail: str = ""
    verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Cost is computed independently of correctness.
# cost_units = base_per_attempt + per_retry + per_second_of_duration.
# Correctness (PASS/FAIL) is never derived from cost.
BASE_ATTEMPT_COST = 1.0
PER_RETRY_COST = 0.5
PER_SECOND_COST = 0.01

_KNOWN_FIELDS = {item.name for item in fields(CostRecord)}
_REQUIRED_FIELDS = ("run_id", "item_id", "status", "duration_sec")


def compute_cost(duration_sec: float, retries: int) -> float:
    return BASE_ATTEMPT_COST + retries * PER_RETRY_COST + duration_sec * PER_SECOND_COST


def normalize_status(status: str) -> str:
    value = str(status).strip().lower()
    if value in SUCCESS_STATUSES:
        return "success"
    if value in FAILURE_STATUSES:
        return "failure"
    return value


def cli_succeeded(result: Mapping[str, Any]) -> bool:
    return result.get("status") == "ok" and result.get("exit_code") == 0


def _record_from_mapping(payload: Mapping[str, Any]) -> CostRecord:
    missing = [name for name in _REQUIRED_FIELDS if name not in payload]
    if missing:
        raise CostStoreError(f"cost record missing fields: {', '.join(missing)}")
    known = {key: payload[key] for key in payload if key in _KNOWN_FIELDS}
    try:
        return CostRecord(**known)
    except (TypeError, ValueError) as exc:
        raise CostStoreError(f"malformed cost record: {exc}") from exc


def load_records(path: Path) -> list[CostRecord]:
    """Load a cost file. Missing files are empty. Corrupt files raise."""
    if not path.exists():
        return []
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CostStoreError(f"cannot read cost file {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CostStoreError(f"cost file is not valid JSON: {path}") from exc
    if not isinstance(data, list):
        raise CostStoreError(f"cost file is not a list: {path}")
    records: list[CostRecord] = []
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            raise CostStoreError(f"cost record {index} is not an object: {path}")
        records.append(_record_from_mapping(item))
    return records


class CostTracker:
    """Append-only cost tracker that never corrupts prior evidence."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        self.records: list[CostRecord] = []
        self.load_error: str | None = None
        if self.path is not None and self.path.exists():
            try:
                self.records = load_records(self.path)
            except CostStoreError as exc:
                # Keep the unreadable file as-is. Writes refuse to replace it.
                self.records = []
                self.load_error = str(exc)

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
        """Store a caller-supplied label. This is not a verified success."""
        rec = CostRecord(
            run_id=run_id,
            item_id=item_id,
            status=status,
            duration_sec=duration_sec,
            retries=retries,
            latency_ms=latency_ms,
            cost_units=compute_cost(duration_sec, retries),
            detail=detail,
            verified=False,
        )
        self._append(rec)
        return rec

    def record_cli_result(
        self,
        run_id: str,
        item_id: str,
        result: Mapping[str, Any],
        retries: int = 0,
        detail: str = "",
    ) -> CostRecord:
        """Record a run_cli result using the measured duration and status."""
        duration_sec = float(result.get("duration_sec") or 0.0)
        succeeded = cli_succeeded(result)
        raw_status = str(result.get("status") or "failed")
        if succeeded:
            stored_status = "ok"
        elif normalize_status(raw_status) == "failure":
            stored_status = raw_status
        else:
            stored_status = "failed"
        rec = CostRecord(
            run_id=run_id,
            item_id=item_id,
            status=stored_status,
            duration_sec=duration_sec,
            retries=retries,
            latency_ms=duration_sec * 1000.0,
            cost_units=compute_cost(duration_sec, retries),
            detail=detail,
            verified=True,
        )
        self._append(rec)
        return rec

    def record_verified(
        self,
        run_id: str,
        item_id: str,
        *,
        succeeded: bool,
        duration_sec: float,
        retries: int = 0,
        latency_ms: float | None = None,
        detail: str = "",
        status: str | None = None,
    ) -> CostRecord:
        """Record an executed outcome. A success counts only when succeeded."""
        if succeeded:
            stored = "ok"
        elif status is not None and normalize_status(status) == "failure":
            stored = status
        else:
            stored = "failed"
        rec = CostRecord(
            run_id=run_id,
            item_id=item_id,
            status=stored,
            duration_sec=duration_sec,
            retries=retries,
            latency_ms=duration_sec * 1000.0 if latency_ms is None else latency_ms,
            cost_units=compute_cost(duration_sec, retries),
            detail=detail,
            verified=True,
        )
        self._append(rec)
        return rec

    def _append(self, rec: CostRecord) -> None:
        if self.path is None:
            self.records.append(rec)
            return
        with self._locked():
            current = self._read_existing()
            current.append(rec)
            self._write_records(current)
            self.records = current
            self.load_error = None

    def _read_existing(self) -> list[CostRecord]:
        if self.path is None or not self.path.exists():
            return []
        return load_records(self.path)

    def _write_records(self, records: list[CostRecord]) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps([item.to_dict() for item in records], indent=2) + "\n"
        fd, tmp_name = tempfile.mkstemp(
            prefix=self.path.name + ".",
            suffix=".tmp",
            dir=self.path.parent,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise

    @contextmanager
    def _locked(self) -> Iterator[None]:
        if self.path is None:
            yield
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_name(self.path.name + ".lock")
        with lock_path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def total_cost(self) -> float:
        return sum(item.cost_units for item in self.records)

    def by_item(self, item_id: str) -> list[CostRecord]:
        return [item for item in self.records if item.item_id == item_id]

    def success_count(self) -> int:
        return sum(
            1
            for item in self.records
            if item.verified and normalize_status(item.status) == "success"
        )

    def failure_count(self) -> int:
        return sum(
            1 for item in self.records if normalize_status(item.status) == "failure"
        )

    def repeat_run_count(self, run_id: str) -> int:
        return sum(1 for item in self.records if item.run_id == run_id)

    def summary(self) -> dict[str, Any]:
        return {
            "total_records": len(self.records),
            "success": self.success_count(),
            "failure": self.failure_count(),
            "total_cost_units": self.total_cost(),
            "unique_runs": len({item.run_id for item in self.records}),
        }
