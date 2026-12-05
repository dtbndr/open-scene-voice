import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Found:
    """`path` is the absolute path to run, or None with `problem` saying why."""

    path: str | None
    problem: str | None


def find_command(name: str, environ: Mapping[str, str], *, own_bin: Path | None = None) -> Found:
    """Resolve a user-installed command on the PATH in `environ`.

    Empty and relative entries are ignored. SceneVoice's own script directory (`own_bin`, default
    `sys.prefix`/bin on POSIX or `sys.prefix`/Scripts on Windows) never counts: it holds what this
    install brought, not what the user installed.
    """
    own = own_bin if own_bin is not None else Path(sys.prefix) / ("Scripts" if os.name == "nt" else "bin")
    path_value = environ["PATH"] if "PATH" in environ else next((v for k, v in environ.items() if k.upper() == "PATH"), "")
    entries = [entry for entry in path_value.split(os.pathsep) if entry and Path(entry).is_absolute()]
    others = [entry for entry in entries if not _same_directory(entry, own)]
    found = _which_in_dirs(name, others)
    if found is not None:
        return Found(found, None)
    own_entries = [entry for entry in entries if entry not in others]
    if _which_in_dirs(name, own_entries) is not None:
        return Found(None, f"`{name}` was found only in SceneVoice's own environment, which is not used")
    return Found(None, f"`{name}` was not found on PATH")


def _which_in_dirs(name: str, dirs: list[str]) -> str | None:
    """Resolve `name` per directory so Windows `shutil.which` never prepends `os.curdir`."""
    for entry in dirs:
        found = shutil.which(os.path.join(entry, name))
        if found is not None:
            return found
    return None


def _same_directory(entry: str, other: Path) -> bool:
    try:
        return os.path.samefile(entry, other)
    except OSError:
        return False
