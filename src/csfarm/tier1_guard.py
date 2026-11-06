# SPDX-License-Identifier: Apache-2.0
"""Guards so tier-1 ``functional`` labels are not version-only smoke."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

_VERSIONISH = re.compile(
    r"(^|[^\w-])(--version|-version|-v|--help|-help|version)([^\w-]|$)",
    re.IGNORECASE,
)


def load_tier1(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not data.get("apps"):
        raise ValueError(f"Invalid tier-1 config: {path}")
    return data


def recipe_command_text(recipe: dict) -> str:
    test = recipe.get("test") or {}
    cmd = test.get("command")
    if isinstance(cmd, list):
        return " ".join(str(x) for x in cmd)
    if isinstance(cmd, str):
        return cmd
    return ""


def looks_version_only(command_text: str) -> bool:
    """True if the test appears to only print version/help."""
    text = " ".join(command_text.split())
    if not text:
        return True
    # Explicit behavioral markers → not version-only
    behavioral = (
        "grep",
        "assert",
        "PING",
        "SELECT",
        "select ",
        "create table",
        "lavfi",
        "nullsrc",
        "enc -",
        "pngtest",
        "init -q",
        "echo ok",
        "$((",
        "file://",
        "nginx -t",
        "minigzip",
        " | ",
    )
    if any(m in text for m in behavioral):
        return False
    # Entire command is a short version probe
    tokens = text.split()
    if len(tokens) <= 4 and _VERSIONISH.search(text):
        return True
    return bool(
        _VERSIONISH.search(text)
        and not any(x in text.lower() for x in ("&&", "grep", "test ", "assert", "select"))
    )


def functional_violations(root: Path, tier1_path: Path) -> list[str]:
    """Return human-readable violations for functional apps that are version-only."""
    data = load_tier1(tier1_path)
    bad: list[str] = []
    for app in data["apps"]:
        if app.get("test_strength") != "functional":
            continue
        app_id = app["id"]
        ver = str(app["version"])
        recipe_path = root / "apps" / app_id / "versions" / ver / "recipe.json"
        if not recipe_path.is_file():
            bad.append(f"{app_id}@{ver}: missing recipe {recipe_path}")
            continue
        recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
        text = recipe_command_text(recipe)
        if looks_version_only(text):
            bad.append(f"{app_id}@{ver}: functional but version-only test: {text[:120]}")
    return bad
