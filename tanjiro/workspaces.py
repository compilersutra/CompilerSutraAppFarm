import shutil, tempfile
from contextlib import contextmanager
from pathlib import Path

@contextmanager
def workspace(prefix="tanjiro-"):
    d = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)
