from __future__ import annotations

import errno
import hashlib
import os
import secrets
import stat
import sys
from collections.abc import Sequence
from pathlib import Path

from ._win_file_io import (
    verify_tree_win32,
    win_assert_contained,
    write_file_atomic_win32,
)
from ._win_open import win_open_readonly
from .root_handle import RootHandle, open_dir_nofollow, walk_parent_fd
from .workspace import WorkspaceError, WorkspaceFileTooLargeError

_READ_FLAGS = (
    getattr(os, "O_RDONLY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_CLOEXEC", 0)
)
_TEMP_FLAGS = (
    getattr(os, "O_WRONLY", 0)
    | getattr(os, "O_CREAT", 0)
    | getattr(os, "O_EXCL", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)

__all__ = [
    "RootHandle",
    "is_key_file",
    "read_regular_bytes_safe",
    "sha256_regular_file_safe",
    "verify_dir_tree_safe",
    "write_file_atomic_safe",
]


def is_key_file(path: Path, key_file: Path | None, fd: int | None = None) -> bool:
    """True when `path` (or the open descriptor `fd`) is the key file; false when it cannot be told.

    The key file is never read, only compared by device and inode.
    """
    if key_file is None:
        return False
    try:
        if fd is None:
            return os.path.samefile(path, key_file)
        key = os.stat(key_file)
        opened = os.fstat(fd)
        return (opened.st_dev, opened.st_ino) == (key.st_dev, key.st_ino)
    except OSError:
        return False


def _is_protected(path: Path, protected_files: Sequence[Path | None], *, fd: int | None = None) -> bool:
    return any(is_key_file(path, pf, fd=fd) for pf in protected_files if pf is not None)


def _split_rel_path(rel_path: str | Path, *, allow_root: bool = False) -> tuple[str, ...]:
    raw = str(rel_path)
    if not raw or "\x00" in raw:
        raise WorkspaceError("Invalid relative path")
    p = Path(raw)
    if p.is_absolute() or p.drive or p.root:
        raise WorkspaceError("Path must be relative to workspace")
    parts = tuple(part for part in p.parts if part not in ("", "."))
    if any(part == ".." for part in parts):
        raise WorkspaceError("Path traversal outside workspace is forbidden")
    if not parts and not allow_root:
        raise WorkspaceError("Path must name a file inside workspace")
    return parts


def read_regular_bytes_safe(
    root_handle: RootHandle,
    rel_path: str | Path,
    cap: int,
    protected_files: Sequence[Path | None] = (),
) -> bytes:
    """Read a regular, singly linked, non-protected file inside `root_handle` up to `cap` bytes."""
    parts = _split_rel_path(rel_path)
    parent_parts, leaf = parts[:-1], parts[-1]
    logical_path = root_handle.root.joinpath(*parts)

    if sys.platform == "win32":
        if not root_handle.exists:
            raise FileNotFoundError(errno.ENOENT, "Workspace does not exist", str(logical_path))
        win_assert_contained(root_handle, logical_path)
        try:
            fd = win_open_readonly(logical_path)
        except FileNotFoundError:
            raise
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise WorkspaceError("Refused symlink or reparse point") from exc
            raise
        try:
            win_assert_contained(root_handle, logical_path, fd=fd)
            return _read_verified_fd(fd, logical_path, cap, protected_files)
        finally:
            os.close(fd)

    base_fd = root_handle.root_fd
    if base_fd is None:
        raise FileNotFoundError(errno.ENOENT, "Workspace does not exist", str(logical_path))

    dir_fd = walk_parent_fd(base_fd, parent_parts)
    fd = -1
    try:
        try:
            fd = os.open(leaf, _READ_FLAGS, dir_fd=dir_fd)
        except FileNotFoundError:
            raise
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):
                raise WorkspaceError(f"Refused unsafe file: {leaf}") from exc
            raise
        return _read_verified_fd(fd, logical_path, cap, protected_files)
    finally:
        if fd >= 0:
            os.close(fd)
        if dir_fd != base_fd:
            os.close(dir_fd)


