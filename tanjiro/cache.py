"""Fetch cache with per-artifact locking and atomic publication.

Concurrent fetches of the same artifact serialize on a per-artifact lock file.
Downloads land in a staging file and are fsynced before an atomic rename into
the canonical cache location, so readers never observe a partially published
entry. A stale staging file from an interrupted download is cleaned up before
use.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

CHUNK = 1024 * 1024


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


@contextmanager
def _file_lock(lock_path: Path, timeout_seconds: float):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("w")
    try:
        fh.write(str(os.getpid()) + "\n")
        fh.flush()
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"timed out waiting for fetch lock on {lock_path}"
                    ) from None
                time.sleep(0.05)
        yield
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


class FetchCache:
    """Content-addressed fetch cache.

    Args:
        root: Cache directory. Created if missing.
        timeout_seconds: Seconds to wait for the per-artifact lock.
    """

    def __init__(self, root: str | Path, timeout_seconds: float = 120.0) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.timeout_seconds = timeout_seconds

    def _artifact_dir(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        return self.root / digest

    def _lock_path(self, url: str) -> Path:
        return self._artifact_dir(url) / ".lock"

    def _staging_path(self, url: str) -> Path:
        return self._artifact_dir(url) / ".staging"

    def _published_path(self, url: str) -> Path:
        return self._artifact_dir(url) / "artifact"

    def _checksum_path(self, url: str) -> Path:
        return self._artifact_dir(url) / ".sha256"

    def _verify(self, path: Path, expected: str | None) -> bool:
        if expected is None:
            return path.exists()
        if not path.exists():
            return False
        return sha256_file(path) == expected

    def _recover_interrupted(self, url: str) -> None:
        sp = self._staging_path(url)
        if sp.exists():
            sp.unlink()

    def fetch(self, url: str, expected_sha256: str | None = None) -> Path:
        """Return the path to a cached artifact for ``url``.

        Downloads (via curl) if not present or checksum mismatch. The download
        is staged, checksummed, fsynced, and atomically renamed into place.
        """
        ad = self._artifact_dir(url)
        ad.mkdir(parents=True, exist_ok=True)
        with _file_lock(self._lock_path(url), self.timeout_seconds):
            published = self._published_path(url)
            if published.exists() and self._verify(published, expected_sha256):
                return published
            self._recover_interrupted(url)
            staging = self._staging_path(url)
            try:
                proc = subprocess.run(
                    ["curl", "-fsSL", "-o", str(staging), url],
                    capture_output=True,
                    text=True,
                    timeout=1800,
                )
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"download failed for {url}: {proc.stderr[-400:]}"
                    )
                if expected_sha256 is not None and not self._verify(
                    staging, expected_sha256
                ):
                    raise RuntimeError(
                        f"checksum mismatch for {url}: expected {expected_sha256}"
                    )
                with staging.open("rb") as sfh:
                    os.fsync(sfh.fileno())
                os.replace(staging, published)
                self._checksum_path(url).write_text(
                    sha256_file(published) + "\n", encoding="utf-8"
                )
                return published
            except BaseException:
                self._recover_interrupted(url)
                raise
