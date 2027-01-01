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
item whose test module is missing or is not a file is MISSING (never PASS). An
item that was never executed stays NOT_RUN and counts as red for
backward-compatible scoring, so green + red always equals total.

Overall PASS requires a current receipt from a real pytest run of the mapped
proof. Public ``mark_executed(PASS)``, stored ``status``, and stored
``executed`` cannot produce PASS. ``record(PASS)`` is a claim and reports
NOT_RUN. ``items[id].to_dict()`` uses the same resolve rules as ``item()``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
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
    test_nodes: list[str] = field(default_factory=list)
    evidence_path: str | None = None
    executed: bool = False
    _owner: Any = field(default=None, repr=False, compare=False)

    def mark(self, status: EvidenceStatus, detail: str = "") -> EvidenceItem:
        self.status = status
        if detail:
            self.detail = detail
        return self

    def mark_executed(self, status: EvidenceStatus, detail: str = "") -> EvidenceItem:
        """Record a caller-supplied status. This is not a verified pytest run."""
        self.status = status
        self.executed = True
        if detail:
            self.detail = detail
        return self

    def mapped_nodes(self) -> list[str]:
        if self.test_nodes:
            return list(self.test_nodes)
        if self.test_node:
            return [self.test_node]
        return []

    def to_dict(self) -> dict[str, Any]:
        status = self._resolved_status()
        executed = self._resolved_executed()
        detail = self.detail
        if self._owner is not None:
            detail = self._owner._resolved_detail(self.id)
        return {
            "id": self.id,
            "name": self.name,
            "status": status.value,
            "detail": detail,
            "test_module": self.test_module,
            "test_node": self.test_node
            or (self.mapped_nodes()[0] if self.mapped_nodes() else ""),
            "evidence_path": self.evidence_path,
            "executed": executed,
        }

    def _resolved_status(self) -> EvidenceStatus:
        if self._owner is not None:
            return self._owner._resolve_status(self.id)
        if not self.test_module or not _test_exists(self.test_module):
            return EvidenceStatus.MISSING
        # Standalone items have no execution receipt, so a claimed PASS is not PASS.
        if self.status == EvidenceStatus.PASS:
            return EvidenceStatus.NOT_RUN
        return self.status

    def _resolved_executed(self) -> bool:
        if self._owner is not None:
            receipt = self._owner._receipts.get(self.id)
            return bool(receipt is not None and receipt.executed and receipt.matches(self))
        return False


# Item id -> definition. Each maps to the proving test node(s) for that guarantee
# so execution runs exactly the tests that prove the item.
ITEMS: dict[str, EvidenceItem] = {
    "A": EvidenceItem(
        "A",
        "Run-scoped workspace isolation",
        test_module="tests/tanjiro/test_l4_real_isolation.py",
        test_node="test_plan_isolation",
        test_nodes=["test_plan_isolation"],
    ),
    "B": EvidenceItem(
        "B",
        "Fetch-cache locking and recovery",
        test_module="tests/tanjiro/test_l4_cache.py",
        test_node="test_cache_concurrent_fetch_one_artifact",
        test_nodes=[
            "test_cache_concurrent_fetch_one_artifact",
            "test_cache_interrupted_staging_cleaned",
        ],
    ),
    "C": EvidenceItem(
        "C",
        "Run-scoped reports",
        test_module="tests/tanjiro/test_l3_reports.py",
        test_node="test_reports_are_run_scoped_farm_artifacts",
        test_nodes=["test_reports_are_run_scoped_farm_artifacts"],
    ),
    "D": EvidenceItem(
        "D",
        "Cleanup and retention",
        test_module="tests/tanjiro/test_l4_workspaces.py",
        test_node="test_cleanup_preserves_protected_subdirs",
        test_nodes=[
            "test_cleanup_preserves_protected_subdirs",
            "test_cleanup_refuses_unowned_directory",
            "test_recover_stale_workspaces_removes_old",
        ],
    ),
    "E": EvidenceItem(
        "E",
        "Environment isolation",
        test_module="tests/tanjiro/test_l2_failure_injection.py",
        test_node="test_isolated_env_does_not_leak_parent_variables",
        test_nodes=[
            "test_isolated_env_does_not_leak_parent_variables",
            "test_env_overlay_preserves_unrelated_parent_variables",
        ],
    ),
    "F": EvidenceItem(
        "F",
        "Concurrent recipe execution",
        test_module="tests/tanjiro/test_l4_concurrency.py",
        test_node="test_concurrent_recipe_execution_isolated",
        test_nodes=["test_concurrent_recipe_execution_isolated"],
    ),
}


_REPO_ROOT = Path(__file__).resolve().parents[1]


def _test_path(test_module: str) -> Path | None:
    if not test_module:
        return None
    candidate = Path(test_module)
    if not candidate.is_absolute():
        candidate = _REPO_ROOT / candidate
    return candidate


def _test_exists(test_module: str) -> bool:
    """True only when the mapped module is a regular file.

    Directories must never count as existing test modules: pytest could collect
    a directory and report success for unrelated tests.
    """
    path = _test_path(test_module)
    return path is not None and path.is_file()


