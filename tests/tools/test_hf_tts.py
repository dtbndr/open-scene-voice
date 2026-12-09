"""`scenevoice-hf-tts` discovery, `--check`, on-demand `HfTtsProcess` lifecycle, and `ToolsCache` wiring."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tools_helper import fake_tool
from tools_helper import tool_env as win_env

from scenevoice.tools.hf_tts import (
    HF_TTS_COMMAND,
    HfTts,
    HfTtsProcess,
    check_hf_tts,
    find_hf_tts,
)
from scenevoice.web.tools_cache import SETTING_TOOLS, TOOL_TIMEOUTS

HF_TTS_MODEL = "SCENEVOICE_HF_TTS_MODEL"


def _seed_hf_cache(root: Path, repo_id: str) -> Path:
    hub = root / "hf" / "hub"
    snap = hub / f"models--{repo_id.replace('/', '--')}" / "snapshots" / "rev1"
    snap.mkdir(parents=True)
    (snap / "config.json").write_text('{"model_type": "vits"}', encoding="utf-8")
    return hub


def _base_env(tmp_path: Path, user_bin: Path, **extra: str) -> dict[str, str]:
    return win_env(
        {
            "PATH": str(user_bin),
            "HOME": str(tmp_path),
            "HF_HUB_CACHE": str(tmp_path / "hf" / "hub"),
            "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
            **extra,
        }
    )


def _assert_hf_tts_eq(found: HfTts | str, exe: str, model: str) -> None:
    assert isinstance(found, HfTts)
    assert os.path.normcase(found.command) == os.path.normcase(exe)
    assert found.model == model


def test_p0_find_hf_tts_resolves_local_dir_repo_id_and_hf_url_offline(tmp_path, no_sockets):
    # P0: find_hf_tts resolves scenevoice-hf-tts (excluding own_bin) and checks local dir / HF cache offline.
    user_bin = tmp_path / "user-bin"
    own_bin = tmp_path / "own-bin"
    exe = fake_tool(user_bin, HF_TTS_COMMAND, "")
    fake_tool(own_bin, HF_TTS_COMMAND, "")

    # own_bin alone is excluded
    own_only = _base_env(tmp_path, own_bin, **{HF_TTS_MODEL: "org/voice"})
    assert isinstance(find_hf_tts(own_only, own_bin=own_bin), str)

    # Local directory
    local_dir = tmp_path / "local-model"
    local_dir.mkdir()
    found_local = find_hf_tts(_base_env(tmp_path, user_bin, **{HF_TTS_MODEL: str(local_dir)}), own_bin=own_bin)
    _assert_hf_tts_eq(found_local, exe, str(local_dir))

    # Missing local directory fails offline
    missing_dir = tmp_path / "missing-model"
    assert isinstance(find_hf_tts(_base_env(tmp_path, user_bin, **{HF_TTS_MODEL: str(missing_dir)}), own_bin=own_bin), str)

    # Uncached repo id fails offline
    assert isinstance(find_hf_tts(_base_env(tmp_path, user_bin, **{HF_TTS_MODEL: "org/voice"}), own_bin=own_bin), str)

    # Cached repo id and HF URL succeed offline
    _seed_hf_cache(tmp_path, "org/voice")
    _assert_hf_tts_eq(
        find_hf_tts(_base_env(tmp_path, user_bin, **{HF_TTS_MODEL: "org/voice"}), own_bin=own_bin),
        exe,
        "org/voice",
    )
    hf_url = "https://huggingface.co/org/voice/"
    _assert_hf_tts_eq(
        find_hf_tts(_base_env(tmp_path, user_bin, **{HF_TTS_MODEL: hf_url}), own_bin=own_bin),
        exe,
        hf_url,
    )


def test_p0_find_hf_tts_allow_tools_file_false_fails_closed(tmp_path):
    # P0: make_hf_tts_provider calls find_hf_tts(env, allow_tools_file=False) and must fail closed
    # when SCENEVOICE_HF_TTS_MODEL is absent from env even if saved in tools.env.
    user_bin = tmp_path / "user-bin"
    exe = fake_tool(user_bin, HF_TTS_COMMAND, "")
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    tools_file = tmp_path / "tools.env"
    tools_file.write_text(f"{HF_TTS_MODEL}='{model_dir}'\n", encoding="utf-8")

    env = _base_env(tmp_path, user_bin)
    _assert_hf_tts_eq(find_hf_tts(env, allow_tools_file=True), exe, str(model_dir))
    closed = find_hf_tts(env, allow_tools_file=False)
    assert isinstance(closed, str) and HF_TTS_MODEL in closed


def test_p1_check_hf_tts_does_not_spawn_when_presence_fails(tmp_path):
    # P1: check_hf_tts returns unavailable immediately without spawning when model is missing/uncached.
    user_bin = tmp_path / "user-bin"
    marker = tmp_path / "spawned"
    exe = fake_tool(user_bin, HF_TTS_COMMAND, f"open({str(marker)!r}, 'w').write('yes')")

    status = check_hf_tts(_base_env(tmp_path, user_bin, **{HF_TTS_MODEL: "org/not-cached"}))
    assert status.available is False
    assert os.path.normcase(status.path or "") == os.path.normcase(exe)
    assert status.speakers is None
    assert not marker.exists()


def test_p1_check_hf_tts_runs_check_and_parses_speakers(tmp_path):
    # P1: check_hf_tts runs `--model <ref> --backend auto --check` with tool_env and parses speakers JSON.
    user_bin = tmp_path / "user-bin"
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    record = tmp_path / "check_record.json"
    exe = fake_tool(
        user_bin,
        HF_TTS_COMMAND,
        "import json\n"
        f"open({str(record)!r}, 'w').write(json.dumps({{'argv': sys.argv[1:], 'offline': os.environ.get('TRANSFORMERS_OFFLINE'), 'key': os.environ.get('ELEVENLABS_API_KEY')}}))\n"
        "print(json.dumps({'ok': True, 'model': 'local', 'backend': 'transformers', 'speakers': ['aiden', 'serena'], 'supports_instructions': False}))",
    )
    env = _base_env(tmp_path, user_bin, **{HF_TTS_MODEL: str(model_dir), "ELEVENLABS_API_KEY": "secret-key"})
    status = check_hf_tts(env, timeout=15.0)
    assert status.available is True
    assert os.path.normcase(status.path or "") == os.path.normcase(exe)
    assert status.message is None
    assert status.speakers == ("aiden", "serena")
    seen = json.loads(record.read_text(encoding="utf-8"))
    assert seen["argv"] == ["--model", str(model_dir), "--backend", "auto", "--check"]
    assert seen["offline"] == "1"
    assert seen["key"] is None


@pytest.mark.parametrize(
    "body",
    [
        "sys.stderr.write('boom\\n'); sys.exit(1)",
        "print('not valid json')",
        "time.sleep(5)",
    ],
)
def test_p1_check_hf_tts_reports_failure_on_error_bad_json_or_timeout(tmp_path, body):
    # P1: non-zero exit, unreadable JSON, or timeout marks scenevoice-hf-tts unavailable.
    user_bin = tmp_path / "user-bin"
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    exe = fake_tool(user_bin, HF_TTS_COMMAND, body)
    status = check_hf_tts(_base_env(tmp_path, user_bin, **{HF_TTS_MODEL: str(model_dir)}), timeout=0.4)
    assert status.available is False
    assert os.path.normcase(status.path or "") == os.path.normcase(exe)
    assert status.message is not None
    assert status.speakers is None


def test_p0_hf_tts_process_spawns_hardened_and_synthesizes_with_configured_model(tmp_path):
    # P0 + security (key leak): HfTtsProcess launches without --host, strips provider keys via tool_env,
    # never isolates process group/session, reads READY, and passes configured model ref to /v1/audio/speech.
    user_bin = tmp_path / "user-bin"
    record = tmp_path / "spawn_record.json"
    req_record = tmp_path / "req_record.json"
    server_body = f"""
