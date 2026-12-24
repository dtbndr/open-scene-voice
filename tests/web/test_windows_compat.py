import os
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from scenevoice.beats.write_out_file import write_out_file
from scenevoice.cli.main import main as cli_main
from scenevoice.web import (
    PortBusyError,
    WorkspaceError,
    bind_socket,
    open_regular_file,
    read_regular_bytes,
    resolve_workspace,
    run_opener,
    scrub_text,
    slugify_name,
    swap_beats,
)
from scenevoice.web.copy_file import copy_file
from scenevoice.web.running_child import RunningChild
from scenevoice.web.spawn_run import spawn_run
from scenevoice.web.stop_process_group import stop_process_group
from scenevoice.web.stop_signals import _stop_signals

# --- P0: Windows Job Object process-group lifecycle & SIGBREAK ---


def test_p0_win32_spawn_assigns_job_before_resuming_and_fails_cleanly_on_assign_error(monkeypatch, tmp_path):
    # P0: Windows child process tree must be assigned to a Job Object while suspended before resuming;
    # if assignment fails, kill child, close job handle, and raise OSError (never fall back to leader-only).
    events: list[str] = []
    spawn_mod = sys.modules["scenevoice.runtime.subprocess"]

    class FakePopen:
        def __init__(self, argv, **kwargs):
            events.append(f"popen:{kwargs.get('creationflags')}")
            self.pid = 4321
            self._handle = 999
            self.returncode = None

        def kill(self):
            events.append("proc.kill")
            self.returncode = 1

    monkeypatch.setattr(spawn_mod.sys, "platform", "win32")
    monkeypatch.setattr(spawn_mod.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(spawn_mod.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)

    monkeypatch.setattr(spawn_mod, "_create_kill_on_close_job", lambda: events.append("create_job") or 777)
    monkeypatch.setattr(spawn_mod, "_assign_process_to_job", lambda job, handle: events.append(f"assign:{job}:{handle}"))
    monkeypatch.setattr(spawn_mod, "_resume_process_threads", lambda pid: events.append(f"resume:{pid}"))
    monkeypatch.setattr(spawn_mod, "_close_handle", lambda h: events.append(f"close:{h}"))

    child = spawn_run(["python", "-V"], cwd=tmp_path, env={})
    assert events == ["create_job", f"popen:{0x200 | 0x4}", "assign:777:999", "resume:4321"]
    assert child._job_handle == 777

    # Failure path: assignment raises OSError -> proc.kill() + close(job_handle) + OSError, no resume
    events.clear()

    def fail_assign(job, handle):
        events.append("assign_fail")
        raise OSError("assign failed")

    monkeypatch.setattr(spawn_mod, "_assign_process_to_job", fail_assign)
    with pytest.raises(OSError, match="assign failed"):
        spawn_run(["python", "-V"], cwd=tmp_path, env={})
    assert events == ["create_job", f"popen:{0x200 | 0x4}", "assign_fail", "proc.kill", "close:777"]


def test_p0_win32_running_child_signals_ctrl_break_and_terminates_job_once(monkeypatch):
    # P0: Windows RunningChild sends CTRL_BREAK_EVENT on interrupt, terminates Job Object on kill/sweep,
    # and closes job_handle at most once without requiring SIGKILL.
    rc_mod = sys.modules["scenevoice.runtime.subprocess"]
    spg_mod = sys.modules["scenevoice.runtime.subprocess"]
    events: list[str] = []

    class FakeProc:
        def __init__(self):
            self.pid = 1234
            self.returncode = None

        def send_signal(self, sig):
            events.append(f"send_signal:{sig}")

        def poll(self):
            return self.returncode

        def kill(self):
            events.append("proc.kill")
            self.returncode = 1

    monkeypatch.setattr(rc_mod.sys, "platform", "win32")
    monkeypatch.setattr(rc_mod.signal, "CTRL_BREAK_EVENT", 1, raising=False)
    monkeypatch.setattr(spg_mod, "_SIGKILL", None)
    monkeypatch.setattr(rc_mod, "_SIGKILL", None)
    monkeypatch.setattr(rc_mod, "_terminate_job", lambda h: events.append(f"terminate_job:{h}") or True)
    monkeypatch.setattr(rc_mod, "_close_handle", lambda h: events.append(f"close:{h}"))

    proc = FakeProc()
    child = RunningChild(proc, job_handle=555)  # type: ignore[arg-type]
    stop_process_group(child, 0.01)
    assert events == ["send_signal:1", "terminate_job:555"]

    proc.returncode = 1
    assert child.wait() == 1
    assert events == ["send_signal:1", "terminate_job:555", "terminate_job:555", "close:555"]
    # Second wait/close does not double-close
    child._close_job()
    assert events.count("close:555") == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object live subprocess test")
def test_p0_win32_job_object_terminates_descendant_holding_pipes_open(tmp_path):
    # P0: On Windows, canceling a parent that spawned a descendant holding stdout/stderr open
    # terminates the entire process tree promptly via the Job Object.
    ready = tmp_path / "ready"
    script = (
        "import pathlib, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(ready)!r}).write_text(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    running = spawn_run([sys.executable, "-c", script], cwd=tmp_path, env=os.environ)
    waiter = threading.Thread(target=running.wait, daemon=True)
    waiter.start()
    deadline = time.monotonic() + 10.0
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists()
    stop_process_group(running, 0.2)
    waiter.join(timeout=10.0)
    assert not waiter.is_alive()
    assert running.proc.stdout is not None
    # If the descendant were still alive holding the pipe, read() would block.
    assert running.proc.stdout.read() == b""


def test_p1_stop_signals_registers_sigbreak_when_present(monkeypatch):
    # P1: Windows console close/Ctrl-Break delivers SIGBREAK; StopSignals must register it when available.
    mod = sys.modules["scenevoice.web.stop_signals"]
    fake_sigbreak = 21  # distinct from SIGINT/SIGTERM/SIGHUP
    monkeypatch.setattr(mod.signal, "SIGBREAK", fake_sigbreak, raising=False)
    sigs = _stop_signals()
    assert fake_sigbreak in sigs


# --- P0: Windows safe binary file I/O & swap_beats ---


def test_p0_swap_beats_falls_back_when_os_link_lacks_follow_symlinks(tmp_path, monkeypatch):
    # P0: On Windows, os.link is not in os.supports_follow_symlinks; swap_beats must guard follow_symlinks=False
    # and refuse a symlink candidate inside the else branch (write outside project).
    from beats_sidecar_helper import REVISION, put_candidate

    candidate = put_candidate(tmp_path)

    mod = sys.modules["scenevoice.web.swap_beats"]
    monkeypatch.setattr(mod.os, "supports_follow_symlinks", set())
    link_calls: list[tuple[Path, Path, dict[str, object]]] = []
    real_link = os.link

    def fake_link(src, dst, **kwargs):
        link_calls.append((Path(src), Path(dst), kwargs))
        return real_link(src, dst)

    monkeypatch.setattr(mod.os, "link", fake_link)
    assert swap_beats(tmp_path, candidate, REVISION, redo=False, key_file=None) is None
    assert len(link_calls) == 1
    assert link_calls[0][2] == {}


def test_p1_win_open_uses_windll_use_last_error_and_reads_get_last_error(monkeypatch, tmp_path):
    # P1: _win_open must use ctypes.WinDLL("kernel32", use_last_error=True) (never ctypes.windll.kernel32)
    # and read ctypes.get_last_error() directly for CreateFileW ERROR_FILE_EXISTS and GetFileInformationByHandle errors.
    import ctypes

    mod = sys.modules["scenevoice.runtime._win_open"]
    dll_calls: list[tuple[str, bool]] = []
    winerror_codes: list[int] = []
    closed: list[object] = []

    class FakeFn:
        def __init__(self, impl):
            self._impl = impl
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self._impl(*args)

    state = {"create_return": 0, "last_error": 80, "get_info_return": 0}

    class FakeKernel32:
        def __init__(self):
            self.CreateFileW = FakeFn(lambda *a: state["create_return"])
            self.GetFileInformationByHandle = FakeFn(lambda *a: state["get_info_return"])
            self.CloseHandle = FakeFn(lambda h: closed.append(h) or 1)

    def fake_windll(name, *, use_last_error=False):
        dll_calls.append((name, use_last_error))
        return FakeKernel32()

    def fake_winerror(code=None):
        winerror_codes.append(code)
        return OSError(code, f"winerr-{code}")

    monkeypatch.setattr(mod.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", fake_windll, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: state["last_error"], raising=False)
    monkeypatch.setattr(ctypes, "WinError", fake_winerror, raising=False)

    # 1. CREATE_NEW + ERROR_FILE_EXISTS (80) -> FileExistsError via WinDLL(..., use_last_error=True)
    with pytest.raises(FileExistsError):
        mod._win_open_handle(
            tmp_path / "out.txt",
            access=mod._GENERIC_WRITE,
            share=mod._FILE_SHARE_READ,
            disposition=mod._CREATE_NEW,
            flags=mod._FILE_ATTRIBUTE_NORMAL | mod._FILE_FLAG_OPEN_REPARSE_POINT,
        )
    assert dll_calls == [("kernel32", True)]

    # 2. GetFileInformationByHandle failure -> WinError(ctypes.get_last_error()) and handle closed
    state["create_return"] = 123
    state["last_error"] = 5
    state["get_info_return"] = 0
    with pytest.raises(OSError, match="winerr-5"):
        mod._win_open_handle(
            tmp_path / "in.txt",
            access=mod._GENERIC_READ,
            share=mod._FILE_SHARE_READ,
            disposition=mod._OPEN_EXISTING,
            flags=mod._FILE_FLAG_OPEN_REPARSE_POINT,
        )
    assert winerror_codes == [5]
    assert len(closed) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows NTFS symlink/reparse-point open-time test")
def test_p0_win32_open_and_read_refuse_ntfs_symlink_and_preserve_binary_bytes(tmp_path):
    # P0: Security (read/write outside project) — Windows open_regular_file, read_regular_bytes, copy_file,
    # and write_out_file refuse reparse points at open time and use O_BINARY (no CRLF translation).
    real = tmp_path / "real.bin"
    payload = b"line1\nline2\r\n\x00\x1aend"
    real.write_bytes(payload)
    assert read_regular_bytes(real, 1024) == payload

    fd_and_size = open_regular_file(real, 1024)
    assert fd_and_size is not None
    fd, size = fd_and_size
    try:
        assert size == len(payload)
        assert os.read(fd, 1024) == payload
    finally:
        os.close(fd)

    copied = tmp_path / "copied.bin"
    copy_file(real, copied)
    assert copied.read_bytes() == payload

    out = tmp_path / "out.txt"
    assert write_out_file(out, "a\nb", command="beats") is None
    assert out.read_bytes() == b"a\nb"

    link = tmp_path / "link.bin"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("NTFS symlink creation requires Developer Mode or elevated privileges")
    assert read_regular_bytes(link, 1024) is None
    assert open_regular_file(link, 1024) is None


# --- P0: Windows socket binding (SO_EXCLUSIVEADDRUSE + WSAEACCES) ---


def test_p0_win32_bind_socket_uses_exclusive_addr_use_and_maps_wsaeacces(monkeypatch):
    # P0: Windows bind_socket must set SO_EXCLUSIVEADDRUSE (never SO_REUSEADDR) and map WSAEACCES to PortBusyError.
    mod = sys.modules["scenevoice.web.bind_socket"]
    opts: list[tuple[int, int, int]] = []

    class FakeSocket:
        def setsockopt(self, level, optname, value):
            opts.append((level, optname, value))

        def bind(self, addr):
            raise OSError(10013, "WSAEACCES")

        def close(self):
            pass

    monkeypatch.setattr(mod.sys, "platform", "win32")
    monkeypatch.setattr(mod.socket, "SO_EXCLUSIVEADDRUSE", 9999, raising=False)
    monkeypatch.setattr(mod.socket, "socket", lambda *a, **k: FakeSocket())
    monkeypatch.setattr(mod.errno, "WSAEACCES", 10013, raising=False)

    with pytest.raises(PortBusyError):
        bind_socket(47615)
    assert opts == [(socket.SOL_SOCKET, 9999, 1)]


# --- P1: Explorer reveal via os.startfile on Windows ---


def test_p1_win32_run_opener_uses_startfile_for_explorer(monkeypatch):
    # P1: Windows Explorer reveal uses os.startfile and returns 0 (-1 on OSError).
    mod = sys.modules["scenevoice.web.run_opener"]
    started: list[str] = []
    monkeypatch.setattr(mod.sys, "platform", "win32")
    monkeypatch.setattr(mod.os, "startfile", lambda p: started.append(p), raising=False)

    assert run_opener(["explorer", r"C:\Users\you\SceneVoice\proj"]) == 0
    assert started == [r"C:\Users\you\SceneVoice\proj"]

    def fail_startfile(p):
        raise OSError("boom")

    monkeypatch.setattr(mod.os, "startfile", fail_startfile, raising=False)
    assert run_opener(["explorer", r"C:\Users\you\SceneVoice\proj"]) == -1


# --- P1: Reserved Windows device-name slugs ---


@pytest.mark.parametrize("name", ["con", "CON", "prn", "aux", "nul", "com1", "com9", "lpt1", "lpt9"])
def test_p1_slugify_name_suffixes_windows_reserved_device_names(name):
    # P1: Reserved Windows device names must be suffixed with -project so project creation cannot fail on Windows.
    assert slugify_name(name) == f"{name.lower()}-project"


def test_p1_slugify_name_leaves_non_reserved_names_unchanged():
    assert slugify_name("console") == "console"


# --- P1: Workspace error example & backslash path scrubbing ---


def test_p1_resolve_workspace_error_shows_posix_and_windows_examples(tmp_path):
    # P1: WorkspaceError example includes both /Users/ (release check) and a Windows path example.
    with pytest.raises(WorkspaceError) as caught:
        resolve_workspace({"SCENEVOICE_WORKSPACE": "relative/ws"}, home=tmp_path)
    msg = str(caught.value)
    assert "/Users/" in msg and r"C:\Users\\"[:-1] in msg


def test_p1_scrub_text_strips_windows_backslash_separator(tmp_path):
    # P1: Security (path leak) — scrub_text strips both "/" and "\\" after workspace/launch directories.
    ws = tmp_path / "ws"
    launch = tmp_path / "launch"
    ws.mkdir()
    launch.mkdir()
    text = f"err in {ws}\\sub\\file.txt and {launch}\\check.txt"
    result = scrub_text(text, project_dir=None, project_id=None, launch_dir=launch, workspace=ws, key_file=None)
    assert result == "err in sub\\file.txt and check.txt"


# --- P1: Windows CLI UTF-8 + LF stream reconfigure ---


def test_p1_win32_cli_main_reconfigures_stdout_and_stderr_to_utf8_lf(monkeypatch):
    # P1: Direct CLI invocations on Windows reconfigure stdout/stderr to UTF-8 with LF newlines.
    mod = sys.modules["scenevoice.cli.main"]
    calls: list[tuple[str, dict[str, object]]] = []

    def make_stream(name: str):
        return SimpleNamespace(reconfigure=lambda **kw: calls.append((name, kw)))

    monkeypatch.setattr(mod.sys, "platform", "win32")
    monkeypatch.setattr(mod.sys, "stdout", make_stream("stdout"))
    monkeypatch.setattr(mod.sys, "stderr", make_stream("stderr"))

    with pytest.raises(SystemExit):
        cli_main(["--help"])
    assert calls == [
        ("stdout", {"encoding": "utf-8", "errors": "replace", "newline": "\n"}),
        ("stderr", {"encoding": "utf-8", "errors": "replace", "newline": "\n"}),
    ]
