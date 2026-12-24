from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from scenevoice.runtime.file_io import (
    RootHandle,
    read_regular_bytes_safe,
    verify_dir_tree_safe,
    write_file_atomic_safe,
)
from scenevoice.runtime.workspace import WorkspaceError, WorkspaceFileTooLargeError

_POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX dir_fd / symlink / FIFO test")


@_POSIX_ONLY
def test_p0_root_handle_pins_existing_root_and_verifies_identity(tmp_path: Path) -> None:
    """P0: RootHandle pins existing workspace via O_NOFOLLOW dir_fd and records (st_dev, st_ino)."""
    ws = tmp_path.resolve() / "workspace"
    ws.mkdir()
    expected_st = os.lstat(ws)

    with RootHandle.open(ws) as handle:
        assert handle.exists is True
        assert handle.root == ws
        assert handle.root_fd is not None
        assert handle.root_identity == (expected_st.st_dev, expected_st.st_ino)
        assert handle.anchor_fd is None
        assert handle.pending_parts == ()
        handle.verify_identity()


@_POSIX_ONLY
def test_security_read_write_outside_workspace_root_handle_detects_root_swap_to_symlink(tmp_path: Path) -> None:
    """P0 (security: read/write outside workspace): RootHandle.verify_identity rejects workspace swapped to an outside symlink."""
    base = tmp_path.resolve()
    ws = base / "workspace"
    ws.mkdir()
    outside = base / "outside"
    outside.mkdir()

    with RootHandle.open(ws) as handle:
        assert handle.root_fd is not None
        ws.rmdir()
        os.symlink(outside, ws)
        with pytest.raises(WorkspaceError):
            handle.verify_identity()


@_POSIX_ONLY
def test_p0_root_handle_absent_root_defers_creation_until_first_write(tmp_path: Path) -> None:
    """P0: Absent workspace pins ancestor anchor_fd + pending_parts, does not create on read, and creates on first write."""
    base = tmp_path.resolve()
    ws = base / "nested" / "SceneVoice"
    assert not ws.exists()

    with RootHandle.open(ws) as handle:
        assert handle.exists is False
        assert handle.root_fd is None
        assert handle.anchor_fd is not None
        assert handle.pending_parts == ("nested", "SceneVoice")

        with pytest.raises(FileNotFoundError):
            read_regular_bytes_safe(handle, "proj/script.md", cap=1024)
        assert not ws.exists()
        assert not (base / "nested").exists()

        write_file_atomic_safe(handle, "proj/script.md", b"hello", create_parents=True)
        assert handle.exists is True
        assert handle.root_fd is not None
        assert handle.anchor_fd is None
        assert handle.pending_parts == ()
        assert read_regular_bytes_safe(handle, "proj/script.md", cap=1024) == b"hello"


@_POSIX_ONLY
def test_security_write_outside_workspace_absent_root_preplanted_symlink_rejected(tmp_path: Path) -> None:
    """P0 (security: write outside workspace): Pre-planted symlink along absent workspace pending_parts is rejected with zero outside writes."""
    base = tmp_path.resolve()
    outside = base / "outside"
    outside.mkdir()
    ws = base / "nested" / "SceneVoice"

    with RootHandle.open(ws) as handle:
        assert handle.anchor_fd is not None
        os.symlink(outside, base / "nested")
        with pytest.raises(WorkspaceError):
            write_file_atomic_safe(handle, "proj/script.md", b"escape", create_parents=True)
        assert list(outside.iterdir()) == []


def test_p0_read_and_write_regular_bytes_safe_round_trip(tmp_path: Path) -> None:
    """P0: Safe atomic write + safe regular-file read round-trip inside workspace."""
    ws = tmp_path.resolve() / "ws"
    ws.mkdir()

    with RootHandle.open(ws) as handle:
        write_file_atomic_safe(handle, "proj/script.md", b"scene one\n", create_parents=True)
        got = read_regular_bytes_safe(handle, "proj/script.md", cap=1024)
        assert got == b"scene one\n"


