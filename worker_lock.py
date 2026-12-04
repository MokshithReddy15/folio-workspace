import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def worker_lock(database):
    path = Path(database).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".worker.lock")
    with lock_path.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(f"Cannot acquire the worker lock for {path.name}. Check for another Folio process.") from exc
        # The OS releases the lock when the handle closes, including after a crash.
        yield
