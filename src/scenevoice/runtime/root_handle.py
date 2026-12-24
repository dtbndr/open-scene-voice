from __future__ import annotations

import errno
import os
import stat
import sys
from pathlib import Path
from types import TracebackType

from ._win_open import win_is_reparse_point
from .workspace import WorkspaceError

DIR_FLAGS = (
    getattr(os, "O_RDONLY", 0)
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
)


def open_dir_nofollow(name: str, *, dir_fd: int) -> int:
    try:
        return os.open(name, DIR_FLAGS, dir_fd=dir_fd)
    except FileNotFoundError:
        raise
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise WorkspaceError(f"Refused unsafe directory component: {name}") from exc
        raise


def walk_parent_fd(base_fd: int, parent_parts: tuple[str, ...], *, create_parents: bool = False) -> int:
    cur_fd = base_fd
    try:
        for part in parent_parts:
            try:
                nxt_fd = open_dir_nofollow(part, dir_fd=cur_fd)
            except FileNotFoundError:
                if not create_parents:
                    raise
                try:
                    os.mkdir(part, 0o755, dir_fd=cur_fd)
                except FileExistsError:
                    pass
                nxt_fd = open_dir_nofollow(part, dir_fd=cur_fd)
            if cur_fd != base_fd:
                os.close(cur_fd)
            cur_fd = nxt_fd
        return cur_fd
    except BaseException:
        if cur_fd != base_fd:
            os.close(cur_fd)
        raise


