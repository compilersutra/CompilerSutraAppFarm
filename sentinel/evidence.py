import json, pathlib, time, uuid

def save(result, root: pathlib.Path):
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{result['test_id']}-{int(time.time())}.json").write_text(json.dumps(result, indent=2))
