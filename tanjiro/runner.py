import contextlib
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

DEFAULT_EVIDENCE_PATH = "results/tanjiro/af-evidence.json"


def emit_quality_evidence(path: str | Path | None = None) -> dict[str, Any]:
    """Run mapped A–F proofs and write the executed evidence report.

    This is the runner emit path: it performs the real pytest proofs and
    writes the JSON report, rather than returning an unexecuted claim.
    """
    from tanjiro.evidence import run_quality_evidence

    return run_quality_evidence(path or DEFAULT_EVIDENCE_PATH)


def _decode(value):
    """Normalize bytes/None to str."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _truncate(text, max_output):
    """Return (truncated_text, was_truncated)."""
    if max_output is None or max_output <= 0:
        return text, False
    if len(text) <= max_output:
        return text, False
    return text[:max_output] + "\n... [truncated]", True


def run_cli(args, cwd=None, timeout=30, *, max_output=10000, log_path=None,
            env=None, isolated=False):
    """Run a command and capture its result.

    Args:
        args: Command and arguments as a list of strings.
        cwd: Working directory for the command. Defaults to None (inherit caller's cwd).
        timeout: Maximum seconds to wait before terminating. Defaults to 30.
        max_output: Bound in-memory stdout/stderr per stream (chars). Defaults
            to 10000. Complete output is still written to ``log_path`` if given.
        log_path: If set, append complete stdout/stderr to this persistent log.
        env: Optional environment. If None (default), the child inherits
            os.environ. If a dict and isolated=False (default), env is overlaid
            on top of os.environ: keys in env override matching parent keys,
            while unrelated parent variables remain present (explicit overlay).
            If a dict and isolated=True, env replaces os.environ entirely: the
            child receives exactly the provided mapping and no unrelated parent
            environment values leak through (true isolation).
        isolated: When True and env is a mapping, the child environment is
            exactly env with no inheritance from os.environ. Defaults to False,
            in which case env overlays the parent environment.
    """
    start = time.time()
    proc = None
    raw_stdout = ""
    raw_stderr = ""
    status = "failed"
    error_msg = ""
    try:
        if env is None:
            resolved_env = None
        elif isolated:
            # True isolation: replace the environment, no parent inheritance.
            resolved_env = dict(env)
        else:
            # Explicit overlay: start from the parent environment, then apply
            # the supplied mapping on top.
            resolved_env = {**os.environ, **env}
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
            env=resolved_env,
            start_new_session=True,
        )
        try:
            raw_stdout, raw_stderr = proc.communicate(timeout=timeout)
            status = "ok" if proc.returncode == 0 else "failed"
        except subprocess.TimeoutExpired as exc:
            # TimeoutExpired.stdout/stderr are always bytes (even with
            # text=True), so normalize to str.
            raw_stdout = _decode(exc.stdout)
            raw_stderr = _decode(exc.stderr)
            # Graceful termination: SIGTERM to the whole process group.
            with contextlib.suppress(ProcessLookupError, OSError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                # Force termination: SIGKILL to the process group.
                with contextlib.suppress(ProcessLookupError, OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(Exception):
                    proc.communicate()
            status = "timeout"
        except Exception:
            # Unexpected error — kill the tree and reap.
            with contextlib.suppress(ProcessLookupError, OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(Exception):
                proc.communicate()
            status = "failed"
    except (FileNotFoundError, OSError, ValueError) as exc:
        # Missing executable or invalid working directory.
        proc = None
        status = "failed"
        error_msg = str(exc)

    duration = time.time() - start

    # Preserve diagnostic evidence for process-start failures.
    if proc is None and error_msg:
        raw_stderr = error_msg

    # Truncate for in-memory return.
    stdout, stdout_truncated = _truncate(raw_stdout, max_output)
    stderr, stderr_truncated = _truncate(raw_stderr, max_output)

    # Write complete output to persistent log if requested.
    resolved_log_path = None
    if log_path is not None:
        resolved_log_path = Path(log_path)
        resolved_log_path.parent.mkdir(parents=True, exist_ok=True)
        exit_code_for_log = None if proc is None or status == "timeout" else proc.returncode
        with resolved_log_path.open("a", encoding="utf-8") as fh:
            fh.write(
                f"$ {' '.join(args)}\n"
                f"cwd={cwd}\n"
                f"exit={exit_code_for_log}\n"
                f"duration={round(duration, 3)}s\n"
                f"truncated_stdout={stdout_truncated}\n"
                f"truncated_stderr={stderr_truncated}\n\n"
                f"--- stdout ---\n{raw_stdout}\n--- stderr ---\n{raw_stderr}\n\n"
            )

    return {
        "args": args,
        "exit_code": None if proc is None or status == "timeout" else proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "duration_sec": round(duration, 3),
        "status": status,
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
        "truncated": stdout_truncated or stderr_truncated,
        "log_path": str(resolved_log_path) if resolved_log_path is not None else None,
    }
