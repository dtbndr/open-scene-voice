"""Workspace confinement and dir_fd-anchored file helpers for the MCP server."""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType

from scenevoice.runtime import (
    KEY_FILE_MESSAGE,
    RootHandle,
    WorkspaceError,
    WorkspaceFileTooLargeError,
    WorkspaceKeyFileError,
    is_key_file,
    key_file_overlap,
    read_regular_bytes_safe,
    real_root,
    sha256_regular_file_safe,
    verify_dir_tree_safe,
    win_assert_contained,
    win_is_reparse_point,
    win_open_readonly,
    write_file_atomic_safe,
)

MAX_TEXT_BYTES = 512 * 1024
READ_ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".md", ".json", ".csv"})
SCRIPT_ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".md"})
PLAN_ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".json"})

_DIR_FLAGS = (
    getattr(os, "O_RDONLY", 0)
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)
_READ_FLAGS = (
    getattr(os, "O_RDONLY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_CLOEXEC", 0)
)


class McpWorkspace:
    """Pinned workspace root with key_file and tools_file overlap protection."""

    def __init__(self, root_handle: RootHandle, protected_files: tuple[Path, ...] = ()) -> None:
        self.root_handle = root_handle
        self.protected_files = protected_files

    @classmethod
    def open(
        cls,
        workspace: Path,
        *,
        key_file: Path | None = None,
        tools_file: Path | None = None,
    ) -> McpWorkspace:
        protected = tuple(p for p in (key_file, tools_file) if p is not None)
        for pf in protected:
            if key_file_overlap(workspace, pf):
                raise WorkspaceKeyFileError(KEY_FILE_MESSAGE)
        resolved = real_root(workspace, key_file=key_file)
        if tools_file is not None and key_file_overlap(resolved, os.path.realpath(tools_file)):
            raise WorkspaceKeyFileError(KEY_FILE_MESSAGE)
        return cls(RootHandle.open(resolved), protected)

    @property
    def root(self) -> Path:
        return self.root_handle.root

    def close(self) -> None:
        self.root_handle.close()

    def __enter__(self) -> McpWorkspace:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def _is_protected_path(target: Path, protected_files: Sequence[Path | None]) -> bool:
    real_target = os.path.realpath(target)
    for pf in protected_files:
        if pf is None:
            continue
        if key_file_overlap(target, pf) or key_file_overlap(pf, target):
            return True
        real_pf = os.path.realpath(pf)
        if key_file_overlap(real_target, real_pf) or key_file_overlap(real_pf, real_target):
            return True
        if is_key_file(target, pf):
            return True
    return False


def validate_relative_path(
    root_handle: RootHandle,
    rel_path: str | Path,
    *,
    protected_files: Sequence[Path | None] = (),
    allow_root: bool = False,
) -> tuple[tuple[str, ...], Path]:
    """Validate a workspace-relative path against traversal, symlinks, escapes, and protected files."""
    root_handle.verify_identity()
    raw = str(rel_path)
    if not raw or "\x00" in raw:
        raise WorkspaceError("Invalid relative path")
    if raw.startswith("~") or raw.startswith("/") or raw.startswith("\\"):
        raise WorkspaceError("Path must be relative to workspace")
    if len(raw) >= 2 and raw[0].isalpha() and raw[1] == ":":
        raise WorkspaceError("Path must be relative to workspace")
    p = Path(raw)
    if p.is_absolute() or p.drive or p.root:
        raise WorkspaceError("Path must be relative to workspace")

    raw_parts = raw.replace("\\", "/").split("/")
    parts = tuple(part for part in raw_parts if part not in ("", "."))
    if any(part == ".." for part in parts):
        raise WorkspaceError("Path traversal outside workspace is forbidden")
    if not parts and not allow_root:
        raise WorkspaceError("Path must name a file inside workspace")

    cur = root_handle.root
    for idx, part in enumerate(parts):
        cur = cur / part
        if sys.platform == "win32" and win_is_reparse_point(cur):
            raise WorkspaceError(f"Refused symlink path component: {part}")
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            break
        except OSError as exc:
            raise WorkspaceError(f"Invalid path component: {part}") from exc
        if stat.S_ISLNK(st.st_mode):
            raise WorkspaceError(f"Refused symlink path component: {part}")
        if idx < len(parts) - 1 and not stat.S_ISDIR(st.st_mode):
            raise WorkspaceError(f"Invalid path component: {part}")

    logical = root_handle.root.joinpath(*parts)
    real_base = os.path.realpath(root_handle.root)
    real_target = os.path.realpath(logical)
    try:
        if os.path.commonpath([real_base, real_target]) != real_base:
            raise WorkspaceError("Path escapes workspace root")
    except ValueError as exc:
        raise WorkspaceError("Path escapes workspace root") from exc

    if _is_protected_path(logical, protected_files):
        raise WorkspaceError("Refused access to protected file")

    return parts, logical