import http.server, io, json, struct, threading, wave

def make_wav():
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(struct.pack('<24h', *([0] * 24)))
    return buf.getvalue()

WAV = make_wav()

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass
    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0'))
        body = json.loads(self.rfile.read(length).decode('utf-8'))
        open({str(req_record)!r}, 'w').write(json.dumps(body))
        self.send_response(200)
        self.send_header('Content-Type', 'audio/wav')
        self.send_header('Content-Length', str(len(WAV)))
        self.end_headers()
        self.wfile.write(WAV)

meta = {{
    'argv': sys.argv[1:],
    'key': os.environ.get('ELEVENLABS_API_KEY'),
    'hf_offline': os.environ.get('HF_HUB_OFFLINE'),
    'tf_offline': os.environ.get('TRANSFORMERS_OFFLINE'),
    'pgid': os.getpgid(0) if hasattr(os, 'getpgid') else None,
}}
open({str(record)!r}, 'w').write(json.dumps(meta))

srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
port = srv.server_address[1]
sys.stdout.write(f'READY http://127.0.0.1:{{port}}\\n')
sys.stdout.flush()
# Write plenty of stderr to prove bounded drain does not deadlock.
for i in range(400):
    sys.stderr.write('x' * 200 + '\\n')
sys.stderr.flush()
srv.serve_forever(poll_interval=0.05)
"""
    exe = fake_tool(user_bin, HF_TTS_COMMAND, server_body)
    env = _base_env(tmp_path, user_bin, ELEVENLABS_API_KEY="top-secret")
    model_ref = "https://huggingface.co/org/voice"

    with HfTtsProcess(exe, model_ref, environ=env, startup_timeout=10.0) as proc:
        assert proc.base_url.startswith("http://127.0.0.1:")
        wav = proc.synthesize("vivian", "Hello world.", instruction="calm")
        assert isinstance(wav, bytes) and wav[:4] == b"RIFF"

    # Idempotent close
    proc.close()

    meta = json.loads(record.read_text(encoding="utf-8"))
    assert meta["argv"] == ["--model", model_ref, "--port", "0", "--backend", "auto"]
    assert "--host" not in meta["argv"]
    assert meta["key"] is None
    assert meta["hf_offline"] == "1"
    assert meta["tf_offline"] == "1"
    if hasattr(os, "getpgid"):
        assert meta["pgid"] == os.getpgid(0)

    req = json.loads(req_record.read_text(encoding="utf-8"))
    assert req["model"] == model_ref
    assert req["voice"] == "vivian"
    assert req["input"] == "Hello world."
    assert req["instructions"] == "calm"


def test_security_hf_tts_process_never_sets_new_session_or_process_group(tmp_path, monkeypatch):
    # security (lifecycle/orphaning): child must stay in caller's process group (never start_new_session / CREATE_NEW_PROCESS_GROUP).
    user_bin = tmp_path / "user-bin"
    exe = fake_tool(
        user_bin,
        HF_TTS_COMMAND,
        "sys.stdout.write('READY http://127.0.0.1:43210\\n'); sys.stdout.flush(); time.sleep(5)",
    )
    seen_kwargs: list[dict[str, object]] = []
    real_popen = subprocess.Popen

    def spy_popen(*args, **kwargs):
        seen_kwargs.append(dict(kwargs))
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy_popen)
    with HfTtsProcess(exe, "org/voice", environ=_base_env(tmp_path, user_bin), startup_timeout=5.0):
        pass

    assert len(seen_kwargs) == 1
    assert not seen_kwargs[0].get("start_new_session", False)
    create_new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    assert (int(seen_kwargs[0].get("creationflags", 0)) & create_new_group) == 0


@pytest.mark.parametrize(
    "ready_line",
    [
        "READY http://192.168.1.5:8000",
        "READY http://127.0.0.1:0",
        "READY http://127.0.0.1:70000",
        "NOT_READY",
    ],
    ids=["non-loopback", "port-zero", "port-overflow", "non-ready"],
)
def test_security_hf_tts_process_rejects_non_loopback_or_invalid_ready_url(tmp_path, ready_line):
    # security (SSRF / non-loopback target): READY URL must strictly match 127.0.0.1 with port 1..65535.
    user_bin = tmp_path / "user-bin"
    exe = fake_tool(
        user_bin,
        HF_TTS_COMMAND,
        f"sys.stdout.write({(ready_line + chr(10))!r}); sys.stdout.flush(); time.sleep(10)",
    )
    with pytest.raises(RuntimeError):
        HfTtsProcess(exe, "org/voice", environ=_base_env(tmp_path, user_bin), startup_timeout=5.0)


def test_p1_hf_tts_process_enforces_startup_timeout_and_escalates_kill(tmp_path):
    # P1: startup timeout terminates a stalled child; close() escalates to SIGKILL when SIGTERM is ignored.
    user_bin = tmp_path / "user-bin"
    stalled = fake_tool(user_bin, HF_TTS_COMMAND, "time.sleep(30)")
    with pytest.raises(RuntimeError, match="ready"):
        HfTtsProcess(stalled, "org/voice", environ=_base_env(tmp_path, user_bin), startup_timeout=0.25, shutdown_grace=0.2)

    if sys.platform != "win32":
        stubborn = fake_tool(
            user_bin,
            "scenevoice-hf-tts-stubborn",
            "import signal\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "sys.stdout.write('READY http://127.0.0.1:43211\\n'); sys.stdout.flush()\n"
            "time.sleep(30)",
        )
        proc = HfTtsProcess(
            stubborn,
            "org/voice",
            environ=_base_env(tmp_path, user_bin),
            startup_timeout=5.0,
            shutdown_grace=0.15,
        )
        proc.close()
        assert proc._proc is not None and proc._proc.poll() is not None


def test_p1_tools_cache_registers_hf_tts_timeout_and_setting():
    # P1: ToolsCache registers HF_TTS_COMMAND timeout (30.0s) and SCENEVOICE_HF_TTS_MODEL setting mapping.
    assert TOOL_TIMEOUTS.get(HF_TTS_COMMAND) == 30.0
    assert SETTING_TOOLS.get(HF_TTS_MODEL) == HF_TTS_COMMAND


def test_p1_hf_cache_falls_back_to_userprofile_and_rejects_colon_or_backslash_ref(tmp_path):
    # P1 + read outside workspace: HF cache falls back to USERPROFILE when HOME is absent,
    # and refs/main rejects ':' and '\\' so Windows drive-relative refs cannot escape snapshots/.
    from scenevoice.tools.hf_cache import find_hf_snapshot, hf_hub_cache

    assert hf_hub_cache({"USERPROFILE": str(tmp_path)}) == tmp_path / ".cache" / "huggingface" / "hub"

    hub = tmp_path / "hf" / "hub"
    snap_dir = hub / "models--org--voice" / "snapshots" / "goodrev"
    snap_dir.mkdir(parents=True)
    (snap_dir / "config.json").write_text("{}", encoding="utf-8")
    refs_dir = hub / "models--org--voice" / "refs"
    refs_dir.mkdir(parents=True)
    refs_main = refs_dir / "main"
    for bad_ref in ("D:evil", r"..\evil"):
        refs_main.write_text(bad_ref + "\n", encoding="utf-8")
        snap = find_hf_snapshot({"HF_HUB_CACHE": str(hub)}, "org/voice", is_valid=lambda p: (p / "config.json").is_file())
        assert snap is not None and snap.name == "goodrev"


def test_p1_hf_tts_process_captures_stderr_on_premature_eof_and_joins_threads_before_closing_pipes(tmp_path):
    # P1: premature EOF briefly joins _stderr_thread before formatting detail; close() joins reader threads
    # before closing stdout/stderr pipes; _drain_stderr and _read_first_line swallow ValueError on closed streams.
    import collections
    import io
    import queue

    from scenevoice.tools.hf_tts import _drain_stderr, _read_first_line

    # 1. Closed stream raises ValueError -> swallowed cleanly (no thread crash).
    closed_stream = io.BytesIO(b"hello\n")
    closed_stream.close()
    bucket: collections.deque[str] = collections.deque(maxlen=5)
    _drain_stderr(closed_stream, bucket)
    q: queue.Queue[bytes | None] = queue.Queue(maxsize=1)
    _read_first_line(closed_stream, q)
    assert q.get_nowait() is None

    # 2. Premature EOF: child closes stdout before writing stderr; HfTtsProcess still captures stderr detail.
    user_bin = tmp_path / "user-bin"
    eof_exe = fake_tool(
        user_bin,
        HF_TTS_COMMAND,
        "sys.stdout.close()\n"
        "time.sleep(0.08)\n"
        "sys.stderr.write('late fatal stderr\\n')\n"
        "sys.stderr.flush()\n"
        "sys.exit(1)\n",
    )
    with pytest.raises(RuntimeError, match="late fatal stderr"):
        HfTtsProcess(eof_exe, "org/voice", environ=_base_env(tmp_path, user_bin), startup_timeout=5.0)

    # 3. close() joins _stderr_thread and _stdout_thread before closing proc.stdout / proc.stderr pipes.
    ready_exe = fake_tool(
        user_bin,
        "scenevoice-hf-tts-ready",
        "sys.stdout.write('READY http://127.0.0.1:43212\\n'); sys.stdout.flush(); time.sleep(10)",
    )
    proc = HfTtsProcess(ready_exe, "org/voice", environ=_base_env(tmp_path, user_bin), startup_timeout=5.0)
    events: list[str] = []
    assert proc._proc is not None and proc._proc.stdout is not None and proc._proc.stderr is not None
    assert proc._stderr_thread is not None and proc._stdout_thread is not None

    orig_stdout_close = proc._proc.stdout.close
    orig_stderr_close = proc._proc.stderr.close
    orig_stderr_join = proc._stderr_thread.join
    orig_stdout_join = proc._stdout_thread.join

    def spy_stderr_join(*args, **kwargs):
        events.append("join_stderr")
        return orig_stderr_join(*args, **kwargs)

    def spy_stdout_join(*args, **kwargs):
        events.append("join_stdout")
        return orig_stdout_join(*args, **kwargs)

    def spy_stdout_close():
        events.append("close_stdout")
        return orig_stdout_close()

    def spy_stderr_close():
        events.append("close_stderr")
        return orig_stderr_close()

    proc._stderr_thread.join = spy_stderr_join  # type: ignore[method-assign]
    proc._stdout_thread.join = spy_stdout_join  # type: ignore[method-assign]
    proc._proc.stdout.close = spy_stdout_close  # type: ignore[method-assign]
    proc._proc.stderr.close = spy_stderr_close  # type: ignore[method-assign]

    proc.close()
    assert events.index("join_stderr") < events.index("close_stderr")
    assert events.index("join_stdout") < events.index("close_stdout")


def test_p0_win32_hf_tts_process_assigns_job_terminates_tree_and_guards_live_pipe_close(monkeypatch, tmp_path):
    # P0: on Windows, HfTtsProcess assigns its child to a Kill-On-Close Job Object while suspended
    # (without CREATE_NEW_PROCESS_GROUP), terminates + closes the job once on close(), cleans up on
    # assign failure without resuming, and skips pipe.close() when a reader thread is still alive.
    import io

    hf_mod = sys.modules["scenevoice.tools.hf_tts"]
    events: list[str] = []
    create_new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

    class FakeStream:
        def __init__(self, payload: bytes, name: str) -> None:
            self._buf = io.BytesIO(payload)
            self._name = name

        def readline(self, limit: int = -1) -> bytes:
            return self._buf.readline(limit)

        def close(self) -> None:
            events.append(f"close_{self._name}")

    class FakePopen:
        def __init__(self, argv, **kwargs) -> None:
            flags = int(kwargs.get("creationflags", 0))
            assert (flags & create_new_group) == 0
            events.append(f"popen:{flags}")
            self.pid = 4321
            self._handle = 999
            self.returncode: int | None = None
            self.stdout = FakeStream(b"READY http://127.0.0.1:43213\n", "stdout")
            self.stderr = FakeStream(b"", "stderr")

        def poll(self) -> int | None:
            return self.returncode

        def terminate(self) -> None:
            events.append("proc.terminate")
            self.returncode = 1

        def wait(self, timeout: float | None = None) -> int:
            if self.returncode is None:
                self.returncode = 0
            return self.returncode

        def kill(self) -> None:
            events.append("proc.kill")
            self.returncode = 1

    monkeypatch.setattr(hf_mod.sys, "platform", "win32")
    monkeypatch.setattr(hf_mod.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(hf_mod, "_create_kill_on_close_job", lambda: events.append("create_job") or 777)
    monkeypatch.setattr(hf_mod, "_assign_process_to_job", lambda job, handle: events.append(f"assign:{job}:{handle}"))
    monkeypatch.setattr(hf_mod, "_resume_process_threads", lambda pid: events.append(f"resume:{pid}"))
    monkeypatch.setattr(hf_mod, "_terminate_job", lambda h: events.append(f"terminate_job:{h}") or True)
    monkeypatch.setattr(hf_mod, "_close_handle", lambda h: events.append(f"close_handle:{h}"))

    fake_cmd = str((tmp_path / "scenevoice-hf-tts.exe").resolve())
    proc = HfTtsProcess(fake_cmd, "org/voice", environ=_base_env(tmp_path, tmp_path), startup_timeout=5.0)
    assert events == ["create_job", f"popen:{hf_mod._CREATE_SUSPENDED}", "assign:777:999", "resume:4321"]
    assert proc.base_url == "http://127.0.0.1:43213"

    # Simulate a wedged stderr reader thread: close() must still terminate/close the job once and skip stderr.close().
    assert proc._stderr_thread is not None
    monkeypatch.setattr(proc._stderr_thread, "is_alive", lambda: True)
    proc.close()
    assert "terminate_job:777" in events
    assert events.count("close_handle:777") == 1
    assert "close_stdout" in events
    assert "close_stderr" not in events
    # Idempotent second close does not double-close job handle
    proc.close()
    assert events.count("close_handle:777") == 1

    # Failure path: assign raises OSError -> terminate/close job + kill suspended proc, never resume
    events.clear()

    def fail_assign(job: int, handle: int) -> None:
        events.append("assign_fail")
        raise OSError("assign failed")

    monkeypatch.setattr(hf_mod, "_assign_process_to_job", fail_assign)
    with pytest.raises(OSError, match="assign failed"):
        HfTtsProcess(fake_cmd, "org/voice", environ=_base_env(tmp_path, tmp_path), startup_timeout=5.0)
    assert events == [
        "create_job",
        f"popen:{hf_mod._CREATE_SUSPENDED}",
        "assign_fail",
        "terminate_job:777",
        "close_handle:777",
        "proc.terminate",
        "close_stdout",
        "close_stderr",
    ]
