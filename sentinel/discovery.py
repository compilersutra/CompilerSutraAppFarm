import pathlib

def discover_components(root: pathlib.Path) -> list[str]:
    return [p.name for p in (root / "src" / "csfarm").glob("*.py")]
