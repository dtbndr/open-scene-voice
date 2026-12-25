"""MCP workspace confinement and safe file helper tests (P0/P1 security rules)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from scenevoice.mcp.workspace import (
    MAX_TEXT_BYTES,
    McpWorkspace,
    validate_relative_path,
    verify_workspace_tree,
    workspace_list,
    workspace_read_text,
    workspace_sha256_files,
    workspace_write_json,
    workspace_write_script,
)
from scenevoice.runtime import (
    RootHandle,
    WorkspaceError,
    WorkspaceFileTooLargeError,
    WorkspaceKeyFileError,
)


def _open_root(path: Path) -> RootHandle:
    return RootHandle.open(Path(os.path.realpath(path)))


# ---------------------------------------------------------------------------
# P0: workspace overlap with key_file or tools_file (key leak)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overlap_kind", "create_target"),
    [
        pytest.param("key_file_present", True, id="p0-key-leak-key-file-present"),
        pytest.param("key_file_absent", False, id="p0-key-leak-key-file-absent"),
        pytest.param("tools_file_present", True, id="p0-key-leak-tools-file-present"),
        pytest.param("tools_file_absent", False, id="p0-key-leak-tools-file-absent"),
    ],
)
def test_open_workspace_rejects_protected_file_overlap(
    tmp_path: Path, overlap_kind: str, create_target: bool
) -> None:
    """P0 (key leak): workspace root overlapping key_file or tools_file is rejected."""
    ws = tmp_path / "ws"
    ws.mkdir()
    target = ws / ("keys.env" if overlap_kind.startswith("key_") else "tools.env")
    if create_target:
        target.write_text("SECRET=1\n", encoding="utf-8")

    kwargs = {"key_file": target} if overlap_kind.startswith("key_") else {"tools_file": target}
    with pytest.raises(WorkspaceKeyFileError):
        McpWorkspace.open(ws, **kwargs)


def test_open_workspace_allows_disjoint_protected_files(tmp_path: Path) -> None:
    """Positive control (P0): disjoint workspace, key_file, and tools_file open cleanly."""
    ws = tmp_path / "ws"
    ws.mkdir()
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    with McpWorkspace.open(ws, key_file=cfg / "keys.env", tools_file=cfg / "tools.env") as opened:
        assert opened.root == Path(os.path.realpath(ws))
        assert opened.root_handle.exists is True


# ---------------------------------------------------------------------------
# P0: path validation rejects escapes and unsafe inputs (read/write outside workspace)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_path",
    [
        pytest.param("/etc/passwd", id="p0-outside-workspace-posix-abs"),
        pytest.param("~/secret.md", id="p0-outside-workspace-tilde"),
        pytest.param("../escape.md", id="p0-outside-workspace-dotdot"),
        pytest.param("sub/../../escape.md", id="p0-outside-workspace-nested-dotdot"),
        pytest.param("bad\x00name.md", id="p0-outside-workspace-nul-byte"),
        pytest.param("C:\\temp\\escape.md", id="p0-outside-workspace-win-drive"),
        pytest.param("\\\\server\\share\\escape.md", id="p0-outside-workspace-win-unc"),
    ],
)
def test_validate_relative_path_rejects_escape_inputs(tmp_path: Path, bad_path: str) -> None:
    """P0 (read/write outside workspace): invalid or escaping relative paths are rejected."""
    ws = tmp_path / "ws"
    ws.mkdir()
    with _open_root(ws) as handle:
        with pytest.raises(WorkspaceError):
            validate_relative_path(handle, bad_path)


def test_validate_relative_path_rejects_symlink_component(tmp_path: Path) -> None:
    """P0 (read/write outside workspace): symlink at any existing path component is rejected."""
    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    (outside / "secret.md").write_text("secret", encoding="utf-8")
    (ws / "link").symlink_to(outside)

    with _open_root(ws) as handle:
        with pytest.raises(WorkspaceError):
            validate_relative_path(handle, "link/secret.md")


def test_validate_relative_path_accepts_normal_nested_path(tmp_path: Path) -> None:
    """Positive control (P0): normal nested relative path validates to workspace path."""
    ws = tmp_path / "ws"
    ws.mkdir()
    with _open_root(ws) as handle:
        parts, logical = validate_relative_path(handle, "scripts/intro.md")
        assert parts == ("scripts", "intro.md")
        assert logical == handle.root / "scripts" / "intro.md"


# ---------------------------------------------------------------------------
# P0/P1: dir_fd-anchored file & tree guards, root swap, tools_file .md guard
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX hard link and FIFO semantics")
def test_read_rejects_hard_link_to_protected_file_and_fifo(tmp_path: Path) -> None:
    """P0 (key leak / read outside workspace): hard links and FIFOs are refused via dir_fd."""
    ws = tmp_path / "ws"
    cfg = tmp_path / "cfg"
    ws.mkdir()
    cfg.mkdir()
    key_file = cfg / "keys.env"
    key_file.write_text("API_KEY=secret\n", encoding="utf-8")
    os.link(key_file, ws / "leaked.md")
    os.mkfifo(ws / "pipe.md")

    with _open_root(ws) as handle:
        with pytest.raises(WorkspaceError):
            workspace_read_text(handle, "leaked.md", protected_files=(key_file,))
        with pytest.raises(WorkspaceError):
            workspace_read_text(handle, "pipe.md", protected_files=(key_file,))


def test_root_swap_with_symlink_before_write_is_rejected(tmp_path: Path) -> None:
    """P0 (write outside workspace): replacing workspace root with a symlink cannot write outside."""
    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    handle = _open_root(ws)
    try:
        ws.rmdir()
        ws.symlink_to(outside)
        with pytest.raises(WorkspaceError):
            workspace_write_script(handle, "escape.md", "# hi\n")
        assert not (outside / "escape.md").exists()
    finally:
        handle.close()


def test_absent_root_preplanted_symlink_before_first_write_is_rejected(tmp_path: Path) -> None:
    """P0 (write outside workspace): pre-planting a symlink at an absent root cannot write outside."""
    ws = tmp_path / "absent-ws"
    outside = tmp_path / "outside"
    outside.mkdir()
    handle = _open_root(ws)
    try:
        ws.symlink_to(outside)
        with pytest.raises(WorkspaceError):
            workspace_write_script(handle, "escape.md", "# hi\n")
        assert not (outside / "escape.md").exists()
    finally:
        handle.close()


def test_parent_symlink_during_write_cannot_escape_workspace(tmp_path: Path) -> None:
    """P0 (write outside workspace): symlinked parent directory is rejected on write."""
    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    (ws / "sub").symlink_to(outside)

    with _open_root(ws) as handle:
        with pytest.raises(WorkspaceError):
            workspace_write_script(handle, "sub/escape.md", "# hi\n")
        assert not (outside / "escape.md").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX hard link and FIFO semantics")
@pytest.mark.parametrize(
    "hazard",
    [
        pytest.param("symlink", id="p0-tree-guard-symlink"),
        pytest.param("hardlink", id="p0-tree-guard-hardlink"),
        pytest.param("fifo", id="p0-tree-guard-fifo"),
    ],
)
def test_verify_workspace_tree_rejects_unsafe_descendants(tmp_path: Path, hazard: str) -> None:
    """P0 (read/write outside workspace): unsafe descendants inside pack/design dir are rejected."""
    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    pack_dir = ws / "pack" / "nested"
    pack_dir.mkdir(parents=True)
    outside.mkdir()
    ext = outside / "ext.txt"
    ext.write_text("ext", encoding="utf-8")

    if hazard == "symlink":
        (pack_dir / "bad").symlink_to(ext)
    elif hazard == "hardlink":
        os.link(ext, pack_dir / "bad")
    else:
        os.mkfifo(pack_dir / "bad")

    with _open_root(ws) as handle:
        with pytest.raises(WorkspaceError):
            verify_workspace_tree(handle, "pack")


@pytest.mark.parametrize(
    "existing",
    [
        pytest.param(False, id="p1-tools-file-md-absent"),
        pytest.param(True, id="p1-tools-file-md-existing"),
    ],
)
def test_write_script_rejects_tools_file_md_overlap(tmp_path: Path, existing: bool) -> None:
    """P1 (key leak / protected file): SCENEVOICE_TOOLS_FILE=<workspace>/settings.md cannot be written via .md allowlist."""
    ws = tmp_path / "ws"
    ws.mkdir()
    tools_md = ws / "settings.md"
    if existing:
        tools_md.write_text("TOOLS=1\n", encoding="utf-8")

    with _open_root(ws) as handle:
        with pytest.raises(WorkspaceError):
            workspace_write_script(handle, "settings.md", "# overwrite\n", protected_files=(tools_md,))
        if existing:
            assert tools_md.read_text(encoding="utf-8") == "TOOLS=1\n"
        else:
            assert not tools_md.exists()


# ---------------------------------------------------------------------------
# P1: workspace_list, workspace_read_text, workspace_write_script, workspace_write_json, sha256
# ---------------------------------------------------------------------------


def test_workspace_list_returns_sorted_posix_entries(tmp_path: Path) -> None:
    """P1 (workspace contract): workspace_list returns sorted workspace-relative POSIX paths."""
    ws = tmp_path / "ws"
    (ws / "b_dir").mkdir(parents=True)
    (ws / "a.md").write_text("# a\n", encoding="utf-8")
    (ws / "b_dir" / "plan.json").write_text("{}", encoding="utf-8")
    (ws / "b_dir" / "notes.csv").write_text("a,b\n", encoding="utf-8")

    with _open_root(ws) as handle:
        assert workspace_list(handle) == ["a.md", "b_dir/notes.csv", "b_dir/plan.json"]
        assert workspace_list(handle, "b_dir") == ["b_dir/notes.csv", "b_dir/plan.json"]


def test_workspace_read_text_enforces_allowlist_and_cap(tmp_path: Path) -> None:
    """P1 (workspace read guard): allows .md/.json/.csv up to 512 KiB; rejects other extensions and oversized files."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "script.md").write_text("# hello\n", encoding="utf-8", newline="\n")
    (ws / "plan.json").write_text('{"ok":true}', encoding="utf-8", newline="\n")
    (ws / "marks.csv").write_text("a,b\n", encoding="utf-8", newline="\n")
    (ws / "secret.env").write_text("KEY=1\n", encoding="utf-8", newline="\n")
    (ws / "huge.md").write_bytes(b"a" * (MAX_TEXT_BYTES + 1))

    with _open_root(ws) as handle:
        assert workspace_read_text(handle, "script.md") == "# hello\n"
        assert workspace_read_text(handle, "plan.json") == '{"ok":true}'
        assert workspace_read_text(handle, "marks.csv") == "a,b\n"
        with pytest.raises(WorkspaceError):
            workspace_read_text(handle, "secret.env")
        with pytest.raises(WorkspaceFileTooLargeError):
            workspace_read_text(handle, "huge.md")


