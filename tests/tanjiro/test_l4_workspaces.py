import json
import os
import pathlib
import shutil
import sys
import tempfile
import time

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.workspaces import (
    OWNER_FILE,
    cleanup_workspace,
    recover_stale_workspaces,
    workspace,
)


def test_cleanup_on_success(tmp_path):
    """Workspace is removed when the body completes normally."""
    with workspace() as d:
        assert d.exists()
        (d / "owned_file.txt").write_text("owned")
    assert not d.exists()


def test_cleanup_on_failure(tmp_path):
    """Workspace is still removed when the body raises (cleanup-on-failure)."""
    try:
        with workspace() as d:
            (d / "owned_file.txt").write_text("owned")
            raise RuntimeError("controlled body failure")
    except RuntimeError:
        pass
    assert not d.exists()


def test_double_cleanup_returns_false():
    """Calling cleanup_workspace twice returns False the second time."""
    mgr = workspace()
    d = mgr.__enter__()
    try:
        assert cleanup_workspace(d) is True  # first explicit cleanup
    finally:
        mgr.__exit__(None, None, None)  # contextmanager skips already-gone dir
    assert cleanup_workspace(d) is False  # second call: already gone
    assert not d.exists()


def test_cleanup_refuses_outside_boundary():
    """Refuse to delete a path outside the temp root boundary."""
    outside = pathlib.Path("/")
    try:
        cleanup_workspace(outside)
    except ValueError:
        pass
    else:
        raise AssertionError("cleanup outside boundary should be refused")


def test_cleanup_refuses_unowned_directory(tmp_path):
    """Refuse to delete an in-boundary directory with no owner metadata."""
    unowned = tmp_path / "unowned-tanjiro-dir"
    unowned.mkdir()
    try:
        cleanup_workspace(unowned)
    except ValueError:
        pass
    else:
        raise AssertionError("cleanup of unowned directory should be refused")
    finally:
        shutil.rmtree(unowned, ignore_errors=True)


def test_cleanup_preserves_protected_subdirs(tmp_path):
    """Protected cache/evidence/shared subdirs are kept; owned content removed."""
    with workspace() as d:
        (d / "owned.txt").write_text("owned")
        (d / "cache" / "shared.bin").parent.mkdir(parents=True)
        (d / "cache" / "shared.bin").write_text("keep")
        (d / "evidence" / "log.txt").parent.mkdir(parents=True)
        (d / "evidence" / "log.txt").write_text("keep")
        (d / "shared" / "cfg.json").parent.mkdir(parents=True)
        (d / "shared" / "cfg.json").write_text("keep")
    # Workspace dir remains (non-empty due to protected subdirs)
    assert d.exists()
    # Owned content removed
    assert not (d / "owned.txt").exists()
    # Protected subdirs preserved
    assert (d / "cache" / "shared.bin").exists()
    assert (d / "evidence" / "log.txt").exists()
    assert (d / "shared" / "cfg.json").exists()


def test_custom_prefix_owned_and_cleaned(tmp_path):
    """A non-'tanjiro-' prefix still creates an owned, cleanable workspace."""
    with workspace(prefix="myapp-") as d:
        assert d.name.startswith("myapp-")
        (d / "owned.txt").write_text("owned")
    assert not d.exists()


def test_owner_metadata_written(tmp_path):
    """Owner file records id, pid, created_at, path."""
    with workspace():
        pass
    # Re-read the owner file before cleanup removes it; recreate to inspect.
    with workspace() as d2:
        owner = json.loads((d2 / OWNER_FILE).read_text(encoding="utf-8"))
    assert set(owner) >= {"id", "pid", "created_at", "path"}
    assert owner["pid"] == os.getpid()
    assert owner["path"] == str(d2.resolve())


def _make_owned_dir(created_at=None):
    """Create a temp dir with owner metadata, controllable created_at."""
    d = pathlib.Path(tempfile.mkdtemp(prefix="tanjiro-test-")).resolve()
    meta = {
        "id": "testid",
        "prefix": "tanjiro-",
        "pid": os.getpid(),
        "created_at": created_at if created_at is not None else time.time(),
        "path": str(d.resolve()),
    }
    (d / OWNER_FILE).write_text(json.dumps(meta), encoding="utf-8")
    return d


def test_recover_stale_workspaces_removes_old():
    """Stale owned workspaces older than max_age_seconds are removed."""
    fresh = _make_owned_dir()
    stale = _make_owned_dir(created_at=time.time() - 7200)  # 2 hours ago
    try:
        removed = recover_stale_workspaces(max_age_seconds=3600)
        assert str(stale) in removed
        assert not stale.exists()
        assert fresh.exists()
    finally:
        cleanup_workspace(fresh)


def test_recover_stale_workspaces_keeps_fresh():
    """Recent owned workspaces are not removed by recovery."""
    fresh = _make_owned_dir()
    try:
        removed = recover_stale_workspaces(max_age_seconds=3600)
        assert removed == []
        assert fresh.exists()
    finally:
        cleanup_workspace(fresh)


def test_recover_keeps_owner_when_unreadable_subdir_blocks_removal(tmp_path):
    """If recovery cannot finish, the workspace must stay owned.

    A 0o000 subdirectory can make removal raise PermissionError after other
    contents, including a first-listed owner file, would otherwise already
    have been deleted. The owner marker must remain so a later cleanup can
    still recognize the workspace as owned.
    """
    stale = tmp_path / "stale-unreadable"
    stale.mkdir()
    meta = {
        "id": "testid",
        "prefix": "tanjiro-",
        "pid": os.getpid(),
        "created_at": 0,
        "path": str(stale.resolve()),
    }
    (stale / OWNER_FILE).write_text(json.dumps(meta), encoding="utf-8")
    locked = stale / "locked"
    locked.mkdir()
    (locked / "f").write_text("x", encoding="utf-8")
    locked.chmod(0o000)
    try:
        removed = recover_stale_workspaces(max_age_seconds=0, root=tmp_path)
        assert str(stale) not in [str(pathlib.Path(p).resolve()) for p in removed]
        assert stale.exists()
        assert (stale / OWNER_FILE).is_file()
    finally:
        locked.chmod(0o700)
        cleanup_workspace(stale)
    assert not stale.exists()