@pytest.mark.parametrize("bad_path", ["../escape.txt", "proj/../../escape.txt", "/etc/hosts"])
def test_security_read_write_outside_workspace_traversal_rejected(tmp_path: Path, bad_path: str) -> None:
    """P0 (security: read/write outside workspace): Traversal and absolute relative paths are rejected."""
    ws = tmp_path.resolve() / "ws"
    ws.mkdir()

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            read_regular_bytes_safe(handle, bad_path, cap=1024)
        with pytest.raises(WorkspaceError):
            write_file_atomic_safe(handle, bad_path, b"x", create_parents=True)


@_POSIX_ONLY
def test_security_read_outside_workspace_symlink_rejected(tmp_path: Path) -> None:
    """P0 (security: read outside workspace): Leaf symlink and parent-dir symlink are refused via O_NOFOLLOW."""
    base = tmp_path.resolve()
    ws = base / "ws"
    ws.mkdir()
    outside_dir = base / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "secret.txt"
    outside_file.write_bytes(b"secret")

    os.symlink(outside_file, ws / "leaf_link.txt")
    os.symlink(outside_dir, ws / "dir_link")

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            read_regular_bytes_safe(handle, "leaf_link.txt", cap=1024)
        with pytest.raises(WorkspaceError):
            read_regular_bytes_safe(handle, "dir_link/secret.txt", cap=1024)


@_POSIX_ONLY
def test_p0_read_regular_bytes_safe_rejects_fifo_without_blocking(tmp_path: Path) -> None:
    """P0: Non-regular files (FIFO) are rejected immediately via O_NONBLOCK + S_ISREG check."""
    ws = tmp_path.resolve() / "ws"
    ws.mkdir()
    os.mkfifo(ws / "pipe.md")

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            read_regular_bytes_safe(handle, "pipe.md", cap=1024)


@_POSIX_ONLY
def test_security_read_write_outside_workspace_hard_link_rejected(tmp_path: Path) -> None:
    """P0 (security: read/write outside workspace): Hard-linked files (st_nlink != 1) are rejected on read and write."""
    base = tmp_path.resolve()
    ws = base / "ws"
    ws.mkdir()
    outside_file = base / "outside.txt"
    outside_file.write_bytes(b"original")
    os.link(outside_file, ws / "linked.txt")

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            read_regular_bytes_safe(handle, "linked.txt", cap=1024)
        with pytest.raises(WorkspaceError):
            write_file_atomic_safe(handle, "linked.txt", b"overwrite")
    assert outside_file.read_bytes() == b"original"


def test_security_key_leak_protected_files_rejected_on_read_and_write(tmp_path: Path) -> None:
    """P0 (security: key leak): Protected key_file and tools_file inodes are refused on read and write."""
    ws = tmp_path.resolve() / "ws"
    ws.mkdir()
    key_file = ws / "keys.env"
    tools_file = ws / "tools.env"
    key_file.write_bytes(b"ELEVENLABS_API_KEY=secret")
    tools_file.write_bytes(b"LOCAL_TTS_URL=http://127.0.0.1:8000")
    protected = (key_file, tools_file)

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            read_regular_bytes_safe(handle, "keys.env", cap=1024, protected_files=protected)
        with pytest.raises(WorkspaceError):
            read_regular_bytes_safe(handle, "tools.env", cap=1024, protected_files=protected)
        with pytest.raises(WorkspaceError):
            write_file_atomic_safe(handle, "keys.env", b"clobber", protected_files=protected)
        with pytest.raises(WorkspaceError):
            write_file_atomic_safe(handle, "tools.env", b"clobber", protected_files=protected)
    assert key_file.read_bytes() == b"ELEVENLABS_API_KEY=secret"
    assert tools_file.read_bytes() == b"LOCAL_TTS_URL=http://127.0.0.1:8000"


