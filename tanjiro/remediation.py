"""L5 end-to-end remediation verification for Tanjiro Phase 3.

Proves that Tanjiro can apply a candidate fix in an isolated workspace and
verify that the original failure is resolved, without touching the original
source.

Flow:
  1. Create a deliberately failing fixture.
  2. Record the before-validation result (expect failure).
  3. Copy the fixture into an isolated, owned workspace.
  4. Apply the candidate patch to the workspace copy only.
  5. Re-run the full validation command on the patched copy (expect success).
  6. Run a stricter regression check on the patched copy.
  7. Preserve the original source and before/after evidence.
  8. Record before-and-after results to a durable JSON evidence file.
  9. Reject an unsuccessful remediation.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from tanjiro.cost import CostTracker
from tanjiro.evidence import QualityEvidence
from tanjiro.runner import run_cli
from tanjiro.workspaces import OWNER_FILE, workspace

EVIDENCE_DIR = "evidence"
CMD_TIMEOUT = 120
REGRESSION_TIMEOUT = 120


class RemediationStatus(StrEnum):
    PENDING = "PENDING"
    APPLIED = "APPLIED"
    RESOLVED = "RESOLVED"  # original failure resolved after patch
    REGRESSION = "REGRESSION"  # target fixed but an unrelated check regressed
    REJECTED = "REJECTED"  # patch did not resolve the failure
    ERROR = "ERROR"  # remediation process errored


@dataclass
class RemediationResult:
    remediation_id: str
    fixture_path: str
    workspace_path: str | None
    patch_path: str | None
    before: dict[str, Any]
    after: dict[str, Any]
    regression: dict[str, Any] | None
    status: RemediationStatus
    evidence_path: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "remediation_id": self.remediation_id,
            "fixture_path": self.fixture_path,
            "workspace_path": self.workspace_path,
            "patch_path": self.patch_path,
            "before": self.before,
            "after": self.after,
            "regression": self.regression,
            "status": self.status.value,
            "evidence_path": self.evidence_path,
            "detail": self.detail,
        }


def create_fixture(root: Path | None = None, name: str = "remediation-fixture") -> Path:
    """Create a deliberately failing C fixture.

    The fixture references an undefined symbol so that compiling it fails.
    This represents the "original failure" to be remediated.
    """
    root = Path(root or tempfile.mkdtemp(prefix="tanjiro-fixture-"))
    root.mkdir(parents=True, exist_ok=True)
    fixture = root / f"{name}.c"
    fixture.write_text(
        "#include <stdio.h>\n"
        "int main(void) {\n"
        "    /* Deliberately undefined symbol: this fails to compile. */\n"
        "    return undefined_symbol();\n"
        "}\n",
        encoding="utf-8",
    )
    return fixture


def _default_patch_text(source_name: str) -> str:
    """Unified diff that defines the symbol used by the standard fixture."""
    return (
        f"--- a/{source_name}\n"
        f"+++ b/{source_name}\n"
        "@@ -1,5 +1,6 @@\n"
        " #include <stdio.h>\n"
        "+int undefined_symbol(void) { return 0; }\n"
        " int main(void) {\n"
        "     /* Deliberately undefined symbol: this fails to compile. */\n"
        "     return undefined_symbol();\n"
        " }\n"
    )


def candidate_patch(
    root: Path | None = None,
    name: str = "remediation-fix",
    source_name: str = "remediation-fixture.c",
) -> Path:
    """Produce a candidate patch (unified diff) that defines the missing symbol."""
    root = Path(root or tempfile.mkdtemp(prefix="tanjiro-patch-"))
    root.mkdir(parents=True, exist_ok=True)
    patch = root / f"{name}.diff"
    patch.write_text(_default_patch_text(source_name), encoding="utf-8")
    return patch


def _compiler() -> str | None:
    return shutil.which("clang") or shutil.which("gcc") or shutil.which("cc")


def _validate_command(fixture_dir: Path, source_name: str) -> list[str]:
    """The actual validation command: compile the fixture source."""
    cc = _compiler()
    if not cc:
        return [str(fixture_dir / source_name)]  # will fail gracefully if no cc
    out = fixture_dir / f"{source_name}.out"
    return [cc, "-O2", "-o", str(out), str(fixture_dir / source_name)]


def _succeeded(result: dict[str, Any]) -> bool:
    return result.get("status") == "ok" and result.get("exit_code") == 0


def _references_fixture(cmd: list[str], fixture: Path) -> bool:
    """Whether the command takes the fixture as its own source argument."""
    return any(arg in (str(fixture), fixture.name) for arg in cmd)


def _replace_source(cmd: list[str], old: Path, new: Path) -> list[str]:
    """Point a validation command at the patched copy instead of the original."""
    old_str, new_str = str(old), str(new)
    replaced: list[str] = []
    for arg in cmd:
        if arg == old_str:
            replaced.append(new_str)
        elif arg == old.name:
            replaced.append(new.name)
        else:
            replaced.append(arg)
    return replaced


def _after_command(
    base_cmd: list[str],
    fixture: Path,
    ws_copy: Path,
    ws: Path,
    source_name: str,
    custom: bool,
) -> list[str]:
    if custom:
        return _replace_source(base_cmd, fixture, ws_copy)
    return _validate_command(ws, source_name)


def _regression_command(ws: Path, source_name: str) -> list[str] | None:
    """A stricter check of the patched copy: warnings are errors.

    This is the real regression gate. A patch must not merely make the base
    validation pass; it must also keep the source warning-free under
    -Wall -Werror, so a patch that introduces new warnings cannot be reported
    as RESOLVED.
    """
    cc = _compiler()
    if not cc:
        return None
    out = ws / f"{source_name}.regression.out"
    return [cc, "-O2", "-Wall", "-Werror", "-o", str(out), str(ws / source_name)]


def _regression_payload(
    run: dict[str, Any], ws_copy: Path, source_name: str
) -> dict[str, Any]:
    return {
        "passed": _succeeded(run),
        "status": run.get("status"),
        "exit_code": run.get("exit_code"),
        "command": run.get("args"),
        "source_name": source_name,
        "workspace_copy": str(ws_copy),
        "stdout": run.get("stdout", ""),
        "stderr": run.get("stderr", ""),
    }


def _is_owned_workspace(path: Path) -> bool:
    """True if path carries matching Tanjiro workspace ownership metadata."""
    workspace_dir = Path(path)
    try:
        meta = json.loads((workspace_dir / OWNER_FILE).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(meta, dict):
        return False
    recorded = meta.get("path")
    if not isinstance(recorded, str):
        return False
    try:
        return Path(recorded) == workspace_dir.resolve()
    except OSError:
        return False


def apply_patch_to_workspace(workspace_dir: Path, patch_path: Path) -> bool:
    """Apply a unified-diff patch to an owned Tanjiro workspace.

    Refuses directories that are not owned workspaces (no matching owner
    metadata), so the original source tree can never be patched indirectly.
    Returns True if the patch applied cleanly, False otherwise. The original
    fixture is never modified.
    """
    workspace_dir = Path(workspace_dir)
    if not _is_owned_workspace(workspace_dir):
        return False
    patch_path = Path(patch_path)
    if not patch_path.exists():
        return False
    proc = run_cli(
        ["patch", "-p1", "--no-backup-if-mismatch", "-i", str(patch_path)],
        cwd=workspace_dir,
        timeout=60,
    )
    return proc["status"] == "ok" and proc.get("exit_code") == 0


class RemediationSession:
    """Run one end-to-end remediation verification."""

    def __init__(
        self,
        evidence: QualityEvidence | None = None,
        cost_path: Path | None = None,
    ) -> None:
        # Kept for API compatibility. Remediation evidence is persisted as a
        # JSON file under the retained workspace; the A-F gate's F item covers
        # concurrent execution, so it is deliberately not used here.
        self.evidence = evidence or QualityEvidence()
        self.cost_path = Path(cost_path) if cost_path is not None else None

    def run(
        self,
        fixture: Path | None = None,
        patch: Path | None = None,
        validate_cmd: list[str] | None = None,
    ) -> RemediationResult:
        """Execute the full remediation lifecycle.

        Args:
            fixture: Path to the deliberately failing fixture source. Created
                if not provided.
            patch: Path to the candidate unified-diff patch. Created if not
                provided.
            validate_cmd: The validation command (e.g. compiler invocation).
                It must take the fixture source as its own argument and is
                re-run unchanged (same flags) against the patched copy.
                Defaults to compiling the fixture source.

        Returns:
            A RemediationResult recording before/after and the final status.
            The workspace and its evidence JSON are retained for audit.
        """
        remediation_id = uuid.uuid4().hex[:12]
        started = time.time()
        step_runs: list[tuple[str, dict[str, Any]]] = []

        # --- 1. Create / locate the deliberately failing fixture ---
        fixture = Path(fixture or create_fixture()).resolve()
        source_name = fixture.name
        fixture_dir = fixture.parent

        # --- 2. Record the before-validation result (expect failure) ---
        custom = validate_cmd is not None
        base_cmd = (
            list(validate_cmd)
            if custom
            else _validate_command(fixture_dir, source_name)
        )
        before = run_cli(base_cmd, cwd=fixture_dir, timeout=CMD_TIMEOUT)
        step_runs.append(("before", before))
        before_ok = _succeeded(before)

        workspace_path: Path | None = None
        patch_path: Path | None = None
        after: dict[str, Any] = {
            "status": "not_run",
            "exit_code": None,
            "stdout": "",
            "stderr": "",
        }
        regression: dict[str, Any] | None = None
        detail = ""
        status = RemediationStatus.REJECTED
        owner_meta: str | None = None

        try:
            with workspace(prefix="tanjiro-remediation-") as ws:
                workspace_path = Path(ws).resolve()
                owner_meta = (ws / OWNER_FILE).read_text(encoding="utf-8")
                ws_copy = ws / source_name
                try:
                    # --- 3. Copy fixture into an isolated workspace (never touch original) ---
                    shutil.copy2(fixture, ws_copy)

                    # --- 4. Apply the candidate patch to the workspace copy only ---
                    patch_path = Path(
                        patch or candidate_patch(fixture_dir, source_name=source_name)
                    ).resolve()

                    if before_ok:
                        status = RemediationStatus.REJECTED
                        detail = (
                            "fixture passed before remediation; nothing to remediate"
                        )
                    elif custom and not _references_fixture(base_cmd, fixture):
                        status = RemediationStatus.ERROR
                        detail = "validate_cmd does not reference the fixture; cannot verify an isolated copy"
                    else:
                        try:
                            applied = apply_patch_to_workspace(ws, patch_path)
                        except Exception as exc:  # noqa: BLE001
                            applied = False
                            status = RemediationStatus.ERROR
                            detail = f"failed to apply patch: {exc}"

                        if not applied and not detail:
                            status = RemediationStatus.REJECTED
                            detail = "candidate patch did not apply cleanly to workspace copy"
                        elif applied:
                            status = RemediationStatus.APPLIED

                            # --- 5. Re-run the full validation on the patched copy ---
                            after_cmd = _after_command(
                                base_cmd, fixture, ws_copy, ws, source_name, custom
                            )
                            after = run_cli(after_cmd, cwd=ws, timeout=CMD_TIMEOUT)
                            step_runs.append(("after", after))
                            after_ok = _succeeded(after)

                            # --- 6. Stricter regression check on the patched copy ---
                            regression_cmd = _regression_command(ws, source_name)
                            if regression_cmd is None:
                                regression = {
                                    "passed": False,
                                    "status": "failed",
                                    "exit_code": None,
                                    "command": None,
                                    "source_name": source_name,
                                    "stderr": "no C compiler available for the regression check",
                                }
                            else:
                                regression_run = run_cli(
                                    regression_cmd, cwd=ws, timeout=REGRESSION_TIMEOUT
                                )
                                step_runs.append(("regression", regression_run))
                                regression = _regression_payload(
                                    regression_run, ws_copy, source_name
                                )

                            if not after_ok:
                                status = RemediationStatus.REJECTED
                                detail = "patched workspace copy still fails validation"
                            elif not regression.get("passed"):
                                status = RemediationStatus.REGRESSION
                                detail = (
                                    "target fixed but unrelated regression detected"
                                )
                            else:
                                status = RemediationStatus.RESOLVED
                                detail = "original failure resolved with no unrelated regression"
                except Exception as exc:  # noqa: BLE001
                    status = RemediationStatus.ERROR
                    detail = f"remediation errored: {exc}"

                result = RemediationResult(
                    remediation_id=remediation_id,
                    fixture_path=str(fixture),
                    workspace_path=str(workspace_path),
                    patch_path=str(patch_path) if patch_path else None,
                    before=before,
                    after=after,
                    regression=regression,
                    status=status,
                    detail=detail,
                )
                # --- 7./8. Persist evidence and the original/patched sources ---
                self._record_evidence(result, ws)
                self._record_cost(result, ws, started, step_runs)
        except Exception as exc:  # noqa: BLE001
            result = RemediationResult(
                remediation_id=remediation_id,
                fixture_path=str(fixture),
                workspace_path=str(workspace_path) if workspace_path else None,
                patch_path=str(patch_path) if patch_path else None,
                before=before,
                after=after,
                regression=regression,
                status=RemediationStatus.ERROR,
                detail=f"remediation errored: {exc}",
            )
            if self.cost_path is not None or (
                workspace_path is not None and Path(workspace_path).exists()
            ):
                self._record_cost(
                    result,
                    Path(workspace_path) if workspace_path is not None else None,
                    started,
                    step_runs,
                )

        # The workspace context manager discards non-protected contents and the
        # owner file. Remediation retains the workspace for audit, so restore
        # the original ownership metadata; the protected evidence/ subtree was
        # preserved and the retained workspace stays recoverable.
        if (
            owner_meta is not None
            and workspace_path is not None
            and workspace_path.exists()
        ):
            with contextlib.suppress(OSError):
                (workspace_path / OWNER_FILE).write_text(owner_meta, encoding="utf-8")

        return result

    def _record_evidence(self, result: RemediationResult, ws: Path) -> Path:
        """Persist before/after evidence and the original/patched sources.

        Written under the workspace's protected ``evidence/`` directory so the
        workspace context manager preserves it. The workspace is retained after
        the run (ownership re-asserted below), so ``result.evidence_path`` and
        ``result.workspace_path`` remain valid for audit and debugging.
        """
        evidence_dir = ws / EVIDENCE_DIR
        original_dir = evidence_dir / "original"
        patched_dir = evidence_dir / "patched"
        original_dir.mkdir(parents=True, exist_ok=True)
        patched_dir.mkdir(parents=True, exist_ok=True)

        original = Path(result.fixture_path)
        if original.exists():
            shutil.copy2(original, original_dir / original.name)
        ws_copy = ws / original.name
        if ws_copy.exists():
            shutil.copy2(ws_copy, patched_dir / ws_copy.name)

        evidence_path = evidence_dir / f"{result.remediation_id}.json"
        result.evidence_path = str(evidence_path)
        evidence_path.write_text(
            json.dumps(result.to_dict(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return evidence_path

    def _cost_tracker(self, ws: Path | None) -> CostTracker | None:
        if self.cost_path is not None:
            return CostTracker(self.cost_path)
        if ws is None:
            return None
        evidence_dir = ws / EVIDENCE_DIR
        evidence_dir.mkdir(parents=True, exist_ok=True)
        return CostTracker(evidence_dir / "cost.json")

    def _record_cost(
        self,
        result: RemediationResult,
        ws: Path | None,
        started: float,
        step_runs: list[tuple[str, dict[str, Any]]],
    ) -> None:
        """Persist measured duration, retries, status, and latency for this run."""
        tracker = self._cost_tracker(ws)
        if tracker is None:
            return
        item_id = Path(result.fixture_path).name
        prior = len(tracker.by_item(item_id))
        retries = prior
        for step, run in step_runs:
            tracker.record_cli_result(
                result.remediation_id,
                f"{item_id}:{step}",
                run,
                retries=0,
                detail=step,
            )
        duration_sec = round(time.time() - started, 3)
        measured = sum(float(run.get("duration_sec") or 0.0) for _, run in step_runs)
        if measured > 0:
            duration_sec = round(measured, 3)
        succeeded = (
            result.status == RemediationStatus.RESOLVED
            and _succeeded(result.after)
            and bool(result.regression and result.regression.get("passed"))
        )
        tracker.record_verified(
            result.remediation_id,
            item_id,
            succeeded=succeeded,
            duration_sec=duration_sec,
            retries=retries,
            detail=result.status.value,
            status="failed" if not succeeded else "ok",
        )
