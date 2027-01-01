import json
import os
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path

OWNER_FILE = ".tanjiro-owner.json"
PROTECTED_NAMES = {"cache", "evidence", "shared"}


def _temp_root() -> Path:
    return Path(tempfile.gettempdir()).resolve()


def _is_within_temp_root(path: Path) -> bool:
    resolved = path.resolve()
    root = _temp_root()
    try:
        resolved.relative_to(root)
    except ValueError:
        return False
    return True


def _write_owner(path: Path) -> dict:
    meta = {
        "id": uuid.uuid4().hex,
        "prefix": path.name.split("-", 1)[0] + "-" if "-" in path.name else "tanjiro-",
        "pid": os.getpid(),
        "created_at": time.time(),
        "path": str(path.resolve()),
    }
    (path / OWNER_FILE).write_text(json.dumps(meta), encoding="utf-8")
    return meta


def _read_owner(path: Path):
    owner_path = path / OWNER_FILE
    try:
        if not owner_path.exists():
            return None
        return json.loads(owner_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, PermissionError):
        return None


def _remove_protected_aware(path: Path) -> None:
    """Remove owned workspace contents, preserving protected subdirs.

    Protected (cache/evidence/shared) subdirectories are left on disk so
    shared artifacts are never destroyed. Owned contents are removed and the
    workspace directory itself is removed when empty. Raises on failure —
    cleanup errors are never silently ignored.
    """
    if not _is_within_temp_root(path):
        raise ValueError(f"refusing to delete path outside temp boundary: {path}")
    if _read_owner(path) is None:
        raise ValueError(f"refusing to delete unowned workspace: {path}")

    # Keep the owner marker until the rest of the tree has been handled.
    # Recovery skips a workspace on PermissionError; deleting the marker first
    # would leave an unowned remnant that later cleanup refuses.
    owner_path = path / OWNER_FILE
    for child in path.iterdir():
        if child.name == OWNER_FILE:
            continue
        if child.is_dir() and child.name in PROTECTED_NAMES:
            continue  # protect shared caches/evidence directories
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()

    if owner_path.exists():
        owner_path.unlink()

    with suppress(OSError):
        # Non-empty because protected subdirs remain; leave them in place.
        path.rmdir()


@contextmanager
def workspace(prefix="tanjiro-"):
    if not prefix.endswith("-"):
        prefix = prefix + "-"
    d = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        _write_owner(d)
        yield d
    finally:
        if d.exists():
            _remove_protected_aware(d)


def cleanup_workspace(path) -> bool:
    """Explicitly clean an owned workspace. Returns True if removed."""
    p = Path(path)
    if not p.exists():
        return False
    _remove_protected_aware(p)
    return True


def recover_stale_workspaces(
    max_age_seconds=3600, root=None
) -> list:
    """Remove owned workspaces older than max_age_seconds. Returns removed paths.

    ``root`` defaults to the system temp root. Callers with an isolated workspace
    root should pass it so recovery cannot touch unrelated directories (e.g.
    /tmp) when the test or caller supplies its own tree.
    """
    removed = []
    base = Path(root).resolve() if root is not None else _temp_root()
    now = time.time()
    try:
        children = list(base.iterdir())
    except PermissionError:
        return removed
    for child in children:
        try:
            if not child.is_dir():
                continue
            meta = _read_owner(child)
            if meta is None:
                continue
            if now - meta.get("created_at", now) < max_age_seconds:
                continue
            try:
                _remove_protected_aware(child)
                removed.append(str(child))
            except PermissionError:
                # An unreadable workspace (e.g. an unreadable subdirectory)
                # must not fail the whole recovery; skip it and keep going.
                continue
            except (OSError, ValueError):
                # Do not silently ignore other cleanup failures.
                raise
        except PermissionError:
            # Guard against PermissionError from is_dir/_read_owner on Linux.
            continue
    return removed
