from __future__ import annotations

import errno
import os
import secrets
import stat
from collections.abc import Callable, Sequence
from pathlib import Path

from ._win_open import (
    win_create_exclusive,
    win_final_path_by_handle,
    win_is_reparse_point,
    win_open_readonly,
)
from .root_handle import RootHandle
from .workspace import WorkspaceError


def win_assert_contained(root: Path, target: Path, *, fd: int | None = None) -> None:
    cur = root
    for part in target.relative_to(root).parts[:-1]:
        cur = cur / part
        if cur.exists() and (win_is_reparse_point(cur) or not cur.is_dir()):
            raise WorkspaceError(f"Refused unsafe directory component: {part}")
    if fd is not None:
        final = win_final_path_by_handle(fd)
        root_norm = os.path.normcase(os.path.realpath(root))
        final_norm = os.path.normcase(str(final))
        if final_norm != root_norm and not final_norm.startswith(root_norm.rstrip(os.sep) + os.sep):
            raise WorkspaceError("File resolved outside workspace")


def write_file_atomic_win32(
    root_handle: RootHandle,
    logical_path: Path,
    data: bytes,
    protected_files: Sequence[Path | None],
    *,
    is_protected: Callable[..., bool],
    write_all: Callable[[int, bytes], None],
    create_parents: bool,
    exclusive: bool,
) -> None:
    if not root_handle.exists:
        if not create_parents:
            raise FileNotFoundError(errno.ENOENT, "Workspace does not exist", str(logical_path))
        root_handle.ensure_root()
    if create_parents:
        logical_path.parent.mkdir(parents=True, exist_ok=True)
    elif not logical_path.parent.is_dir():
        raise FileNotFoundError(errno.ENOENT, "Parent directory does not exist", str(logical_path.parent))
    win_assert_contained(root_handle.root, logical_path)
    if logical_path.exists():
        if exclusive:
            raise FileExistsError(errno.EEXIST, "Target file already exists", str(logical_path))
        if win_is_reparse_point(logical_path):
            raise WorkspaceError("Refused overwriting reparse point")
        st = os.lstat(logical_path)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise WorkspaceError("Refused overwriting unsafe target")
        if is_protected(logical_path, protected_files):
            raise WorkspaceError("Refused overwriting protected file")
    tmp_path = logical_path.parent / f".write-{secrets.token_hex(6)}.tmp"
    fd = win_create_exclusive(tmp_path)
    try:
        try:
            win_assert_contained(root_handle.root, tmp_path, fd=fd)
            write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        if exclusive:
            os.link(tmp_path, logical_path)
            os.unlink(tmp_path)
        else:
            os.replace(tmp_path, logical_path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def verify_tree_win32(
    root: Path,
    directory: Path,
    protected_files: Sequence[Path | None],
    *,
    is_protected: Callable[..., bool],
) -> None:
    if win_is_reparse_point(directory) or not directory.is_dir():
        raise WorkspaceError("Refused unsafe directory")
    for entry in os.listdir(directory):
        child = directory / entry
        if win_is_reparse_point(child):
            raise WorkspaceError(f"Refused reparse point in tree: {entry}")
        st = os.lstat(child)
        if stat.S_ISDIR(st.st_mode):
            verify_tree_win32(root, child, protected_files, is_protected=is_protected)
        elif stat.S_ISREG(st.st_mode):
            fd = win_open_readonly(child)
            try:
                win_assert_contained(root, child, fd=fd)
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise WorkspaceError(f"Refused hard-linked or non-regular file in tree: {entry}")
                if is_protected(child, protected_files, fd=fd):
                    raise WorkspaceError(f"Refused protected file in tree: {entry}")
            finally:
                os.close(fd)
        else:
            raise WorkspaceError(f"Refused non-regular entry in tree: {entry}")
