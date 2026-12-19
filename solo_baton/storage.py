"""Private files and stable advisory locks shared by baton processes."""
import os
import stat
import tempfile
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None


def input_file(filename):
    """Refuse a link or FIFO substituted after the directory walk."""
    fd = os.open(filename, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('expected a regular file')
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise


def private_file(filename, append=False):
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(filename, flags | (os.O_APPEND if append else 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('expected a regular file')
        os.fchmod(fd, 0o600)
        if not append:
            os.ftruncate(fd, 0)
        return os.fdopen(fd, 'a' if append else 'w', encoding='utf-8', newline='')
    except BaseException:
        os.close(fd)
        raise


def file_lock(filename, blocking=True):
    """Return a locked handle or None on contention. Close to release, never unlink."""
    if fcntl is None:
        raise RuntimeError('Windows is not supported yet')
    handle = private_file(filename, append=True)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return handle
    except BlockingIOError:
        handle.close()
        if blocking:
            raise
        return None
    except BaseException:
        handle.close()
        raise


def atomic_write(filename, text, mode=0o600):
    dest = Path(filename)
    if dest.is_symlink():
        raise ValueError('symbolic link refused')
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix='.' + dest.name + '.')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            os.fchmod(out.fileno(), mode)
            out.write(text)
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)