def validate_writable_file_target(
    root_handle: RootHandle,
    rel_path: str | Path,
    *,
    protected_files: Sequence[Path | None] = (),
) -> tuple[tuple[str, ...], Path]:
    """Validate a workspace-relative file target is safe to write (no symlink/non-regular/hard-link leaf or unsafe ancestor)."""
    parts, logical = validate_relative_path(root_handle, rel_path, protected_files=protected_files)
    if sys.platform == "win32":
        if not root_handle.exists:
            return parts, logical
        cur = root_handle.root
        for part in parts[:-1]:
            cur = cur / part
            if win_is_reparse_point(cur):
                raise WorkspaceError(f"Refused symlink path component: {part}")
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                return parts, logical
            if stat.S_ISLNK(st.st_mode):
                raise WorkspaceError(f"Refused symlink path component: {part}")
            if not stat.S_ISDIR(st.st_mode):
                raise WorkspaceError(f"Refused unsafe directory component: {part}")
        if win_is_reparse_point(logical):
            raise WorkspaceError("Refused symlink target")
        try:
            st = os.lstat(logical)
        except FileNotFoundError:
            return parts, logical
        if stat.S_ISLNK(st.st_mode):
            raise WorkspaceError("Refused symlink target")
        if not stat.S_ISREG(st.st_mode):
            raise WorkspaceError("Refused overwriting non-regular target")
        if st.st_nlink != 1:
            raise WorkspaceError("Refused overwriting hard-linked target")
        return parts, logical

    base_fd = root_handle.root_fd
    if base_fd is None:
        return parts, logical

    cur_fd = base_fd
    try:
        for part in parts[:-1]:
            try:
                nxt_fd = _open_dir_nofollow(part, dir_fd=cur_fd)
            except FileNotFoundError:
                return parts, logical
            if cur_fd != base_fd:
                os.close(cur_fd)
            cur_fd = nxt_fd
        try:
            st = os.lstat(parts[-1], dir_fd=cur_fd)
        except FileNotFoundError:
            return parts, logical
        if stat.S_ISLNK(st.st_mode):
            raise WorkspaceError("Refused symlink target")
        if not stat.S_ISREG(st.st_mode):
            raise WorkspaceError("Refused overwriting non-regular target")
        if st.st_nlink != 1:
            raise WorkspaceError("Refused overwriting hard-linked target")
    finally:
        if cur_fd != base_fd:
            os.close(cur_fd)
    return parts, logical


def verify_workspace_tree(
    root_handle: RootHandle,
    rel_dir: str | Path = ".",
    *,
    protected_files: Sequence[Path | None] = (),
) -> None:
    """Recursively verify a workspace directory tree has no symlinks, hard links, special files, or protected files."""
    parts, _ = validate_relative_path(root_handle, rel_dir, protected_files=protected_files, allow_root=True)
    rel = "/".join(parts) if parts else "."
    verify_dir_tree_safe(root_handle, rel, protected_files=protected_files)


