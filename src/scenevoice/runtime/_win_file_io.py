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


def win_assert_contained(
    root_handle: RootHandle,
    target: Path,
    *,
    fd: int | None = None,
    check_target: bool = False,
) -> None:
    root = root_handle.root
    if win_is_reparse_point(root):
        raise WorkspaceError("Workspace root is a reparse point")
    rel_parts = target.relative_to(root).parts
    check_parts = rel_parts if check_target else rel_parts[:-1]
    cur = root
    for part in check_parts:
        cur = cur / part
        if win_is_reparse_point(cur):
            raise WorkspaceError(f"Refused unsafe directory component: {part}")
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            break
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise WorkspaceError(f"Refused unsafe directory component: {part}")
    if fd is not None:
        root_norm = root_handle.canonical_root
        if root_norm is None:
            raise WorkspaceError("Workspace root is not pinned")
        final = win_final_path_by_handle(fd)
        final_norm = os.path.normcase(str(final))
        if final_norm != root_norm and not final_norm.startswith(root_norm.rstrip(os.sep) + os.sep):
            raise WorkspaceError("File resolved outside workspace")


def _walk_win32_parents(root: Path, parent_parts: tuple[str, ...], *, create_parents: bool) -> None:
    if win_is_reparse_point(root):
        raise WorkspaceError("Workspace root is a reparse point")
    cur = root
    for part in parent_parts:
        cur = cur / part
        if win_is_reparse_point(cur):
            raise WorkspaceError(f"Refused unsafe directory component: {part}")
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            if not create_parents:
                raise FileNotFoundError(errno.ENOENT, "Parent directory does not exist", str(cur)) from None
            cur.mkdir(mode=0o755)
            st = os.lstat(cur)
            if win_is_reparse_point(cur):
                raise WorkspaceError(f"Refused unsafe directory component: {part}") from None
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise WorkspaceError(f"Refused unsafe directory component: {part}")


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
    parent_parts = logical_path.relative_to(root_handle.root).parts[:-1]
    _walk_win32_parents(root_handle.root, parent_parts, create_parents=create_parents)
    if win_is_reparse_point(logical_path):
        raise WorkspaceError("Refused overwriting reparse point")
    try:
        st = os.lstat(logical_path)
    except FileNotFoundError:
        st = None
    if st is not None:
        if exclusive:
            raise FileExistsError(errno.EEXIST, "Target file already exists", str(logical_path))
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise WorkspaceError("Refused overwriting unsafe target")
        if is_protected(logical_path, protected_files):
            raise WorkspaceError("Refused overwriting protected file")
    tmp_path = logical_path.parent / f".write-{secrets.token_hex(6)}.tmp"
    fd = win_create_exclusive(tmp_path)
    try:
        try:
            win_assert_contained(root_handle, tmp_path, fd=fd)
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
    root_handle: RootHandle,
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
        if stat.S_ISLNK(st.st_mode):
            raise WorkspaceError(f"Refused symlink in tree: {entry}")
        if stat.S_ISDIR(st.st_mode):
            verify_tree_win32(root_handle, child, protected_files, is_protected=is_protected)
        elif stat.S_ISREG(st.st_mode):
            fd = win_open_readonly(child)
            try:
                win_assert_contained(root_handle, child, fd=fd)
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise WorkspaceError(f"Refused hard-linked or non-regular file in tree: {entry}")
                if is_protected(child, protected_files, fd=fd):
                    raise WorkspaceError(f"Refused protected file in tree: {entry}")
            finally:
                os.close(fd)
        else:
            raise WorkspaceError(f"Refused non-regular entry in tree: {entry}")
