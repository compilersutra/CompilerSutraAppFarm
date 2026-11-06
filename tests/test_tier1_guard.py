# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path

from csfarm.tier1_guard import functional_violations, looks_version_only

ROOT = Path(__file__).resolve().parents[1]


def test_looks_version_only_heuristics() -> None:
    assert looks_version_only("./ffmpeg -version")
    assert looks_version_only("./src/redis-server --version")
    assert not looks_version_only(
        "./sqlite3 :memory: \"select 1;\" | grep -qx 1"
    )
    assert not looks_version_only(
        "./ffmpeg -f lavfi -i nullsrc=s=64x64:d=0.05 -f null -"
    )
    assert not looks_version_only(
        "./src/redis-cli -p 18080 PING | grep -qx PONG"
    )


def test_tier1_functional_not_version_only() -> None:
    bad = functional_violations(ROOT, ROOT / "configs" / "tier1.yaml")
    assert bad == [], "\n".join(bad)
