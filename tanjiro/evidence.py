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
item whose test module is missing (or is not a file) is MISSING (never PASS). An
item that was never executed stays NOT_RUN and counts as red for
backward-compatible scoring, so green + red always equals total. The overall
result is PASS only when every item has a valid, current receipt from a real
test run.

Public surface is read-only with respect to results: ``items`` returns resolved
copies and ``record()`` refuses PASS/FAIL, so a caller cannot fabricate an
overall PASS without actually running the mapped tests. ``execute()`` is the
only path that can produce a PASS/FAIL, and it records a receipt (return code,
command, nonce, and content hashes of the module/nodes). If the mapped files
change after execution the receipt is stale and the item reports NOT_RUN rather
than a stale PASS.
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

    def mark(self, status: EvidenceStatus, detail: str = "") -> EvidenceItem:
        self.status = status
        if detail:
            self.detail = detail
        return self

    def to_dict(self) -> dict[str, Any]:
        test_node = self.test_node or (self.test_nodes[0] if self.test_nodes else "")
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status.value,
            "detail": self.detail,
            "test_module": self.test_module,
            "test_node": test_node,
            "test_nodes": list(self.test_nodes),
            "evidence_path": self.evidence_path,
            "executed": self.executed,
        }


# Item id -> definition. Each maps to proving test nodes in the A-F guarantee
# suite so execution runs exactly the tests that prove the item. ``test_nodes``
# is canonical; ``test_node`` is kept as the first node for backwards compat.
_PROOF = "tests/tanjiro/test_l5_af_guarantees.py"
_ITEM_DEFS: dict[str, dict[str, Any]] = {
    "A": {
        "name": "Run-scoped workspace isolation",
        "test_module": _PROOF,
        "test_nodes": ["test_a_workspace_isolation_no_leak"],
    },
    "B": {
        "name": "Fetch-cache locking and recovery",
        "test_module": _PROOF,
        "test_nodes": [
            "test_b_cache_concurrent_one_winner_and_no_partial",
            "test_b_cache_interrupted_staging_recovered",
        ],
    },
    "C": {
        "name": "Run-scoped reports",
        "test_module": _PROOF,
        "test_nodes": ["test_c_reports_are_run_scoped_no_merge"],
    },
    "D": {
        "name": "Cleanup and retention",
        "test_module": _PROOF,
        "test_nodes": [
            "test_d_cleanup_preserves_protected_and_refuses_unowned",
            "test_d_recover_skips_unreadable_workspace",
        ],
    },
    "E": {
        "name": "Environment isolation",
        "test_module": _PROOF,
        "test_nodes": ["test_e_env_isolation_no_leak_and_overlay"],
    },
    "F": {
        "name": "Concurrent recipe execution",
        "test_module": _PROOF,
        "test_nodes": ["test_f_concurrent_execution_isolated_and_correct"],
    },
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
    """True only when the mapped module is a real file.

    Directories must never count as existing test modules: pytest could collect
    a directory and report success for unrelated tests, which would let a
    directory ``test_module`` masquerade as a passing proof.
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
    """Keep mapped pytest runs able to import csfarm and tanjiro."""
    env = os.environ.copy()
    extra = [str(_REPO_ROOT / "src"), str(_REPO_ROOT)]
    current = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([*extra, current] if current else extra)
    return env


def _nonce() -> str:
    return uuid.uuid4().hex


def _tail(text: str, limit: int = 2000) -> str:
    if not text:
        return ""
    return text[-limit:]


@dataclass
class _RunReceipt:
    status: EvidenceStatus
    executed: bool
    returncode: int | None = None
    command: list[str] = field(default_factory=list)
    nonce: str = ""
    timestamp: float = 0.0
    module_sha256: str = ""
    node_sha256: str = ""
    detail: str = ""
    output_tail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "executed": self.executed,
            "returncode": self.returncode,
            "command": list(self.command),
            "nonce": self.nonce,
            "timestamp": self.timestamp,
            "module_sha256": self.module_sha256,
            "node_sha256": self.node_sha256,
            "detail": self.detail,
            "output_tail": self.output_tail,
        }


@dataclass
class _Claim:
    status: EvidenceStatus
    detail: str = ""


@dataclass
class _Def:
    id: str
    name: str
    test_module: str
    test_nodes: tuple[str, ...]
    evidence_path: str | None = None

    @property
    def test_node(self) -> str:
        return self.test_nodes[0] if self.test_nodes else ""


class QualityEvidence:
    """Container for per-item quality evidence backed by real test receipts."""

    _DEF_FIELDS = {"name", "test_module", "test_nodes", "test_node", "evidence_path"}

    def __init__(self, items: dict[str, EvidenceItem] | None = None) -> None:
        self._defs: dict[str, _Def] = {}
        self._receipts: dict[str, _RunReceipt] = {}
        self._claims: dict[str, _Claim] = {}
        source = items if items is not None else {
            item_id: EvidenceItem(
                item_id,
                spec["name"],
                test_module=spec["test_module"],
                test_nodes=list(spec["test_nodes"]),
            )
            for item_id, spec in _ITEM_DEFS.items()
        }
        for item_id, item in source.items():
            nodes = list(item.test_nodes) if item.test_nodes else (
                [item.test_node] if item.test_node else []
            )
            self._defs[item_id] = _Def(
                id=item.id,
                name=item.name,
                test_module=item.test_module,
                test_nodes=tuple(nodes),
                evidence_path=item.evidence_path,
            )

    # -- read-only public view -------------------------------------------------
    @property
    def items(self) -> dict[str, EvidenceItem]:
        """Resolved copies of every item.

        Mutating the returned objects does not affect this container; use
        :meth:`configure` to change definitions and :meth:`execute` to obtain a
        real result.
        """
        return {item_id: self.item(item_id) for item_id in self._defs}

    def item(self, item_id: str) -> EvidenceItem | None:
        if item_id not in self._defs:
            return None
        return self._resolved(item_id)

    def _resolved(self, item_id: str) -> EvidenceItem:
        defn = self._defs[item_id]
        status = self._resolve_status(item_id)
        receipt = self._receipts.get(item_id)
        executed = bool(receipt is not None and receipt.executed)
        if receipt is not None and receipt.executed and status == receipt.status:
            detail = receipt.detail
        else:
            claim = self._claims.get(item_id)
            detail = claim.detail if claim is not None else ""
        return EvidenceItem(
            id=defn.id,
            name=defn.name,
            status=status,
            detail=detail,
            test_module=defn.test_module,
            test_node=defn.test_node,
            test_nodes=list(defn.test_nodes),
            evidence_path=defn.evidence_path,
            executed=executed,
        )

    def _resolve_status(self, item_id: str) -> EvidenceStatus:
        defn = self._defs[item_id]
        # A missing or non-file module can never be PASS; it is MISSING.
        if not _test_exists(defn.test_module):
            return EvidenceStatus.MISSING
        receipt = self._receipts.get(item_id)
        if receipt is not None:
            if not receipt.executed:
                return EvidenceStatus.NOT_RUN
            current_module = _module_digest(defn.test_module)
            current_nodes = _nodes_digest(list(defn.test_nodes))
            if current_module != receipt.module_sha256 or current_nodes != receipt.node_sha256:
                # Files changed after the run: the old PASS/FAIL is stale.
                return EvidenceStatus.NOT_RUN
            return receipt.status
        # A MISSING claim is only honest when the module is actually absent (the
        # check above already returns MISSING in that case). For an existing
        # module that was never executed, the honest status is NOT_RUN; a claim
        # must never fabricate a result.
        return EvidenceStatus.NOT_RUN

    # -- configuration --------------------------------------------------------
    def configure(self, item_id: str, **fields: Any) -> EvidenceItem:
        """Update an item definition (test module/nodes/name/evidence path).

        Configuration invalidates any prior receipt for the item, so changing a
        test cannot leave a stale PASS behind.
        """
        if item_id not in self._defs:
            raise KeyError(f"unknown evidence item: {item_id}")
        unknown = set(fields) - self._DEF_FIELDS
        if unknown:
            raise TypeError(f"unknown configure fields: {sorted(unknown)}")
        defn = self._defs[item_id]
        if "name" in fields:
            defn.name = str(fields["name"])
        if "test_module" in fields:
            defn.test_module = str(fields["test_module"])
        if "test_nodes" in fields:
            defn.test_nodes = tuple(str(n) for n in fields["test_nodes"])
        if "test_node" in fields:
            node = str(fields["test_node"])
            if "test_nodes" not in fields:
                defn.test_nodes = (node,) if node else ()
        if "evidence_path" in fields:
            defn.evidence_path = fields["evidence_path"]
        # Old receipts and claims no longer describe the current definition.
        self._receipts.pop(item_id, None)
        self._claims.pop(item_id, None)
        return self.item(item_id)  # type: ignore[return-value]

    # -- execution ------------------------------------------------------------
    def record(
        self, item_id: str, status: EvidenceStatus, detail: str = ""
    ) -> EvidenceItem:
        if item_id not in self._defs:
            raise KeyError(f"unknown evidence item: {item_id}")
        # A bare record is a claim, not evidence: only NOT_RUN or MISSING may be
        # recorded directly. PASS and FAIL can only come from execute(), which
        # actually runs the mapped tests. This prevents a caller from marking all
        # items PASS without running any tests (the false-PASS hole).
        if status in (EvidenceStatus.PASS, EvidenceStatus.FAIL):
            raise ValueError(
                f"record() cannot set {status.value}; use execute() to run the "
                f"mapped test and record its real result"
            )
        self._claims[item_id] = _Claim(status, detail)
        return self.item(item_id)  # type: ignore[return-value]

    def execute(self, item_id: str) -> EvidenceItem:
        """Run the item's mapped tests and record the real result.

        Only an executed, current receipt can contribute a PASS/FAIL to the
        aggregate. No runner is injectable and no caller-supplied status is
        accepted, so a PASS always corresponds to a real pytest invocation that
        exited 0 against the current files.
        """
        if item_id not in self._defs:
            raise KeyError(f"unknown evidence item: {item_id}")
        defn = self._defs[item_id]
        if not _test_exists(defn.test_module):
            receipt = _RunReceipt(
                status=EvidenceStatus.MISSING,
                executed=False,
                nonce=_nonce(),
                timestamp=time.time(),
                detail="test module missing or not a file",
            )
            self._receipts[item_id] = receipt
            return self.item(item_id)  # type: ignore[return-value]

        nodes = list(defn.test_nodes) or ([defn.test_node] if defn.test_node else [])
        targets = [f"{defn.test_module}::{n}" for n in nodes] if nodes else [defn.test_module]
        command = [sys.executable, "-m", "pytest", *targets, "-q"]
        before = (_module_digest(defn.test_module), _nodes_digest(list(defn.test_nodes)))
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
        after = (_module_digest(defn.test_module), _nodes_digest(list(defn.test_nodes)))
        if before != after:
            # The test tree changed while it was being executed: the result does
            # not describe a stable run, so it is NOT_RUN, not PASS/FAIL.
            receipt = _RunReceipt(
                status=EvidenceStatus.NOT_RUN,
                executed=False,
                returncode=returncode,
                command=command,
                nonce=_nonce(),
                timestamp=time.time(),
                module_sha256=after[0],
                node_sha256=after[1],
                detail="test module changed during execution",
                output_tail=_tail(output),
            )
        else:
            status = EvidenceStatus.PASS if returncode == 0 else EvidenceStatus.FAIL
            detail = (
                "passed"
                if status == EvidenceStatus.PASS
                else (output.strip().splitlines()[-1] if output.strip() else f"pytest exit {returncode}")
            )
            receipt = _RunReceipt(
                status=status,
                executed=True,
                returncode=returncode,
                command=command,
                nonce=_nonce(),
                timestamp=time.time(),
                module_sha256=after[0],
                node_sha256=after[1],
                detail=detail,
                output_tail=_tail(output),
            )
        self._receipts[item_id] = receipt
        return self.item(item_id)  # type: ignore[return-value]

    def execute_all(self) -> QualityEvidence:
        for item_id in list(self._defs):
            self.execute(item_id)
        return self

    def execution(self, item_id: str) -> dict[str, Any]:
        """Return the raw receipt for an item (or a NOT_RUN placeholder)."""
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
                "output_tail": "",
            }
        return receipt.to_dict()

    # -- aggregate ------------------------------------------------------------
    def aggregate(self) -> dict[str, Any]:
        """Return backward-compatible aggregate plus per-item evidence.

        Shape:
          {
            "items": {id: {id,name,status,detail,test_module,test_node,
                           test_nodes,evidence_path,executed}},
            "summary": {"pass","fail","missing","not_run","total"},
            "overall": "PASS"|"FAIL",
            "green": <count of PASS>,   # backward-compatible
            "red": <count of non-PASS>,  # FAIL + NOT_RUN + MISSING
            "total": <count>,
          }

        Overall is PASS only when every item has a valid, current receipt and
        that receipt is PASS. ``items`` entries are built from the same resolved
        objects returned by :meth:`item`, so ``item(iid).to_dict()`` always
        equals ``aggregate()["items"][iid]``.
        """
        per_item: dict[str, Any] = {}
        counts = {s.value: 0 for s in EvidenceStatus}
        for item_id in self._defs:
            entry = self.item(item_id).to_dict()  # type: ignore[union-attr]
            per_item[item_id] = entry
            counts[entry["status"]] += 1
        total = sum(counts.values())
        # Overall is PASS only when every item was executed and passed.
        overall = "PASS" if total > 0 and counts["PASS"] == total else "FAIL"
        # Backward-compatible scoring: anything that is not a confirmed PASS is
        # red, so green + red always equals total and never-run checks are never
        # hidden.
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
    """Execute every item for real and write the A–F evidence JSON.

    This is the emitter used by real runs: it performs the mapped pytest runs
    (no injected runner), writes per-item receipts, and returns the aggregate.
    """
    ev = evidence if evidence is not None else QualityEvidence()
    ev.execute_all()
    item_ids = sorted(ev._defs)  # noqa: SLF001 - internal accessor for emission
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
    """Run mapped A–F proofs and write the executed evidence report."""
    parser = argparse.ArgumentParser(
        description="Run mapped A–F quality proofs and emit the evidence report."
    )
    parser.add_argument(
        "--out",
        required=True,
        help="Path of the JSON evidence report to write.",
    )
    args = parser.parse_args(argv)
    payload = run_quality_evidence(args.out)
    aggregate = payload["aggregate"]
    print(json.dumps(aggregate, indent=2, sort_keys=True))
    return 0 if aggregate.get("overall") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())