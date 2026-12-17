"""The single-writer lock: an OS lock on a file next to the database.

``<db>.writer.lock`` is locked without waiting (``msvcrt.locking`` on Windows, ``fcntl.flock``
elsewhere). The OS drops the lock when the holder closes it or its process dies, so a
crashed writer never leaves the database locked. A second writer, in this process or
another, fails at once with WriterLockedError. The lock file itself is left in place:
deleting it would race with the next writer.
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from .errors import WriterLockedError

LOCK_SUFFIX = ".writer.lock"

# Paths this process holds. flock and msvcrt already refuse a second handle in the same
# process; this set makes the refusal explicit and independent of the platform.
_held: set[str] = set()
_held_guard = threading.Lock()


def lock_path_for(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + LOCK_SUFFIX)


def _key(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


def _try_lock(fd: int) -> bool:
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(fd: int) -> None:
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


class WriterLock:
    """Held for the life of one writer Store; ``release`` is idempotent."""

    def __init__(self, db_path: Path):
        self.path = lock_path_for(db_path)
        self._key = _key(db_path)
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def file_id(self) -> tuple[int, int]:
        """Device and inode of the lock file this writer holds."""

        info = os.fstat(self._fd)
        return info.st_dev, info.st_ino

    def acquire(self) -> None:
        if self._fd is not None:
            return
        with _held_guard:
            if self._key in _held:
                raise WriterLockedError(self.path, "this process already has a writer open")
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
            if not _try_lock(fd):
                os.close(fd)
                raise WriterLockedError(self.path, "another process has a writer open")
            _held.add(self._key)
            self._fd = fd

    def release(self) -> None:
        with _held_guard:
            fd, self._fd = self._fd, None
            if fd is None:
                return
            _held.discard(self._key)
            try:
                _unlock(fd)
            finally:
                os.close(fd)
