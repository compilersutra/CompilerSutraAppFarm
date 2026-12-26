def compare(old, new):
    old_ids = {r["test_id"] for r in old}
    new_ids = {r["test_id"] for r in new}
    return {
        "new": sorted(new_ids - old_ids),
        "removed": sorted(old_ids - new_ids),
    }