def _read_verified_fd(fd: int, logical_path: Path, cap: int, protected_files: Sequence[Path | None]) -> bytes:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise WorkspaceError("Refused non-regular file")
    if info.st_nlink != 1:
        raise WorkspaceError("Refused hard-linked file")
    if _is_protected(logical_path, protected_files, fd=fd):
        raise WorkspaceError("Refused protected file")
    if info.st_size > cap:
        raise WorkspaceFileTooLargeError(f"file holds more than {cap} bytes")
    chunks: list[bytes] = []
    remaining = cap + 1
    while remaining > 0:
        chunk = os.read(fd, remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    data = b"".join(chunks)
    if len(data) > cap:
        raise WorkspaceFileTooLargeError(f"file holds more than {cap} bytes")
    return data


def sha256_regular_file_safe(
    root_handle: RootHandle,
    rel_path: str | Path,
    protected_files: Sequence[Path | None] = (),
    *,
    max_bytes: int | None = None,
    chunk_size: int = 65536,
) -> tuple[str, int]:
    """Stream SHA-256 of a regular, singly linked, non-protected file inside `root_handle`."""
    parts = _split_rel_path(rel_path)
    parent_parts, leaf = parts[:-1], parts[-1]
    logical_path = root_handle.root.joinpath(*parts)

    if sys.platform == "win32":
        if not root_handle.exists:
            raise FileNotFoundError(errno.ENOENT, "Workspace does not exist", str(logical_path))
        win_assert_contained(root_handle, logical_path)
        try:
            fd = win_open_readonly(logical_path)
        except FileNotFoundError:
            raise
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise WorkspaceError("Refused symlink or reparse point") from exc
            raise
        try:
            win_assert_contained(root_handle, logical_path, fd=fd)
            return _hash_verified_fd(fd, logical_path, protected_files, max_bytes=max_bytes, chunk_size=chunk_size)
        finally:
            os.close(fd)

    base_fd = root_handle.root_fd
    if base_fd is None:
        raise FileNotFoundError(errno.ENOENT, "Workspace does not exist", str(logical_path))

    dir_fd = walk_parent_fd(base_fd, parent_parts)
    fd = -1
    try:
        try:
            fd = os.open(leaf, _READ_FLAGS, dir_fd=dir_fd)
        except FileNotFoundError:
            raise
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENXIO, errno.EISDIR):
                raise WorkspaceError(f"Refused unsafe file: {leaf}") from exc
            raise
        return _hash_verified_fd(fd, logical_path, protected_files, max_bytes=max_bytes, chunk_size=chunk_size)
    finally:
        if fd >= 0:
            os.close(fd)
        if dir_fd != base_fd:
            os.close(dir_fd)


