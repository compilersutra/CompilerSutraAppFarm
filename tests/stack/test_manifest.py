# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from csfarm.catalog import Catalog
from csfarm.stack.graph import declared_edges, declared_nodes
from csfarm.stack.manifest import (
    StackManifest,
    StackManifestError,
    init_stack_manifest,
    load_stack_manifest,
    stack_manifest_path,
    validate_stack_manifest,
)

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "schemas" / "stack.schema.json"


def test_schema_file_exists() -> None:
    assert SCHEMA.is_file()
    data = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert data["properties"]["schema_version"]["const"] == 1


def test_curl_mvp_stack_validates() -> None:
    catalog = Catalog(ROOT / "apps")
    path = stack_manifest_path(catalog.get("networking/curl"), "8.11.1")
    manifest = load_stack_manifest(path)
    assert manifest.status == "certified"
    assert manifest.application == "networking/curl"
    assert [d.name for d in manifest.dependencies] == ["zlib", "openssl"]
    assert manifest.application_dependencies == ["zlib", "openssl"]
    warnings = validate_stack_manifest(manifest, catalog=catalog)
    assert warnings == []
    assert declared_nodes(manifest) == ["zlib", "openssl"]
    assert ("curl", "zlib") in declared_edges(manifest)
    assert ("curl", "openssl") in declared_edges(manifest)
    assert ("openssl", "zlib") in declared_edges(manifest)


def test_duplicate_dependency_rejected() -> None:
    with pytest.raises(ValidationError):
        StackManifest.model_validate(
            {
                "schema_version": 1,
                "application": "networking/curl",
                "version": "8.11.1",
                "closure": {"policy": "strict", "allow_system_dependencies": False},
                "dependencies": [
                    {"name": "zlib", "version": "1.3.1", "role": "target_lib"},
                    {"name": "zlib", "version": "1.2.0", "role": "target_lib"},
                ],
                "application_dependencies": ["zlib"],
            }
        )


def test_missing_application_dependency_rejected() -> None:
    with pytest.raises(ValidationError):
        StackManifest.model_validate(
            {
                "schema_version": 1,
                "application": "networking/curl",
                "version": "8.11.1",
                "closure": {"policy": "strict"},
                "dependencies": [],
                "application_dependencies": ["zlib"],
            }
        )


def test_strict_forbids_system_deps() -> None:
    with pytest.raises(ValidationError):
        StackManifest.model_validate(
            {
                "schema_version": 1,
                "application": "networking/curl",
                "version": "8.11.1",
                "closure": {"policy": "strict", "allow_system_dependencies": True},
                "dependencies": [],
                "application_dependencies": [],
            }
        )


def test_init_curl_from_recipe_hints(tmp_path: Path) -> None:
    """init writes draft next to recipe; use a temp copy of curl version dir."""
    catalog = Catalog(ROOT / "apps")
    app = catalog.get("networking/curl")
    src_ver = app.versions_dir() / "8.11.1"
    # Point init at a disposable copy so we do not overwrite certified stack.json
    dest_root = tmp_path / "apps"
    dest_app = dest_root / "networking" / "curl"
    dest_ver = dest_app / "versions" / "8.11.1"
    dest_ver.mkdir(parents=True)
    for name in ("recipe.json",):
        (dest_ver / name).write_text((src_ver / name).read_text(encoding="utf-8"), encoding="utf-8")
    (dest_app / "app.json").write_text(
        (app.path / "app.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    # Also need zlib in the temp catalog for resolution
    zlib_src = ROOT / "apps" / "compression" / "zlib"
    zlib_dst = dest_root / "compression" / "zlib"
    zlib_dst.mkdir(parents=True)
    (zlib_dst / "app.json").write_text(
        (zlib_src / "app.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    zver = zlib_dst / "versions" / "1.3.1"
    zver.mkdir(parents=True)
    (zver / "recipe.json").write_text(
        (zlib_src / "versions" / "1.3.1" / "recipe.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    temp_catalog = Catalog(dest_root)
    path, manifest, notes = init_stack_manifest(temp_catalog, "networking/curl@8.11.1")
    assert path.is_file()
    assert manifest.status == "draft"
    assert any(d.name == "zlib" for d in manifest.dependencies)
    assert any("zlib" in n for n in notes)

    with pytest.raises(StackManifestError, match="already exists"):
        init_stack_manifest(temp_catalog, "networking/curl@8.11.1")

    path2, manifest2, _ = init_stack_manifest(
        temp_catalog, "networking/curl@8.11.1", force=True
    )
    assert path2 == path
    assert manifest2.status == "draft"
    warnings = validate_stack_manifest(manifest2, catalog=temp_catalog)
    assert any("draft" in w for w in warnings)
