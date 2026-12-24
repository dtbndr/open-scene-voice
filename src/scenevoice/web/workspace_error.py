from scenevoice.runtime.workspace import (
    KEY_FILE_MESSAGE,
    WorkspaceError,
    WorkspaceKeyFileError,
)


class FileTooLargeError(Exception):
    """A project file holds more bytes than the caller's cap."""


class NothingPackedError(Exception):
    """The project has no usable `scene_manifest.csv`, so nothing has been packed."""


class PackTooLargeError(Exception):
    """The files to zip add up to more than the cap."""


__all__ = [
    "FileTooLargeError",
    "KEY_FILE_MESSAGE",
    "NothingPackedError",
    "PackTooLargeError",
    "WorkspaceError",
    "WorkspaceKeyFileError",
]