def _open_dir_nofollow(name: str, *, dir_fd: int) -> int:
    try:
        return os.open(name, _DIR_FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        raise
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise WorkspaceError(f"Refused unsafe directory component: {name}") from exc
        raise


def _walk_list_posix(
    dir_fd: int,
    prefix: tuple[str, ...],
    logical_dir: Path,
    protected_files: Sequence[Path | None],
    out: list[str],
) -> None:
    for entry in sorted(os.listdir(dir_fd)):
        st = os.lstat(entry, dir_fd=dir_fd)
        if stat.S_ISLNK(st.st_mode):
            continue
        entry_path = logical_dir / entry
        if stat.S_ISDIR(st.st_mode):
            child_fd = _open_dir_nofollow(entry, dir_fd=dir_fd)
            try:
                _walk_list_posix(child_fd, (*prefix, entry), entry_path, protected_files, out)
            finally:
                os.close(child_fd)
        elif stat.S_ISREG(st.st_mode):
            if st.st_nlink != 1 or _is_protected_path(entry_path, protected_files):
                continue
            try:
                fd = os.open(entry, _READ_FLAGS, dir_fd=dir_fd)
            except OSError:
                continue
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    continue
                if any(is_key_file(entry_path, pf, fd=fd) for pf in protected_files if pf is not None):
                    continue
            finally:
                os.close(fd)
            out.append("/".join((*prefix, entry)))


def _walk_list_win32(
    root_handle: RootHandle,
    directory: Path,
    prefix: tuple[str, ...],
    protected_files: Sequence[Path | None],
    out: list[str],
) -> None:
    for entry in sorted(os.scandir(directory), key=lambda e: e.name):
        entry_path = Path(entry.path)
        if win_is_reparse_point(entry_path) or entry.is_symlink():
            continue
        if entry.is_dir(follow_symlinks=False):
            _walk_list_win32(root_handle, entry_path, (*prefix, entry.name), protected_files, out)
        elif entry.is_file(follow_symlinks=False):
            if _is_protected_path(entry_path, protected_files):
                continue
            try:
                fd = win_open_readonly(entry_path)
            except OSError:
                continue
            try:
                try:
                    win_assert_contained(root_handle, entry_path, fd=fd)
                except WorkspaceError:
                    continue
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    continue
                if any(is_key_file(entry_path, pf, fd=fd) for pf in protected_files if pf is not None):
                    continue
            finally:
                os.close(fd)
            out.append("/".join((*prefix, entry.name)))


def workspace_list(
    root_handle: RootHandle,
    rel_dir: str | Path = ".",
    *,
    protected_files: Sequence[Path | None] = (),
) -> list[str]:
    """Return sorted workspace-relative POSIX paths of safe regular files under `rel_dir`."""
    parts, target = validate_relative_path(root_handle, rel_dir, protected_files=protected_files, allow_root=True)
    if not root_handle.exists:
        if not parts:
            return []
        raise FileNotFoundError(errno.ENOENT, "Directory does not exist", str(target))

    entries: list[str] = []
    if sys.platform == "win32":
        win_assert_contained(root_handle, target, check_target=bool(parts))
        if not target.is_dir():
            raise FileNotFoundError(errno.ENOENT, "Directory does not exist", str(target))
        _walk_list_win32(root_handle, target, parts, protected_files, entries)
        return sorted(entries)

    base_fd = root_handle.root_fd
    assert base_fd is not None
    cur_fd = base_fd
    try:
        for part in parts:
            nxt_fd = _open_dir_nofollow(part, dir_fd=cur_fd)
            if cur_fd != base_fd:
                os.close(cur_fd)
            cur_fd = nxt_fd
        _walk_list_posix(cur_fd, parts, target, protected_files, entries)
    finally:
        if cur_fd != base_fd:
            os.close(cur_fd)
    return sorted(entries)


def workspace_read_text(
    root_handle: RootHandle,
    rel_path: str | Path,
    *,
    protected_files: Sequence[Path | None] = (),
    max_bytes: int = MAX_TEXT_BYTES,
) -> str:
    """Read a regular, single-link, non-protected .md/.json/.csv file up to `max_bytes`."""
    parts, _ = validate_relative_path(root_handle, rel_path, protected_files=protected_files)
    if Path(parts[-1]).suffix.lower() not in READ_ALLOWED_EXTENSIONS:
        raise WorkspaceError("Refused reading file with disallowed extension")
    data = read_regular_bytes_safe(root_handle, "/".join(parts), max_bytes, protected_files=protected_files)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WorkspaceError("File is not valid UTF-8 text") from exc


def _write_workspace_text(
    root_handle: RootHandle,
    rel_path: str | Path,
    content: str,
    *,
    allowed_extensions: frozenset[str],
    protected_files: Sequence[Path | None],
    max_bytes: int,
) -> str:
    parts, _ = validate_relative_path(root_handle, rel_path, protected_files=protected_files)
    if Path(parts[-1]).suffix.lower() not in allowed_extensions:
        raise WorkspaceError("Refused writing file with disallowed extension")
    data = content.encode("utf-8")
    if len(data) > max_bytes:
        raise WorkspaceFileTooLargeError(f"file holds more than {max_bytes} bytes")
    rel = "/".join(parts)
    write_file_atomic_safe(root_handle, rel, data, protected_files=protected_files, create_parents=True)
    return rel


def workspace_write_script(
    root_handle: RootHandle,
    rel_path: str | Path,
    content: str,
    *,
    protected_files: Sequence[Path | None] = (),
    max_bytes: int = MAX_TEXT_BYTES,
) -> str:
    """Atomically write a UTF-8 .md script inside the workspace, creating parent directories safely."""
    return _write_workspace_text(
        root_handle,
        rel_path,
        content,
        allowed_extensions=SCRIPT_ALLOWED_EXTENSIONS,
        protected_files=protected_files,
        max_bytes=max_bytes,
    )


def workspace_write_json(
    root_handle: RootHandle,
    rel_path: str | Path,
    content: str,
    *,
    protected_files: Sequence[Path | None] = (),
    max_bytes: int = MAX_TEXT_BYTES,
) -> str:
    """Atomically write a UTF-8 .json plan file inside the workspace, creating parent directories safely."""
    return _write_workspace_text(
        root_handle,
        rel_path,
        content,
        allowed_extensions=PLAN_ALLOWED_EXTENSIONS,
        protected_files=protected_files,
        max_bytes=max_bytes,
    )


def workspace_sha256_files(
    root_handle: RootHandle,
    rel_paths: Sequence[str | Path],
    *,
    protected_files: Sequence[Path | None] = (),
    max_bytes: int | None = None,
) -> str:
    """Compute a deterministic dir_fd-anchored streaming SHA-256 digest over one or more workspace files."""
    normalized: set[str] = set()
    for rel_path in rel_paths:
        parts, _ = validate_relative_path(root_handle, rel_path, protected_files=protected_files)
        normalized.add("/".join(parts))

    digest = hashlib.sha256()
    for rel in sorted(normalized):
        file_digest, file_size = sha256_regular_file_safe(
            root_handle, rel, protected_files=protected_files, max_bytes=max_bytes
        )
        digest.update(f"{rel}\0{file_size}\0{file_digest}\0".encode())
    return digest.hexdigest()
