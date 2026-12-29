"""Small file-system helpers shared by the core modules."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def atomic_write(path, data: bytes) -> None:
    """Write ``data`` to ``path`` through a temporary file in the same
    folder and ``os.replace`` (spec §6). Keeps the original file's mode:
    ``mkstemp`` creates files 0600, which would silently make a shared file
    private (see the Cursed Knowledge entry on ``tempfile.mkstemp``)."""
    path = Path(path)
    try:
        mode = path.stat().st_mode & 0o7777
    except OSError:
        mode = None
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if mode is None:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def is_probably_binary(path, sniff: int = 8192) -> bool:
    """True if the first bytes of the file contain a NUL byte (Git's and
    VS Code's test). Unreadable files count as not binary, so that opening
    them reports the real error."""
    try:
        with open(path, "rb") as f:
            return b"\0" in f.read(sniff)
    except OSError:
        return False


def human_size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} bytes"
