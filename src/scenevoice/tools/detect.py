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
    `sys.prefix`/bin) never counts: it holds what this install brought, not what the user installed.
    """
    own = own_bin if own_bin is not None else Path(sys.prefix) / "bin"
    entries = [entry for entry in environ.get("PATH", "").split(os.pathsep) if os.path.isabs(entry)]
    others = [entry for entry in entries if not _same_directory(entry, own)]
    # Always pass a string: `path=None` would make `which` read this process's own PATH.
    found = shutil.which(name, path=os.pathsep.join(others))
    if found is not None:
        return Found(found, None)
    own_entries = [entry for entry in entries if entry not in others]
    if shutil.which(name, path=os.pathsep.join(own_entries)) is not None:
        return Found(None, f"`{name}` was found only in SceneVoice's own environment, which is not used")
    return Found(None, f"`{name}` was not found on PATH")


def _same_directory(entry: str, other: Path) -> bool:
    try:
        return os.path.samefile(entry, other)
    except OSError:
        return False
