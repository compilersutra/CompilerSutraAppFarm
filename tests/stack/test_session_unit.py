# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path

from csfarm.resolve import FarmSession
from csfarm.stack.session import StackSession

ROOT = Path(__file__).resolve().parents[2]


def test_stack_session_load_curl() -> None:
    farm = FarmSession(ROOT, ROOT / "configs" / "default.yaml")
    stack = StackSession(farm)
    manifest, resolved = stack.load("networking/curl@8.11.1")
    assert manifest.status == "certified"
    assert resolved.build_order == ["zlib", "openssl"]
    assert resolved.full_plan == ["zlib", "openssl", "curl"]