def _module_digest(test_module: str) -> str:
    path = _test_path(test_module)
    if path is None or not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _nodes_digest(test_nodes: list[str]) -> str:
    payload = "\n".join(test_nodes)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _pytest_env() -> dict[str, str]:
    env = os.environ.copy()
    extra = [str(_REPO_ROOT / "src"), str(_REPO_ROOT)]
    current = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([*extra, current] if current else extra)
    return env


@dataclass
class _RunReceipt:
    status: EvidenceStatus
    executed: bool
    test_module: str
    test_nodes: tuple[str, ...]
    returncode: int | None = None
    command: list[str] = field(default_factory=list)
    nonce: str = ""
    timestamp: float = 0.0
    module_sha256: str = ""
    node_sha256: str = ""
    detail: str = ""

    def matches(self, item: EvidenceItem) -> bool:
        if item.test_module != self.test_module:
            return False
        if tuple(item.mapped_nodes()) != self.test_nodes:
            return False
        if not self.executed:
            return True
        return (
            _module_digest(item.test_module) == self.module_sha256
            and _nodes_digest(item.mapped_nodes()) == self.node_sha256
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "executed": self.executed,
            "test_module": self.test_module,
            "test_nodes": list(self.test_nodes),
            "returncode": self.returncode,
            "command": list(self.command),
            "nonce": self.nonce,
            "timestamp": self.timestamp,
            "module_sha256": self.module_sha256,
            "node_sha256": self.node_sha256,
            "detail": self.detail,
        }