def test_validate_relative_path_rejects_non_directory_ancestor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 (workspace path guard): rejects paths traversing through an existing regular file, including Windows FileNotFoundError."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "file.md").write_text("# x\n", encoding="utf-8", newline="\n")

    real_lstat = os.lstat

    def _win_like_lstat(path: object, *args: object, **kwargs: object) -> os.stat_result:
        if os.fspath(path).endswith("child"):  # type: ignore[arg-type]
            raise FileNotFoundError("simulated Windows ERROR_PATH_NOT_FOUND")
        return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "lstat", _win_like_lstat)
    with _open_root(ws) as handle:
        with pytest.raises(WorkspaceError, match="Invalid path component"):
            validate_relative_path(handle, "file.md/child")


def test_workspace_write_script_and_json_create_parents_and_enforce_extensions(tmp_path: Path) -> None:
    """P1 (workspace write guard): writes .md / .json atomically with parent creation and rejects wrong extensions or oversized payloads."""
    ws = tmp_path / "fresh-ws"
    with _open_root(ws) as handle:
        rel_md = workspace_write_script(handle, "nested/ep1.md", "# Scene 1\n")
        assert rel_md == "nested/ep1.md"
        assert (ws / "nested" / "ep1.md").read_text(encoding="utf-8") == "# Scene 1\n"

        rel_json = workspace_write_json(handle, "plans/ep1.json", '{"scenes": []}')
        assert rel_json == "plans/ep1.json"
        assert (ws / "plans" / "ep1.json").read_text(encoding="utf-8") == '{"scenes": []}'

        with pytest.raises(WorkspaceError):
            workspace_write_script(handle, "nested/ep1.json", "{}")
        with pytest.raises(WorkspaceError):
            workspace_write_json(handle, "plans/ep1.md", "# no")
        with pytest.raises(WorkspaceFileTooLargeError):
            workspace_write_script(handle, "nested/big.md", "x" * (MAX_TEXT_BYTES + 1))