def test_p0_read_regular_bytes_safe_raises_on_cap_exceeded(tmp_path: Path) -> None:
    """P0: Reading a file larger than cap raises WorkspaceFileTooLargeError."""
    ws = tmp_path.resolve() / "ws"
    ws.mkdir()
    (ws / "big.md").write_bytes(b"0123456789")

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceFileTooLargeError):
            read_regular_bytes_safe(handle, "big.md", cap=5)


@_POSIX_ONLY
def test_security_write_outside_workspace_parent_symlink_rejected(tmp_path: Path) -> None:
    """P0 (security: write outside workspace): Replacing a parent directory with a symlink cannot escape workspace."""
    base = tmp_path.resolve()
    ws = base / "ws"
    ws.mkdir()
    outside = base / "outside"
    outside.mkdir()
    os.symlink(outside, ws / "proj")

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            write_file_atomic_safe(handle, "proj/script.md", b"escaped", create_parents=True)
    assert list(outside.iterdir()) == []


def test_p0_write_file_atomic_safe_exclusive_refuses_overwrite(tmp_path: Path) -> None:
    """P0: write_file_atomic_safe(exclusive=True) creates once and raises FileExistsError on existing target."""
    ws = tmp_path.resolve() / "ws"
    ws.mkdir()

    with RootHandle.open(ws) as handle:
        write_file_atomic_safe(handle, "beats.json", b'{"v":1}', exclusive=True)
        with pytest.raises(FileExistsError):
            write_file_atomic_safe(handle, "beats.json", b'{"v":2}', exclusive=True)
        assert read_regular_bytes_safe(handle, "beats.json", cap=1024) == b'{"v":1}'


def test_p0_verify_dir_tree_safe_raises_on_missing_dir(tmp_path: Path) -> None:
    """P0: verify_dir_tree_safe raises FileNotFoundError when target directory does not exist."""
    ws = tmp_path.resolve() / "ws"
    ws.mkdir()

    with RootHandle.open(ws) as handle:
        with pytest.raises(FileNotFoundError):
            verify_dir_tree_safe(handle, "missing")


@_POSIX_ONLY
@pytest.mark.parametrize(
    "hazard",
    ["symlink", "hard_link", "fifo", "protected_key_file", "protected_tools_file"],
)
def test_security_read_outside_workspace_verify_dir_tree_rejects_unsafe_descendants(
    tmp_path: Path, hazard: str
) -> None:
    """P0 (security: read outside workspace / key leak): verify_dir_tree_safe rejects unsafe descendants anywhere in tree."""
    base = tmp_path.resolve()
    ws = base / "ws"
    proj = ws / "proj" / "audio"
    proj.mkdir(parents=True)
    (proj / "001.wav").write_bytes(b"RIFF")

    outside = base / "outside.txt"
    outside.write_bytes(b"outside")
    protected: list[Path] = []

    if hazard == "symlink":
        os.symlink(outside, proj / "bad_link.wav")
    elif hazard == "hard_link":
        os.link(outside, proj / "bad_hard.wav")
    elif hazard == "fifo":
        os.mkfifo(proj / "bad_fifo")
    elif hazard == "protected_key_file":
        key = proj / "keys.env"
        key.write_bytes(b"k=v")
        protected.append(key)
    elif hazard == "protected_tools_file":
        tools = proj / "tools.env"
        tools.write_bytes(b"t=v")
        protected.append(tools)

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            verify_dir_tree_safe(handle, "proj", protected_files=protected)


@_POSIX_ONLY
def test_security_read_write_outside_workspace_absent_root_verify_identity_detects_pending_symlink(
    tmp_path: Path,
) -> None:
    """P0 (security: read/write outside workspace): verify_identity on absent RootHandle detects pre-planted symlink along pending_parts."""
    base = tmp_path.resolve()
    outside = base / "outside"
    (outside / "SceneVoice").mkdir(parents=True)
    ws = base / "nested" / "SceneVoice"

    with RootHandle.open(ws) as handle:
        assert handle.root_identity is None
        os.symlink(outside, base / "nested")
        with pytest.raises(WorkspaceError):
            handle.verify_identity()


