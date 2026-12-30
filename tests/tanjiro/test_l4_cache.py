import pathlib
import sys
from concurrent.futures import ThreadPoolExecutor

sys_path = str(pathlib.Path(__file__).resolve().parents[2])
sys.path.insert(0, sys_path)
from tanjiro.cache import FetchCache, sha256_file


def _write(path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_cache_fetch_and_reuse(tmp_path):
    cache = FetchCache(tmp_path / "cache")
    src = tmp_path / "source.txt"
    _write(src, b"hello cache")
    url = src.as_uri()
    p1 = cache.fetch(url)
    p2 = cache.fetch(url)
    assert p1 == p2
    assert p1.read_bytes() == b"hello cache"


def test_cache_checksum_mismatch(tmp_path):
    cache = FetchCache(tmp_path / "cache")
    src = tmp_path / "source.txt"
    _write(src, b"hello cache")
    url = src.as_uri()
    try:
        cache.fetch(url, expected_sha256="deadbeef")
        raise AssertionError("expected checksum mismatch error")
    except RuntimeError as exc:
        assert "checksum mismatch" in str(exc)


def test_cache_checksum_match(tmp_path):
    cache = FetchCache(tmp_path / "cache")
    src = tmp_path / "source.txt"
    _write(src, b"hello cache")
    url = src.as_uri()
    digest = sha256_file(src)
    p = cache.fetch(url, expected_sha256=digest)
    assert p.read_bytes() == b"hello cache"


def test_cache_no_partial_publication(tmp_path):
    cache = FetchCache(tmp_path / "cache")
    src = tmp_path / "source.txt"
    _write(src, b"hello cache")
    url = src.as_uri()
    cache.fetch(url)
    artifact = cache._published_path(url)
    assert artifact.exists()
    assert artifact.read_bytes() == b"hello cache"
    staging = cache._staging_path(url)
    assert not staging.exists()


def test_cache_concurrent_fetch_one_artifact(tmp_path):
    cache = FetchCache(tmp_path / "cache")
    src = tmp_path / "source.txt"
    _write(src, b"concurrent data")
    url = src.as_uri()

    results = []

    def task(_):
        p = cache.fetch(url)
        results.append(p.read_bytes())

    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(task, range(8)))

    assert len(results) == 8
    assert all(r == b"concurrent data" for r in results)
    artifact = cache._published_path(url)
    assert artifact.exists()
    assert artifact.read_bytes() == b"concurrent data"


def test_cache_interrupted_staging_cleaned(tmp_path, monkeypatch):
    cache = FetchCache(tmp_path / "cache")
    src = tmp_path / "source.txt"
    _write(src, b"recovery data")
    url = src.as_uri()

    # Seed a stale staging file to prove it is removed before re-download.
    staging = cache._staging_path(url)
    staging.parent.mkdir(parents=True, exist_ok=True)
    staging.write_bytes(b"stale")

    p = cache.fetch(url)
    assert p.read_bytes() == b"recovery data"
    assert not staging.exists()


def test_cache_per_artifact_isolation(tmp_path):
    cache = FetchCache(tmp_path / "cache")
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    _write(a, b"artifact-a")
    _write(b, b"artifact-b")
    pa = cache.fetch(a.as_uri())
    pb = cache.fetch(b.as_uri())
    assert pa != pb
    assert pa.read_bytes() == b"artifact-a"
    assert pb.read_bytes() == b"artifact-b"