def test_workspace_sha256_files_is_deterministic_and_content_sensitive(tmp_path: Path) -> None:
    """P0 (paid call without confirm): streaming input-file SHA-256 handles >16 MiB files, is deterministic, enforces caps/guards, and changes on edit."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.md").write_text("alpha", encoding="utf-8")
    (ws / "b.json").write_text("beta", encoding="utf-8")
    large = ws / "long.wav"
    large.write_bytes(b"\x01" * (17 * 1024 * 1024))

    with _open_root(ws) as handle:
        d1 = workspace_sha256_files(handle, ["b.json", "a.md"])
        d2 = workspace_sha256_files(handle, ["a.md", "b.json"])
        assert len(d1) == 64
        assert d1 == d2

        d_large = workspace_sha256_files(handle, ["long.wav"])
        assert len(d_large) == 64

        with pytest.raises(WorkspaceFileTooLargeError):
            workspace_sha256_files(handle, ["long.wav"], max_bytes=1024)

        (ws / "a.md").write_text("alpha-edited", encoding="utf-8")
        d3 = workspace_sha256_files(handle, ["a.md", "b.json"])
        assert d3 != d1


# ---------------------------------------------------------------------------
# P0 (read outside workspace): Windows reparse-point & handle containment
# ---------------------------------------------------------------------------


def test_validate_relative_path_rejects_win32_reparse_point_component(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 (read outside workspace): validate_relative_path rejects Windows directory reparse points (NTFS junctions)."""
    import scenevoice.mcp.workspace as mcp_ws
    import scenevoice.runtime.root_handle as rh_mod

    ws = Path(os.path.realpath(tmp_path / "ws"))
    junction = ws / "junction"
    junction.mkdir(parents=True)
    (junction / "secret.md").write_text("secret", encoding="utf-8")
    (ws / "safe.md").write_text("safe", encoding="utf-8")

    def fake_is_reparse(path: Path) -> bool:
        return os.path.normcase(str(path)) == os.path.normcase(str(junction))

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(rh_mod, "win_is_reparse_point", fake_is_reparse)
    monkeypatch.setattr(mcp_ws, "win_is_reparse_point", fake_is_reparse, raising=False)

    with RootHandle.open(ws) as handle:
        parts, _ = validate_relative_path(handle, "safe.md")
        assert parts == ("safe.md",)
        with pytest.raises(WorkspaceError):
            validate_relative_path(handle, "junction/secret.md")


