def coverage(discovered, executed):
    return {
        "discovered": len(discovered),
        "executed": len(executed),
        "untested": len(set(discovered) - set(executed)),
    }
