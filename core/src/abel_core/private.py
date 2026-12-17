"""Files that only the owner may read."""

import os
from pathlib import Path


def private_file(path: Path) -> None:
    """Make sure ``path`` exists and is the owner's alone: created private, never through a link someone left in its
    place, and made private again when it was loosened (a file from an older version, or changed by hand)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