def test_security_write_outside_workspace_win32_write_refuses_parent_reparse_before_mkdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 (security: write outside workspace): Windows write_file_atomic_safe refuses parent reparse point (incl. dangling) before mkdir."""
    import scenevoice.runtime._win_file_io as win_io_mod
    import scenevoice.runtime.file_io as file_io_mod
    import scenevoice.runtime.root_handle as rh_mod

    base = tmp_path.resolve()
    ws = base / "ws"
    ws.mkdir()
    outside = base / "outside"
    outside.mkdir()
    proj_junction = ws / "proj"
    os.symlink(outside, proj_junction)

    monkeypatch.setattr(rh_mod.sys, "platform", "win32")
    monkeypatch.setattr(file_io_mod.sys, "platform", "win32")
    monkeypatch.setattr(rh_mod, "win_is_reparse_point", lambda p: Path(p) == proj_junction)
    monkeypatch.setattr(win_io_mod, "win_is_reparse_point", lambda p: Path(p) == proj_junction)

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            write_file_atomic_safe(handle, "proj/sub/script.md", b"escape", create_parents=True)
    assert not (outside / "sub").exists()


def test_security_read_outside_workspace_win32_verify_dir_tree_checks_ancestor_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 (security: read outside workspace): Windows verify_dir_tree_safe rejects reparse point on ancestor of rel_dir."""
    import scenevoice.runtime._win_file_io as win_io_mod
    import scenevoice.runtime.file_io as file_io_mod
    import scenevoice.runtime.root_handle as rh_mod

    base = tmp_path.resolve()
    ws = base / "ws"
    ws.mkdir()
    outside_audio = base / "outside" / "audio"
    outside_audio.mkdir(parents=True)
    proj_junction = ws / "proj"
    os.symlink(base / "outside", proj_junction)

    monkeypatch.setattr(rh_mod.sys, "platform", "win32")
    monkeypatch.setattr(file_io_mod.sys, "platform", "win32")
    monkeypatch.setattr(rh_mod, "win_is_reparse_point", lambda p: Path(p) == proj_junction)
    monkeypatch.setattr(win_io_mod, "win_is_reparse_point", lambda p: Path(p) == proj_junction)

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            verify_dir_tree_safe(handle, "proj/audio")


def test_security_read_outside_workspace_win32_containment_uses_pinned_canonical_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 (security: read outside workspace): Windows win_assert_contained compares handle final path against pinned canonical root, not live realpath."""
    import scenevoice.runtime._win_file_io as win_io_mod
    import scenevoice.runtime.file_io as file_io_mod
    import scenevoice.runtime.root_handle as rh_mod

    base = tmp_path.resolve()
    ws = base / "ws"
    ws.mkdir()
    outside = base / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_bytes(b"top-secret")

    monkeypatch.setattr(rh_mod.sys, "platform", "win32")
    monkeypatch.setattr(file_io_mod.sys, "platform", "win32")
    monkeypatch.setattr(rh_mod, "win_is_reparse_point", lambda p: False)
    monkeypatch.setattr(win_io_mod, "win_is_reparse_point", lambda p: False)

    with RootHandle.open(ws) as handle:
        # Simulate ws being swapped to outside after RootHandle.open(ws)
        monkeypatch.setattr(file_io_mod, "win_open_readonly", lambda p: os.open(secret, os.O_RDONLY))
        monkeypatch.setattr(win_io_mod, "win_final_path_by_handle", lambda fd: secret)
        monkeypatch.setattr(win_io_mod.os.path, "realpath", lambda p: str(outside))
        with pytest.raises(WorkspaceError):
            read_regular_bytes_safe(handle, "secret.txt", cap=1024)