def test_workspace_list_win32_rejects_reparse_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 (read outside workspace): win32 workspace_list rejects rel_dir when it is a Windows reparse point."""
    import scenevoice.mcp.workspace as mcp_ws
    import scenevoice.runtime._win_file_io as wio_mod
    import scenevoice.runtime.root_handle as rh_mod

    ws = Path(os.path.realpath(tmp_path / "ws"))
    junction = ws / "junction"
    junction.mkdir(parents=True)
    (junction / "secret.md").write_text("secret", encoding="utf-8")

    def fake_is_reparse(path: Path) -> bool:
        return os.path.normcase(str(path)) == os.path.normcase(str(junction))

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(rh_mod, "win_is_reparse_point", fake_is_reparse)
    monkeypatch.setattr(wio_mod, "win_is_reparse_point", fake_is_reparse)
    monkeypatch.setattr(mcp_ws, "win_is_reparse_point", fake_is_reparse, raising=False)
    monkeypatch.setattr(mcp_ws, "win_assert_contained", wio_mod.win_assert_contained, raising=False)

    with RootHandle.open(ws) as handle:
        with pytest.raises(WorkspaceError):
            workspace_list(handle, "junction")


def test_workspace_list_win32_skips_junction_and_escaped_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 (read outside workspace): win32 workspace_list skips child directory junctions and files resolving outside workspace."""
    import scenevoice.mcp.workspace as mcp_ws
    import scenevoice.runtime._win_file_io as wio_mod
    import scenevoice.runtime.root_handle as rh_mod

    ws = Path(os.path.realpath(tmp_path / "ws"))
    outside = Path(os.path.realpath(tmp_path / "outside"))
    junction = ws / "junction"
    junction.mkdir(parents=True)
    outside.mkdir()
    (junction / "secret.md").write_text("secret", encoding="utf-8")
    safe_file = ws / "safe.md"
    safe_file.write_text("safe", encoding="utf-8")
    escaped_file = ws / "escaped.md"
    escaped_file.write_text("escaped", encoding="utf-8")

    def fake_is_reparse(path: Path) -> bool:
        return os.path.normcase(str(path)) == os.path.normcase(str(junction))

    fd_to_path: dict[int, Path] = {}

    def fake_open_readonly(path: Path) -> int:
        fd = os.open(path, os.O_RDONLY)
        fd_to_path[fd] = path
        return fd

    def fake_final_path(fd: int) -> Path:
        opened = fd_to_path[fd]
        if opened == escaped_file:
            return outside / "escaped.md"
        return opened

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(rh_mod, "win_is_reparse_point", fake_is_reparse)
    monkeypatch.setattr(wio_mod, "win_is_reparse_point", fake_is_reparse)
    monkeypatch.setattr(wio_mod, "win_final_path_by_handle", fake_final_path)
    monkeypatch.setattr(mcp_ws, "win_is_reparse_point", fake_is_reparse, raising=False)
    monkeypatch.setattr(mcp_ws, "win_open_readonly", fake_open_readonly, raising=False)
    monkeypatch.setattr(mcp_ws, "win_assert_contained", wio_mod.win_assert_contained, raising=False)

    with RootHandle.open(ws) as handle:
        assert workspace_list(handle) == ["safe.md"]


