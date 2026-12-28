"""Cross-platform advisory file locking (POSIX fcntl + Windows msvcrt).

Compatible with Python 3.7+ on both Linux production servers and Windows
development machines without altering lock file semantics.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import time

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def _acquire_fd(fileno, non_blocking=False):
    if os.name != "nt":
        flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if non_blocking else 0)
        fcntl.flock(fileno, flags)
        return
    while True:
        try:
            os.lseek(fileno, 0, os.SEEK_SET)
            msvcrt.locking(fileno, msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            if non_blocking:
                raise BlockingIOError("Resource temporarily unavailable")
            time.sleep(0.02)


def _release_fd(fileno):
    if os.name != "nt":
        try:
            fcntl.flock(fileno, fcntl.LOCK_UN)
        except OSError:
            pass
        return
    try:
        os.lseek(fileno, 0, os.SEEK_SET)
        msvcrt.locking(fileno, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


class _SafeLockPath(type(Path())):
    """Path subclass that safely unlocks and closes an open lock handle before unlink on Windows."""

    def unlink(self, missing_ok=False):
        handle = getattr(self, "_ops_lock_handle", None)
        if os.name == "nt" and handle is not None and not handle.closed:
            _release_fd(handle.fileno())
            try:
                handle.close()
            except OSError:
                pass
        try:
            super().unlink()
        except FileNotFoundError:
            if not missing_ok:
                raise


@contextmanager
def exclusive_lock(path):
    """Acquire a blocking exclusive lock on path and release on exit."""
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("ab") as handle:
        _acquire_fd(handle.fileno(), non_blocking=False)
        try:
            yield lock_path
        finally:
            _release_fd(handle.fileno())


@contextmanager
def try_leader_lock(path):
    """Acquire a non-blocking exclusive leader lock; yields True if acquired else False."""
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("ab") as handle:
        try:
            _acquire_fd(handle.fileno(), non_blocking=True)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            _release_fd(handle.fileno())


def try_push_lock(stack, path):
    """Acquire a non-blocking exclusive lock registered on ExitStack; returns safe path or None."""
    lock_path = _SafeLockPath(str(path))
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = stack.enter_context(lock_path.open("ab"))
    try:
        _acquire_fd(handle.fileno(), non_blocking=True)
    except BlockingIOError:
        return None
    lock_path._ops_lock_handle = handle
    return lock_path
