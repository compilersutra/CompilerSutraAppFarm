import hashlib

def fingerprint(stage, category, signature, app, version, compiler):
    raw = f"{stage}|{category}|{signature}|{app}|{version}|{compiler}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]