class RootHandle:
    """dir_fd-anchored workspace handle (POSIX) with Windows reparse-point fallback."""

    def __init__(
        self,
        root: Path,
        *,
        root_fd: int | None = None,
        root_identity: tuple[int, int] | None = None,
        anchor_fd: int | None = None,
        pending_parts: tuple[str, ...] = (),
        canonical_root: str | None = None,
    ) -> None:
        self._root = root
        self._root_fd = root_fd
        self._root_identity = root_identity
        self._anchor_fd = anchor_fd
        self._pending_parts = pending_parts
        self._canonical_root = canonical_root

    @classmethod
    def open(cls, root: Path) -> RootHandle:
        if not root.is_absolute():
            raise WorkspaceError("Workspace root must be an absolute path")
        if sys.platform == "win32":
            return cls._open_win32(root)
        return cls._open_posix(root)

    @classmethod
    def _open_win32(cls, root: Path) -> RootHandle:
        cur = Path(root.anchor)
        pending: list[str] = []
        missing = False
        for part in root.parts[1:]:
            cur = cur / part
            if missing:
                pending.append(part)
                continue
            if win_is_reparse_point(cur):
                raise WorkspaceError(f"Refused unsafe workspace path component: {part}")
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                missing = True
                pending.append(part)
                continue
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                raise WorkspaceError(f"Refused unsafe workspace path component: {part}")
        if missing:
            return cls(root, pending_parts=tuple(pending))
        st = os.lstat(root)
        return cls(
            root,
            root_identity=(st.st_dev, st.st_ino),
            canonical_root=os.path.normcase(os.path.realpath(root)),
        )

    @classmethod
    def _open_posix(cls, root: Path) -> RootHandle:
        parts = tuple(p for p in root.parts if p not in ("", "/"))
        cur_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            for idx, part in enumerate(parts):
                try:
                    nxt_fd = open_dir_nofollow(part, dir_fd=cur_fd)
                except FileNotFoundError:
                    return cls(root, anchor_fd=cur_fd, pending_parts=parts[idx:])
                os.close(cur_fd)
                cur_fd = nxt_fd
            st = os.fstat(cur_fd)
            return cls(root, root_fd=cur_fd, root_identity=(st.st_dev, st.st_ino))
        except BaseException:
            os.close(cur_fd)
            raise

    @property
    def root(self) -> Path:
        return self._root

    @property
    def canonical_root(self) -> str | None:
        return self._canonical_root

    @property
    def exists(self) -> bool:
        if sys.platform == "win32":
            return self._root_identity is not None and self._root.is_dir()
        return self._root_fd is not None

    @property
    def root_fd(self) -> int | None:
        return self._root_fd

    @property
    def root_identity(self) -> tuple[int, int] | None:
        return self._root_identity

    @property
    def anchor_fd(self) -> int | None:
        return self._anchor_fd

    @property
    def pending_parts(self) -> tuple[str, ...]:
        return self._pending_parts

    def ensure_root(self) -> int | None:
        """Create any pending workspace directory segments safely and promote to pinned root_fd."""
        if sys.platform == "win32":
            cur = Path(self._root.anchor)
            for part in self._root.parts[1:]:
                cur = cur / part
                if win_is_reparse_point(cur):
                    raise WorkspaceError(f"Refused unsafe workspace path component: {part}")
                try:
                    st = os.lstat(cur)
                except FileNotFoundError:
                    cur.mkdir(mode=0o755)
                    st = os.lstat(cur)
                if win_is_reparse_point(cur) or stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                    raise WorkspaceError(f"Refused unsafe workspace path component: {part}")
            st = os.lstat(self._root)
            self._root_identity = (st.st_dev, st.st_ino)
            self._canonical_root = os.path.normcase(os.path.realpath(self._root))
            self._pending_parts = ()
            return None

        if self._root_fd is not None:
            return self._root_fd
        if self._anchor_fd is None:
            raise WorkspaceError("Workspace handle is closed")
        new_fd = walk_parent_fd(self._anchor_fd, self._pending_parts, create_parents=True)
        old_anchor = self._anchor_fd
        st = os.fstat(new_fd)
        self._root_fd = new_fd
        self._root_identity = (st.st_dev, st.st_ino)
        self._anchor_fd = None
        self._pending_parts = ()
        if old_anchor != new_fd:
            os.close(old_anchor)
        return self._root_fd

    def verify_identity(self) -> None:
        """Verify workspace root (or absent root's pending segments) has no symlinks/reparse points and matches pinned identity."""
        if self._root_identity is None:
            if sys.platform == "win32":
                cur = Path(self._root.anchor)
                for part in self._root.parts[1:]:
                    cur = cur / part
                    if win_is_reparse_point(cur):
                        raise WorkspaceError(f"Workspace path component is a reparse point: {part}")
                    try:
                        st = os.lstat(cur)
                    except FileNotFoundError:
                        return
                    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                        raise WorkspaceError("Workspace root was replaced by an unsafe entry")
                return
            if self._anchor_fd is None:
                raise WorkspaceError("Workspace handle is closed")
            cur_fd = self._anchor_fd
            try:
                for part in self._pending_parts:
                    try:
                        nxt_fd = open_dir_nofollow(part, dir_fd=cur_fd)
                    except FileNotFoundError:
                        return
                    if cur_fd != self._anchor_fd:
                        os.close(cur_fd)
                    cur_fd = nxt_fd
            finally:
                if cur_fd != self._anchor_fd:
                    os.close(cur_fd)
            return

        if sys.platform == "win32" and win_is_reparse_point(self._root):
            raise WorkspaceError("Workspace root is a reparse point")
        try:
            st = os.lstat(self._root)
        except OSError as exc:
            raise WorkspaceError("Workspace root is no longer accessible") from exc
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise WorkspaceError("Workspace root is not a real directory")
        if (st.st_dev, st.st_ino) != self._root_identity:
            raise WorkspaceError("Workspace root identity changed")

    def close(self) -> None:
        if self._root_fd is not None:
            fd, self._root_fd = self._root_fd, None
            os.close(fd)
        if self._anchor_fd is not None:
            fd, self._anchor_fd = self._anchor_fd, None
            os.close(fd)

    def __enter__(self) -> RootHandle:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