class QualityEvidence:
    """Container for per-item quality evidence backed by real test receipts."""

    def __init__(self, items: dict[str, EvidenceItem] | None = None) -> None:
        self.items: dict[str, EvidenceItem] = {}
        self._receipts: dict[str, _RunReceipt] = {}
        source = items or ITEMS
        for item_id, item in source.items():
            nodes = item.mapped_nodes()
            copied = EvidenceItem(
                item.id,
                item.name,
                item.status,
                item.detail,
                item.test_module,
                item.test_node or (nodes[0] if nodes else ""),
                list(nodes),
                item.evidence_path,
                False,
            )
            copied._owner = self
            self.items[item_id] = copied

    def record(
        self, item_id: str, status: EvidenceStatus, detail: str = ""
    ) -> EvidenceItem:
        item = self.items.get(item_id)
        if item is None:
            raise KeyError(f"unknown evidence item: {item_id}")
        # A bare record is a claim, not evidence. It does not write a receipt,
        # so it can never by itself produce a verified PASS.
        item.mark(status, detail)
        item.executed = False
        self._receipts.pop(item_id, None)
        return self.item(item_id)  # type: ignore[return-value]

    def mark_executed(
        self, item_id: str, status: EvidenceStatus, detail: str = ""
    ) -> EvidenceItem:
        item = self.items.get(item_id)
        if item is None:
            raise KeyError(f"unknown evidence item: {item_id}")
        # Public mark_executed writes stored fields only. Overall PASS still
        # requires a receipt from execute().
        item.mark_executed(status, detail)
        self._receipts.pop(item_id, None)
        return self.item(item_id)  # type: ignore[return-value]

    def execute(self, item_id: str) -> EvidenceItem | None:
        """Run the item's mapped pytest node(s) and record the real result."""
        item = self.items.get(item_id)
        if item is None:
            return None
        nodes = tuple(item.mapped_nodes())
        if not item.test_module or not _test_exists(item.test_module):
            self._receipts[item_id] = _RunReceipt(
                status=EvidenceStatus.MISSING,
                executed=False,
                test_module=item.test_module,
                test_nodes=nodes,
                nonce=uuid.uuid4().hex,
                timestamp=time.time(),
                detail="test module missing or not a file",
            )
            item.status = EvidenceStatus.MISSING
            item.executed = False
            item.detail = "test module missing or not a file"
            return self.item(item_id)

        targets = (
            [f"{item.test_module}::{node}" for node in nodes]
            if nodes
            else [item.test_module]
        )
        command = [sys.executable, "-m", "pytest", *targets, "-q"]
        before = (_module_digest(item.test_module), _nodes_digest(list(nodes)))
        try:
            proc = subprocess.run(
                command,
                cwd=str(_REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=600,
                env=_pytest_env(),
                check=False,
            )
            returncode: int | None = proc.returncode
            output = (proc.stdout or "") + (proc.stderr or "")
        except (OSError, subprocess.TimeoutExpired) as exc:
            returncode = None
            output = f"failed to run pytest: {exc}"
        after = (_module_digest(item.test_module), _nodes_digest(list(nodes)))
        if before != after:
            receipt = _RunReceipt(
                status=EvidenceStatus.NOT_RUN,
                executed=False,
                test_module=item.test_module,
                test_nodes=nodes,
                returncode=returncode,
                command=command,
                nonce=uuid.uuid4().hex,
                timestamp=time.time(),
                module_sha256=after[0],
                node_sha256=after[1],
                detail="test module changed during execution",
            )
        else:
            # pytest exit 0 is required. Exit 5 (no tests collected) is FAIL.
            status = EvidenceStatus.PASS if returncode == 0 else EvidenceStatus.FAIL
            detail = (
                "pytest passed"
                if status == EvidenceStatus.PASS
                else (
                    output.strip().splitlines()[-1]
                    if output.strip()
                    else f"pytest exit {returncode}"
                )
            )
            receipt = _RunReceipt(
                status=status,
                executed=True,
                test_module=item.test_module,
                test_nodes=nodes,
                returncode=returncode,
                command=command,
                nonce=uuid.uuid4().hex,
                timestamp=time.time(),
                module_sha256=after[0],
                node_sha256=after[1],
                detail=detail,
            )
        self._receipts[item_id] = receipt
        item.status = receipt.status
        item.executed = receipt.executed
        item.detail = receipt.detail
        return self.item(item_id)

    def execute_all(self) -> QualityEvidence:
        for item_id in sorted(self.items):
            self.execute(item_id)
        return self

    def item(self, item_id: str) -> EvidenceItem | None:
        item = self.items.get(item_id)
        if item is None:
            return None
        status = self._resolve_status(item_id)
        resolved = EvidenceItem(
            item.id,
            item.name,
            status,
            self._resolved_detail(item_id),
            item.test_module,
            item.test_node,
            list(item.mapped_nodes()),
            item.evidence_path,
            self._resolved_executed(item_id),
        )
        resolved._owner = self
        return resolved

    def _current_receipt(self, item_id: str) -> _RunReceipt | None:
        item = self.items[item_id]
        receipt = self._receipts.get(item_id)
        if receipt is None or not receipt.matches(item):
            return None
        return receipt

    def _resolve_status(self, item_id: str) -> EvidenceStatus:
        item = self.items[item_id]
        if not item.test_module or not _test_exists(item.test_module):
            return EvidenceStatus.MISSING
        receipt = self._current_receipt(item_id)
        if receipt is not None:
            return receipt.status
        # Stored PASS / executed without a current receipt is never PASS.
        if item.status == EvidenceStatus.FAIL:
            return EvidenceStatus.FAIL
        if item.status == EvidenceStatus.MISSING:
            return EvidenceStatus.MISSING
        return EvidenceStatus.NOT_RUN

    def _resolved_executed(self, item_id: str) -> bool:
        receipt = self._current_receipt(item_id)
        return bool(receipt is not None and receipt.executed)

    def _resolved_detail(self, item_id: str) -> str:
        receipt = self._current_receipt(item_id)
        if receipt is not None and receipt.detail:
            return receipt.detail
        return self.items[item_id].detail

    def execution(self, item_id: str) -> dict[str, Any]:
        receipt = self._receipts.get(item_id)
        if receipt is None:
            return {
                "status": EvidenceStatus.NOT_RUN.value,
                "executed": False,
                "returncode": None,
                "command": [],
                "nonce": "",
                "timestamp": 0.0,
                "module_sha256": "",
                "node_sha256": "",
                "detail": "not executed",
            }
        return receipt.to_dict()

    def aggregate(self) -> dict[str, Any]:
        """Return backward-compatible aggregate plus per-item evidence.

        Shape:
          {
            "items": {id: {id,name,status,detail,test_module,test_node,
                           evidence_path,executed}},
            "summary": {"pass","fail","missing","not_run","total"},
            "overall": "PASS"|"FAIL",
            "green": <count of PASS>,
            "red": <count of non-PASS>,
            "total": <count>,
          }
        """
        per_item: dict[str, Any] = {}
        counts = {s.value: 0 for s in EvidenceStatus}
        for item_id in sorted(self.items):
            stored = self.items[item_id].to_dict()
            per_item[item_id] = stored
            counts[stored["status"]] += 1
        total = sum(counts.values())
        overall = "PASS" if total > 0 and counts["PASS"] == total else "FAIL"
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


def run_quality_evidence(
    path: str | Path,
    evidence: QualityEvidence | None = None,
) -> dict[str, Any]:
    """Execute every mapped A–F proof and write the evidence JSON."""
    ev = evidence if evidence is not None else QualityEvidence()
    ev.execute_all()
    item_ids = sorted(ev.items)
    payload = {
        "schema_version": 1,
        "repo_root": str(_REPO_ROOT),
        "generated_at": time.time(),
        "aggregate": ev.aggregate(),
        "items": {iid: ev.item(iid).to_dict() for iid in item_ids},  # type: ignore[union-attr]
        "execution": {iid: ev.execution(iid) for iid in item_ids},
    }
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run mapped A–F quality proofs and emit the evidence report."
    )
    parser.add_argument(
        "--out",
        default="results/tanjiro/af-evidence.json",
        help="Path of the JSON evidence report to write.",
    )
    args = parser.parse_args(argv)
    payload = run_quality_evidence(args.out)
    aggregate = payload["aggregate"]
    print(json.dumps(aggregate, indent=2, sort_keys=True))
    return 0 if aggregate.get("overall") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
