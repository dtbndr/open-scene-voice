import os
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path

_VARIABLE = "SCENEVOICE_WORKSPACE"

KEY_FILE_MESSAGE = "The workspace folder holds your key file. Choose another folder."


class WorkspaceError(Exception):
    """A workspace problem with a plain-words message."""


class WorkspaceKeyFileError(WorkspaceError):
    """The workspace folder holds the key file."""


class WorkspaceFileTooLargeError(WorkspaceError):
    """A workspace file holds more bytes than the caller's cap."""


def default_workspace(home: Path) -> Path:
    """The folder SceneVoice uses when `SCENEVOICE_WORKSPACE` is unset."""
    return home / "Documents" / "SceneVoice"


def resolve_workspace(environ: Mapping[str, str], override: Path | None = None, home: Path | None = None) -> Path:
    """The workspace path, absolute and unresolved; no filesystem access.

    An injected `override` wins, then a non-blank `SCENEVOICE_WORKSPACE`, then the default under `home`.
    """
    if override is not None:
        value = str(override)
    else:
        value = environ.get(_VARIABLE, "").strip()
        if not value:
            return default_workspace(Path.home() if home is None else home)
    if value.startswith("~") or not Path(value).is_absolute():
        raise WorkspaceError(
            f"{_VARIABLE} must be an absolute path, such as /Users/you/SceneVoice or C:\\Users\\you\\SceneVoice."
        )
    return Path(value)


def key_file_overlap(workspace: str | Path, key_file: str | Path) -> bool:
    """True when `key_file` is the workspace folder or inside it, compared as casefolded normalised strings.

    Purely lexical: the filesystem is never touched, and a differently cased spelling only adds refusals.
    """
    root = os.path.normpath(str(workspace)).casefold()
    key = os.path.normpath(str(key_file)).casefold()
    return key == root or key.startswith(root.rstrip(os.sep) + os.sep)


def real_root(path: Path, key_file: Path | None = None) -> Path:
    """The workspace root with symlinks resolved: the one `realpath` step, never applied inside the root.

    A missing root is allowed and nothing is created. Raises when the resolved root holds the key file.
    """
    resolved = Path(os.path.realpath(path))
    if key_file is not None and key_file_overlap(resolved, os.path.realpath(key_file)):
        raise WorkspaceKeyFileError(KEY_FILE_MESSAGE)
    return resolved


def make_launch_dir(prefix: str = "scenevoice-web-") -> Path:
    """Create an empty private (0700) working directory for one child process."""
    return Path(tempfile.mkdtemp(prefix=prefix))


def remove_launch_dir(path: Path) -> None:
    """Delete a launch directory; an already-missing directory is fine."""
    shutil.rmtree(path, ignore_errors=True)
