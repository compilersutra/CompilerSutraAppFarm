import json, subprocess, tempfile, time
from pathlib import Path

def run_cli(args, cwd=None, timeout=30):
    start=time.time()
    try:
        proc=subprocess.run(args, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        status="ok" if proc.returncode==0 else "failed"
    except FileNotFoundError:
        proc=None; status="failed"
    except subprocess.TimeoutExpired:
        proc=None; status="timeout"
    duration=time.time()-start
    return {
        "args": args,
        "exit_code": None if proc is None else proc.returncode,
        "stdout": "" if proc is None else proc.stdout,
        "stderr": "" if proc is None else proc.stderr,
        "duration_sec": round(duration,3),
        "status": status,
    }
