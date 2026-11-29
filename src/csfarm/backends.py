# SPDX-License-Identifier: Apache-2.0
"""Backend axis for CPU × GPU matrix — farm contracts (not csperf runtime probes).

Invariants:
- ``backend`` is where the workload executes (cpu|hip|opencl|vulkan|…).
- ``runner`` is what hosts the process (host|docker|qemu-user|hw).
- ``device`` is concrete hardware — never interchangeable with backend.
- Farm matrix jobs use concrete backends only (no ``gpu`` alias).
- Requested backend HIP must never silently execute CPU and report HIP.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from csfarm.models import (
    BuildOverride,
    BuildSpec,
    CsperfRecipe,
    PerfSpec,
    Recipe,
    TargetSpec,
)

# Concrete farm backends. ``gpu`` is csperf-only auto-route — rejected here.
FARM_BACKENDS = frozenset({"cpu", "hip", "opencl", "vulkan"})

DEFAULT_BACKEND = "cpu"


class BackendError(ValueError):
    """Invalid or unavailable backend for a recipe/app."""


def normalize_farm_backend(backend: str | None) -> str:
    """Return a concrete farm backend or raise."""
    name = (backend or DEFAULT_BACKEND).strip().casefold()
    if name == "gpu":
        raise BackendError(
            "farm backend must be concrete (cpu|hip|opencl|vulkan); "
            "'gpu' is a csperf-only alias — pick hip/opencl/vulkan"
        )
    if name not in FARM_BACKENDS:
        raise BackendError(f"unsupported farm backend {backend!r}; expected one of {sorted(FARM_BACKENDS)}")
    return name


def declared_app_backends(backends: list[str] | None, *, perf_backend: str = "cpu") -> list[str]:
    """Authoritative app capability list (linguistic). Default: [cpu]."""
    if backends:
        out = [normalize_farm_backend(b) for b in backends]
    else:
        out = [normalize_farm_backend(perf_backend or DEFAULT_BACKEND)]
        if DEFAULT_BACKEND not in out:
            out.insert(0, DEFAULT_BACKEND)
    # unique, linguistic
    seen: set[str] = set()
    ordered: list[str] = []
    for b in sorted(out, key=str.casefold):
        if b not in seen:
            seen.add(b)
            ordered.append(b)
    return ordered


def intersect_backends(app_backends: list[str], matrix_backends: list[str]) -> list[str]:
    """Matrix may select/intersect capability — never invent backends the app lacks."""
    allowed = set(app_backends)
    return [b for b in matrix_backends if b in allowed]


def _merge_build(base: BuildSpec, override: BuildOverride | None) -> BuildSpec:
    if override is None:
        return base.model_copy(deep=True)
    data = base.model_dump()
    ov = override.model_dump(exclude_unset=True)
    # Arrays replace; objects (env) merge recursively; scalars override.
    if "args" in ov and ov["args"] is not None:
        data["args"] = list(ov["args"])
    if "commands" in ov and ov["commands"] is not None:
        data["commands"] = deepcopy(ov["commands"])
    if "env" in ov and ov["env"] is not None:
        merged_env = dict(data.get("env") or {})
        merged_env.update(ov["env"])
        data["env"] = merged_env
    if "system" in ov and ov["system"]:
        data["system"] = ov["system"]
    if "workdir" in ov and ov["workdir"] is not None:
        data["workdir"] = ov["workdir"]
    return BuildSpec.model_validate(data)

def _merge_csperf(base: CsperfRecipe | None, override: CsperfRecipe | None) -> CsperfRecipe | None:
    if override is None:
        return base.model_copy(deep=True) if base else None
    if base is None:
        return override.model_copy(deep=True)
    data = base.model_dump()
    ov = override.model_dump(exclude_unset=True)
    for key, val in ov.items():
        if key in {"workload", "extra_args"} and val is not None:
            data[key] = list(val)
        elif val is not None:
            data[key] = val
    return CsperfRecipe.model_validate(data)


def resolve_recipe_for_backend(recipe: Recipe, backend: str) -> Recipe:
    """Return a deep-copied recipe with target overlays applied for ``backend``.

    Legacy (no ``targets``): only ``cpu`` is allowed — uses base test/perf.
    Schema v2 (``targets`` present): ``targets[backend]`` is authoritative for
    test/perf; missing target → BackendError (UNAVAILABLE), never CPU fallback.
    """
    b = normalize_farm_backend(backend)
    resolved = recipe.model_copy(deep=True)

    if not recipe.targets:
        if b != DEFAULT_BACKEND:
            raise BackendError(
                f"recipe has no targets; backend {b!r} unavailable "
                f"(legacy recipes only support cpu — no silent fallback)"
            )
        return resolved

    target: TargetSpec | None = recipe.targets.get(b)
    if target is None:
        raise BackendError(
            f"backend {b!r} not in recipe.targets {sorted(recipe.targets)} "
            f"— UNAVAILABLE (no CPU fallback)"
        )

    resolved.build = _merge_build(recipe.build, target.build)

    if target.test is not None:
        resolved.test = target.test.model_copy(deep=True)
    elif b == DEFAULT_BACKEND and recipe.test is not None:
        resolved.test = recipe.test.model_copy(deep=True)
    else:
        # Non-cpu target without test: keep base only for cpu; else clear to force honesty
        if b != DEFAULT_BACKEND:
            resolved.test = None

    if target.perf is not None:
        base_cs = recipe.perf.csperf if recipe.perf else None
        tgt_cs = target.perf.csperf
        merged = _merge_csperf(base_cs, tgt_cs)
        if merged is not None and merged.backend is None:
            merged = merged.model_copy(update={"backend": b})
        resolved.perf = PerfSpec(csperf=merged)
    elif b == DEFAULT_BACKEND and recipe.perf is not None:
        resolved.perf = recipe.perf.model_copy(deep=True)
    else:
        if b != DEFAULT_BACKEND:
            # Still stamp backend on empty perf so callers see requested backend
            resolved.perf = PerfSpec(csperf=CsperfRecipe(enabled=False, backend=b))

    # Stamp requires onto a non-serialized note via model — store on extras later;
    # ensure csperf.backend matches requested backend when enabled.
    if resolved.perf and resolved.perf.csperf and resolved.perf.csperf.enabled:
        cs = resolved.perf.csperf
        if cs.backend and normalize_farm_backend(cs.backend) != b:
            raise BackendError(
                f"target {b!r} perf.csperf.backend={cs.backend!r} mismatches "
                f"requested backend (fallback prohibition)"
            )
        if cs.backend is None:
            resolved.perf = PerfSpec(csperf=cs.model_copy(update={"backend": b}))

    return resolved


def target_requires(recipe: Recipe, backend: str) -> list[str]:
    """Return requires[] for a backend target (empty if none)."""
    b = normalize_farm_backend(backend)
    if not recipe.targets or b not in recipe.targets:
        return []
    return list(recipe.targets[b].requires)


def job_identity(
    *,
    app_id: str,
    version: str,
    toolchain_id: str,
    preset: str | None,
    backend: str,
) -> dict[str, Any]:
    """Stable identity block for plan/run JSON."""
    return {
        "app_id": app_id,
        "version": version,
        "toolchain": toolchain_id,
        "flags": preset or "default",
        "backend": normalize_farm_backend(backend),
    }
