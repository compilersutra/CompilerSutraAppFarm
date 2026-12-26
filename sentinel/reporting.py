import json

def json_report(run_id, results):
    return {"run_id": run_id, "results": results, "total": len(results)}

def markdown_report(run_id, results):
    lines = [f"# Sentinel Report {run_id}", "", f"Total: {len(results)}"]
    for r in results:
        lines.append(f"- {r.get('test_id')}: {r.get('state')}")
    return "\n".join(lines)
