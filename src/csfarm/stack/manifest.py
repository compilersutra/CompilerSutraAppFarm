# SPDX-License-Identifier: Apache-2.0
"""Load, validate, and generate StackFarm dependency manifests (stack.json)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator

from csfarm.catalog import AppRef, Catalog

SCHEMA_VERSION = 1
STACK_FILENAME = "stack.json"

BuildSystem = Literal["cmake", "configure", "make", "meson", "custom"]
DepRole = Literal["target_lib", "host_tool"]
ClosurePolicy = Literal["strict", "allowlisted"]
ManifestStatus = Literal["draft", "reviewed", "certified"]


class StackManifestError(ValueError):
    """Invalid or inconsistent stack manifest."""


class SourceSpec(BaseModel):
    kind: Literal["git", "archive"] | None = None
    url: str
    ref: str | None = None
    sha256: str | None = None


class DependencyNode(BaseModel):
    name: str
    version: str
    role: DepRole = "target_lib"
    catalog_ref: str | None = None
    source: SourceSpec | None = None
    build_system: BuildSystem | None = None
    build_options: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    verified: bool = True


class ClosurePolicySpec(BaseModel):
    policy: ClosurePolicy = "strict"
    allow_system_dependencies: bool = False
    system_allowlist: list[str] = Field(default_factory=list)


class ApplicationBuildSpec(BaseModel):
    build_system: BuildSystem | None = None
    options: list[str] = Field(default_factory=list)
    catalog_ref: str | None = None


class StackManifest(BaseModel):
    schema_version: int = SCHEMA_VERSION
    application: str
    version: str
    status: ManifestStatus = "draft"
    closure: ClosurePolicySpec = Field(default_factory=ClosurePolicySpec)
    dependencies: list[DependencyNode] = Field(default_factory=list)
    application_dependencies: list[str] = Field(default_factory=list)
    application_build: ApplicationBuildSpec | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _check_schema_and_refs(self) -> StackManifest:
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"Unsupported schema_version {self.schema_version}; want {SCHEMA_VERSION}")
        names = [d.name for d in self.dependencies]
        if len(names) != len(set(names)):
            dupes = sorted({n for n in names if names.count(n) > 1})
            raise ValueError(f"Duplicate dependency names: {', '.join(dupes)}")
        known = set(names)
        for dep in self.dependencies:
            missing = [x for x in dep.dependencies if x not in known]
            if missing:
                raise ValueError(f"Dependency {dep.name!r} references unknown deps: {', '.join(missing)}")
        missing_app = [x for x in self.application_dependencies if x not in known]
        if missing_app:
            raise ValueError(
                f"application_dependencies missing from dependencies[]: {', '.join(missing_app)}"
            )
        if self.closure.policy == "strict" and self.closure.allow_system_dependencies:
            raise ValueError("closure.policy=strict forbids allow_system_dependencies=true")
        return self

    def dependency_map(self) -> dict[str, DependencyNode]:
        return {d.name: d for d in self.dependencies}

    def model_dump_json_pretty(self) -> str:
        return json.dumps(self.model_dump(mode="json", exclude_none=True), indent=2) + "\n"


def stack_manifest_path(app_ref: AppRef, version: str) -> Path:
    return app_ref.versions_dir() / version / STACK_FILENAME


def load_stack_manifest(path: Path) -> StackManifest:
    if not path.is_file():
        raise StackManifestError(f"No stack manifest at {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StackManifestError(f"Invalid JSON in {path}: {exc}") from exc
    try:
        return StackManifest.model_validate(data)
    except ValidationError as exc:
        raise StackManifestError(f"Invalid stack manifest {path}:\n{exc}") from exc


def validate_stack_manifest(
    manifest: StackManifest,
    *,
    catalog: Catalog | None = None,
    require_certified: bool = False,
) -> list[str]:
    """
    Return human-readable warnings. Raises StackManifestError for hard failures.
    Soft issues (unverified nodes, missing catalog_ref) are warnings.
    """
    # Model validation already ran; re-check structural hard rules.
    if require_certified and manifest.status != "certified":
        raise StackManifestError(
            f"Manifest status is {manifest.status!r}; certified required for stack run"
        )
    warnings: list[str] = []
    if manifest.status == "draft":
        warnings.append("status=draft — candidate only; not a certified reproducibility contract")
    for dep in manifest.dependencies:
        if not dep.verified:
            warnings.append(f"{dep.name}: verified=false — needs human review")
        if dep.source is None and not dep.catalog_ref:
            warnings.append(f"{dep.name}: no source and no catalog_ref")
        if dep.catalog_ref and catalog is not None:
            try:
                _resolve_catalog_ref(catalog, dep.catalog_ref)
            except (FileNotFoundError, ValueError) as exc:
                raise StackManifestError(f"{dep.name}: bad catalog_ref {dep.catalog_ref!r}: {exc}") from exc
        if dep.role == "host_tool" and dep.name in manifest.application_dependencies:
            warnings.append(f"{dep.name}: host_tool listed in application_dependencies (link surface?)")
    if catalog is not None:
        try:
            catalog.get(manifest.application)
        except (FileNotFoundError, ValueError) as exc:
            raise StackManifestError(f"Unknown application {manifest.application!r}: {exc}") from exc
    return warnings


def _resolve_catalog_ref(catalog: Catalog, ref: str) -> tuple[AppRef, str]:
    """Parse type/name@version (version required for stack catalog_ref)."""
    if "@" not in ref:
        raise ValueError("catalog_ref must be type/name@version")
    app_id, version = ref.split("@", 1)
    app = catalog.get(app_id)
    if version not in app.list_versions():
        raise FileNotFoundError(f"version {version} not in {app.id}")
    return app, version


def _guess_deps_from_recipe_args(args: list[str]) -> list[str]:
    """Best-effort feature flags → library names (candidate only)."""
    found: list[str] = []
    joined = " ".join(args)
    # Explicit disables win.
    if "--with-zlib" in joined and "--without-zlib" not in joined:
        found.append("zlib")
    if any(x in joined for x in ("--with-ssl", "--with-openssl")) and "--without-ssl" not in joined:
        found.append("openssl")
    if "--with-libssh2" in joined and "--without-libssh2" not in joined:
        found.append("libssh2")
    return found


def _find_catalog_lib(catalog: Catalog, name: str) -> tuple[AppRef, str] | None:
    """Prefer exact name match under any type (e.g. compression/zlib)."""
    matches = [a for a in catalog.iter_apps() if a.name == name]
    if not matches:
        return None
    # Prefer typed paths that look like libraries.
    preferred = sorted(
        matches,
        key=lambda a: (
            0 if a.type in {"compression", "crypto", "security", "networking", "libraries"} else 1,
            a.type,
            a.name,
        ),
    )
    app = preferred[0]
    ver = app.identity.default_version
    if ver not in app.list_versions():
        versions = app.list_versions()
        if not versions:
            return None
        ver = versions[-1]
    return app, ver


def init_stack_manifest(
    catalog: Catalog,
    target: str,
    *,
    force: bool = False,
) -> tuple[Path, StackManifest, list[str]]:
    """
    Generate a draft stack.json next to recipe.json.

    Returns (path, manifest, notes). Does not overwrite unless force=True.
    """
    app_ref, ver_hint = catalog.parse_target(target)
    version, recipe = app_ref.load_recipe(ver_hint)
    path = stack_manifest_path(app_ref, version)
    if path.is_file() and not force:
        raise StackManifestError(f"{path} already exists (pass force=True / --force to overwrite)")

    notes: list[str] = []
    guessed = _guess_deps_from_recipe_args(list(recipe.build.args))
    if not guessed:
        notes.append("No --with-* library hints in recipe; empty closure candidate")

    deps: list[DependencyNode] = []
    app_deps: list[str] = []
    for name in guessed:
        hit = _find_catalog_lib(catalog, name)
        if hit is None:
            deps.append(
                DependencyNode(
                    name=name,
                    version="UNKNOWN",
                    role="target_lib",
                    verified=False,
                    dependencies=[],
                )
            )
            app_deps.append(name)
            notes.append(f"{name}: not in catalog — placeholder node (verified=false)")
            continue
        lib_app, lib_ver = hit
        _, lib_recipe = lib_app.load_recipe(lib_ver)
        src = lib_recipe.source
        kind: Literal["git", "archive"] | None = None
        if src.kind in {"git", "archive"}:
            kind = src.kind  # type: ignore[assignment]
        elif ".git" in src.url or src.url.endswith(".git"):
            kind = "git"
        else:
            kind = "archive"
        source = SourceSpec(kind=kind, url=src.url, ref=src.ref or None)
        build_system: BuildSystem | None = None
        if lib_recipe.build.system in {"cmake", "configure", "make", "meson", "custom"}:
            build_system = lib_recipe.build.system  # type: ignore[assignment]
        deps.append(
            DependencyNode(
                name=name,
                version=lib_ver,
                role="target_lib",
                catalog_ref=f"{lib_app.id}@{lib_ver}",
                source=source,
                build_system=build_system,
                build_options=list(lib_recipe.build.args),
                dependencies=[],
                verified=True,
            )
        )
        app_deps.append(name)
        notes.append(f"{name}: linked from catalog {lib_app.id}@{lib_ver}")

    app_system: BuildSystem | None = None
    if recipe.build.system in {"cmake", "configure", "make", "meson", "custom"}:
        app_system = recipe.build.system  # type: ignore[assignment]
    app_build = ApplicationBuildSpec(
        build_system=app_system,
        options=list(recipe.build.args),
        catalog_ref=f"{app_ref.id}@{version}",
    )

    manifest = StackManifest(
        schema_version=SCHEMA_VERSION,
        application=app_ref.id,
        version=version,
        status="draft",
        closure=ClosurePolicySpec(policy="strict", allow_system_dependencies=False),
        dependencies=deps,
        application_dependencies=app_deps,
        application_build=app_build,
        notes=(
            "Auto-generated candidate. Review sources/checksums before status=certified. "
            + (" ".join(notes) if notes else "")
        ).strip(),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest.model_dump_json_pretty(), encoding="utf-8")
    return path, manifest, notes


def manifest_to_dict(manifest: StackManifest) -> dict[str, Any]:
    return manifest.model_dump(mode="json", exclude_none=True)