def _hash_verified_fd(
    fd: int,
    logical_path: Path,
    protected_files: Sequence[Path | None],
    *,
    max_bytes: int | None,
    chunk_size: int,
) -> tuple[str, int]:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise WorkspaceError("Refused non-regular file")
    if info.st_nlink != 1:
        raise WorkspaceError("Refused hard-linked file")
    if _is_protected(logical_path, protected_files, fd=fd):
        raise WorkspaceError("Refused protected file")
    if max_bytes is not None and info.st_size > max_bytes:
        raise WorkspaceFileTooLargeError(f"file holds more than {max_bytes} bytes")
    h = hashlib.sha256()
    total = 0
    while True:
        chunk = os.read(fd, chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if max_bytes is not None and total > max_bytes:
            raise WorkspaceFileTooLargeError(f"file holds more than {max_bytes} bytes")
        h.update(chunk)
    return h.hexdigest(), total


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        written += os.write(fd, view[written:])


def write_file_atomic_safe(
    root_handle: RootHandle,
    rel_path: str | Path,
    data: bytes,
    protected_files: Sequence[Path | None] = (),
    *,
    create_parents: bool = False,
    exclusive: bool = False,
) -> None:
    """Atomically write `data` to `rel_path` inside `root_handle`, refusing symlinks, hard links, and protected files."""
    parts = _split_rel_path(rel_path)
    parent_parts, leaf = parts[:-1], parts[-1]
    logical_path = root_handle.root.joinpath(*parts)

    if sys.platform == "win32":
        write_file_atomic_win32(
            root_handle,
            logical_path,
            data,
            protected_files,
            is_protected=_is_protected,
            write_all=_write_all,
            create_parents=create_parents,
            exclusive=exclusive,
        )
        return

    base_fd = root_handle.root_fd
    if base_fd is None:
        if not create_parents:
            raise FileNotFoundError(errno.ENOENT, "Workspace does not exist", str(logical_path))
        base_fd = root_handle.ensure_root()
        assert base_fd is not None

    dir_fd = walk_parent_fd(base_fd, parent_parts, create_parents=create_parents)
    tmp_name: str | None = None
    try:
        _check_existing_leaf_posix(dir_fd, leaf, logical_path, protected_files, exclusive=exclusive)
        tmp_name, tmp_fd = _create_temp_posix(dir_fd)
        try:
            _write_all(tmp_fd, data)
            os.fsync(tmp_fd)
        finally:
            os.close(tmp_fd)
        if exclusive:
            if os.link in os.supports_follow_symlinks:
                os.link(tmp_name, leaf, src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False)
            else:
                os.link(tmp_name, leaf, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            os.unlink(tmp_name, dir_fd=dir_fd)
            tmp_name = None
        else:
            os.replace(tmp_name, leaf, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            tmp_name = None
    finally:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
        if dir_fd != base_fd:
            os.close(dir_fd)


def _check_existing_leaf_posix(
    dir_fd: int, leaf: str, logical_path: Path, protected_files: Sequence[Path | None], *, exclusive: bool
) -> None:
    try:
        st = os.lstat(leaf, dir_fd=dir_fd)
    except FileNotFoundError:
        return
    if exclusive:
        raise FileExistsError(errno.EEXIST, "Target file already exists", leaf)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise WorkspaceError(f"Refused overwriting non-regular target: {leaf}")
    if st.st_nlink != 1:
        raise WorkspaceError(f"Refused overwriting hard-linked target: {leaf}")
    check_fd = os.open(leaf, _READ_FLAGS, dir_fd=dir_fd)
    try:
        info = os.fstat(check_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise WorkspaceError(f"Refused overwriting unsafe target: {leaf}")
        if _is_protected(logical_path, protected_files, fd=check_fd):
            raise WorkspaceError("Refused overwriting protected file")
    finally:
        os.close(check_fd)


def _create_temp_posix(dir_fd: int) -> tuple[str, int]:
    for _ in range(32):
        name = f".write-{secrets.token_hex(6)}.tmp"
        try:
            fd = os.open(name, _TEMP_FLAGS, 0o600, dir_fd=dir_fd)
            return name, fd
        except FileExistsError:
            continue
    raise WorkspaceError("Could not allocate temporary file")


def verify_dir_tree_safe(
    root_handle: RootHandle,
    rel_dir: str | Path = ".",
    protected_files: Sequence[Path | None] = (),
) -> None:
    """Recursively verify every entry under `rel_dir` is a safe regular file or directory."""
    parts = _split_rel_path(rel_dir, allow_root=True)
    target_path = root_handle.root.joinpath(*parts)

    if sys.platform == "win32":
        if not root_handle.exists:
            raise FileNotFoundError(errno.ENOENT, "Directory does not exist", str(target_path))
        win_assert_contained(root_handle, target_path, check_target=True)
        os.lstat(target_path)
        verify_tree_win32(root_handle, target_path, protected_files, is_protected=_is_protected)
        return

    base_fd = root_handle.root_fd
    if base_fd is None:
        raise FileNotFoundError(errno.ENOENT, "Workspace does not exist", str(target_path))

    dir_fd = walk_parent_fd(base_fd, parts)
    try:
        _verify_tree_posix(dir_fd, target_path, protected_files)
    finally:
        if dir_fd != base_fd:
            os.close(dir_fd)


def _verify_tree_posix(dir_fd: int, logical_dir: Path, protected_files: Sequence[Path | None]) -> None:
    for entry in os.listdir(dir_fd):
        entry_path = logical_dir / entry
        st = os.lstat(entry, dir_fd=dir_fd)
        if stat.S_ISLNK(st.st_mode):
            raise WorkspaceError(f"Refused symlink in tree: {entry}")
        if stat.S_ISDIR(st.st_mode):
            child_fd = open_dir_nofollow(entry, dir_fd=dir_fd)
            try:
                _verify_tree_posix(child_fd, entry_path, protected_files)
            finally:
                os.close(child_fd)
        elif stat.S_ISREG(st.st_mode):
            try:
                fd = os.open(entry, _READ_FLAGS, dir_fd=dir_fd)
            except OSError as exc:
                raise WorkspaceError(f"Refused unsafe file in tree: {entry}") from exc
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise WorkspaceError(f"Refused hard-linked or non-regular file in tree: {entry}")
                if _is_protected(entry_path, protected_files, fd=fd):
                    raise WorkspaceError(f"Refused protected file in tree: {entry}")
            finally:
                os.close(fd)
        else:
            raise WorkspaceError(f"Refused non-regular entry in tree: {entry}")
