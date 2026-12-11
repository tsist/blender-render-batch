"""Snapshot reader for trusted local Linux inputs, not a Windows transaction guard."""
from contextlib import contextmanager
import os
import stat

from protocol import Failure


@contextmanager
def guarded_snapshot(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise Failure("CONFLICT", "Linux preflight accepts regular input files only")

        def identity(st):
            return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

        class Snapshot:
            def chunks(self):
                return iter(lambda: source.read(1024 * 1024), b"")

        yield Snapshot()
        after = os.stat(path, follow_symlinks=False)
        if identity(before) != identity(os.fstat(source.fileno())) or identity(before) != identity(after):
            raise Failure("CONFLICT", f"Input changed during Linux snapshot: {path}")