def test_workspace_list_win32_lists_files_when_scandir_stat_reports_nlink_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 (read outside workspace / Windows parity): win32 workspace_list uses fstat(fd).st_nlink, not scandir WIN32_FIND_DATA st_nlink==0."""
    import scenevoice.mcp.workspace as mcp_ws
    import scenevoice.runtime._win_file_io as wio_mod
    import scenevoice.runtime.root_handle as rh_mod

    ws = Path(os.path.realpath(tmp_path / "ws"))
    ws.mkdir(parents=True)
    safe_file = ws / "safe.md"
    safe_file.write_text("safe", encoding="utf-8")

    real_scandir = os.scandir

    class _WinDirEntry:
        def __init__(self, inner: os.DirEntry[str]) -> None:
            self._inner = inner
            self.name = inner.name
            self.path = inner.path

        def is_symlink(self) -> bool:
            return self._inner.is_symlink()

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:
            return self._inner.is_dir(follow_symlinks=follow_symlinks)

        def is_file(self, *, follow_symlinks: bool = True) -> bool:
            return self._inner.is_file(follow_symlinks=follow_symlinks)

        def stat(self, *, follow_symlinks: bool = True) -> object:
            st = self._inner.stat(follow_symlinks=follow_symlinks)
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, 0, st.st_uid, st.st_gid, st.st_size, st.st_atime, st.st_mtime, st.st_ctime))

    class _FakeScandir:
        def __init__(self, path: os.PathLike[str] | str) -> None:
            self._it = real_scandir(path)

        def __iter__(self):
            return (_WinDirEntry(e) for e in self._it)

    fd_to_path: dict[int, Path] = {}

    def fake_open_readonly(path: Path) -> int:
        fd = os.open(path, os.O_RDONLY)
        fd_to_path[fd] = path
        return fd

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "scandir", lambda p: _FakeScandir(p))
    monkeypatch.setattr(rh_mod, "win_is_reparse_point", lambda _p: False)
    monkeypatch.setattr(wio_mod, "win_is_reparse_point", lambda _p: False)
    monkeypatch.setattr(wio_mod, "win_final_path_by_handle", lambda fd: fd_to_path[fd])
    monkeypatch.setattr(mcp_ws, "win_is_reparse_point", lambda _p: False, raising=False)
    monkeypatch.setattr(mcp_ws, "win_open_readonly", fake_open_readonly, raising=False)
    monkeypatch.setattr(mcp_ws, "win_assert_contained", wio_mod.win_assert_contained, raising=False)

    with RootHandle.open(ws) as handle:
        assert workspace_list(handle) == ["safe.md"]
