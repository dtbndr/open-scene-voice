import os
import sys
from pathlib import Path

from ._win_open import win_create_exclusive, win_open_readonly


def copy_file(source: Path, target: Path) -> None:
    """Copy bytes to a NEW `target` (exclusive create, no symlink followed) with the umask-derived mode of an ordinary write."""
    if sys.platform == "win32":
        reader = win_open_readonly(source)
    else:
        reader = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if sys.platform == "win32":
            writer = win_create_exclusive(target)
        else:
            writer = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666)
        try:
            while chunk := os.read(reader, 1 << 20):
                view = memoryview(chunk)
                while view:
                    view = view[os.write(writer, view) :]
        finally:
            os.close(writer)
    finally:
        os.close(reader)
