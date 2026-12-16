"""P0/P1 & security tests for `scenevoice.tools.local_starter` (discovery, readiness, server lifecycle)."""

from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from pathlib import Path

import pytest
from tools_helper import tool_env as win_tool_env

from scenevoice.tools.local_starter import (
    LOCAL_STARTER_TOOL,
    LocalStarterError,
    LocalStarterServer,
    probe_local_starter,
)
from scenevoice.tools.settings import LOCAL_TTS_MODEL


def _write_fake_starter(bin_dir: Path, body: str) -> Path:
    """Create a cross-platform fake `scenevoice-local` executable in `bin_dir`."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "_fake_starter_impl.py"
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        exe = bin_dir / f"{LOCAL_STARTER_TOOL}.cmd"
        exe.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = bin_dir / LOCAL_STARTER_TOOL
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    return exe


_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


def _starter_env(user_bin: Path, tmp_path: Path, **extra: str) -> dict[str, str]:
    """Minimal offline test env preserving Windows COMSPEC/SYSTEMROOT for `.cmd` wrappers."""
    return win_tool_env({"PATH": str(user_bin), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"), **extra})


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_uint32(0)
            if not kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(exit_code)):
                return False
            return exit_code.value == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _wait_pid_gone(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.02)
    return not _pid_alive(pid)


def _sample_ws69_payload(
    *,
    ok: bool = True,
    espeak_ready: bool = True,
    asr_ready: bool = True,
    tts_models: list[dict[str, object]] | None = None,
    selected_tts: dict[str, object] | None = None,
    error: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "ok": ok,
        "data_dir": "/data/svl",
        "espeak_data_dir": "/data/svl/espeak-ng-data",
        "espeak_ready": espeak_ready,
        "default_tts": "kokoro-en-v0_19" if tts_models else None,
        "tts_models": tts_models
        if tts_models is not None
        else [
            {
                "id": "kokoro-en-v0_19",
                "pack": "kokoro",
                "path": "/data/svl/models/tts/kokoro-en-v0_19",
                "model_type": "kokoro",
                "language": "en",
                "sample_rate": 24000,
                "speakers": ["af_heart", "am_adam"],
                "default_speaker": "af_heart",
                "supports_instructions": False,
                "default": True,
            }
        ],
        "asr": {"id": "base.en", "ready": asr_ready, "path": "/data/svl/models/asr"},
    }
    if selected_tts is not None:
        payload["selected_tts"] = selected_tts
    if error is not None:
        payload["error"] = error
    return payload


def test_p0_probe_local_starter_resolves_fixed_binary_and_parses_ws69_json(tmp_path: Path) -> None:
    # P0: probe_local_starter runs fixed `scenevoice-local status --json`, preserves internal model path,
    # and omits path from wire dict.
    user_bin = tmp_path / "user-bin"
    payload = _sample_ws69_payload()
    args_file = tmp_path / "args.json"
    _write_fake_starter(
        user_bin,
        f"import json, pathlib, sys\n"
        f"pathlib.Path({str(args_file)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        f"print(json.dumps({payload!r}))\n",
    )
    env = _starter_env(user_bin, tmp_path)
    probe = probe_local_starter(env)
    assert probe.installed is True
    assert probe.available is True
    assert probe.binary_path is not None and Path(probe.binary_path).is_absolute()
    assert probe.espeak_ready is True
    assert probe.asr_ready is True
    assert len(probe.models) == 1
    assert probe.models[0].id == "kokoro-en-v0_19"
    assert probe.models[0].path == "/data/svl/models/tts/kokoro-en-v0_19"
    assert "path" not in probe.models[0].to_wire_dict()
    assert json.loads(args_file.read_text()) == ["status", "--json"]


def test_p0_probe_local_starter_passes_equals_tts_model_and_preserves_exit1_json(tmp_path: Path) -> None:
    # P0: `--tts-model=<dir>` uses `=` form (safe for leading `-`) and exit-1 valid JSON preserves
    # built-in models, espeak_ready, and asr_ready while recording custom_error.
    user_bin = tmp_path / "user-bin"
    args_file = tmp_path / "args.json"
    payload = _sample_ws69_payload(
        ok=False,
        espeak_ready=True,
        asr_ready=True,
        error="Custom model directory missing tokens.txt",
    )
    _write_fake_starter(
        user_bin,
        f"import json, pathlib, sys\n"
        f"pathlib.Path({str(args_file)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        f"print(json.dumps({payload!r}))\n"
        f"raise SystemExit(1)\n",
    )
    env = _starter_env(user_bin, tmp_path, **{LOCAL_TTS_MODEL: "-odd-dir-name"})
    probe = probe_local_starter(env)
    assert json.loads(args_file.read_text()) == ["status", "--json", "--tts-model=-odd-dir-name"]
    assert probe.installed is True
    assert probe.available is True
    assert probe.espeak_ready is True
    assert probe.asr_ready is True
    assert len(probe.models) == 1
    assert probe.custom_model is None
    assert probe.custom_error == "Custom model directory missing tokens.txt"


@pytest.mark.parametrize(
    ("espeak_ready", "has_builtin", "has_custom", "asr_ready", "expected_available"),
    [
        # P0: readiness split — TTS needs espeak_ready + (builtin or custom); ASR needs only asr_ready.
        (False, True, False, False, False),
        (False, False, False, True, True),
        (True, False, True, False, True),
        (True, False, False, False, False),
    ],
)
def test_p0_probe_local_starter_readiness_split_tts_vs_asr(
    tmp_path: Path,
    espeak_ready: bool,
    has_builtin: bool,
    has_custom: bool,
    asr_ready: bool,
    expected_available: bool,
) -> None:
    user_bin = tmp_path / "user-bin"
    custom = (
        {
            "id": "my-custom",
            "pack": None,
            "path": "/custom/dir",
            "model_type": "vits",
            "language": "en",
            "sample_rate": 22050,
            "speakers": ["default"],
            "default_speaker": "default",
            "supports_instructions": False,
            "default": False,
        }
        if has_custom
        else None
    )
    payload = _sample_ws69_payload(
        espeak_ready=espeak_ready,
        asr_ready=asr_ready,
        tts_models=None if has_builtin else [],
        selected_tts=custom,
    )
    _write_fake_starter(user_bin, f"import json; print(json.dumps({payload!r}))\n")
    env = _starter_env(user_bin, tmp_path, **({LOCAL_TTS_MODEL: "/custom/dir"} if has_custom else {}))
    probe = probe_local_starter(env)
    assert probe.installed is True
    assert probe.available is expected_available
    assert probe.espeak_ready is espeak_ready
    assert probe.asr_ready is asr_ready
    assert (probe.custom_model is not None) is has_custom


def test_security_key_leak_probe_and_server_strip_provider_keys_and_enforce_offline(tmp_path: Path) -> None:
    # security (key leak): both probe_local_starter and LocalStarterServer strip provider API keys
    # via tool_env and set HF_HUB_OFFLINE=1 / TRANSFORMERS_OFFLINE=1.
    user_bin = tmp_path / "user-bin"
    seen_probe = tmp_path / "probe_env.json"
    seen_serve = tmp_path / "serve_env.json"
    payload = _sample_ws69_payload()
    _write_fake_starter(
        user_bin,
        "import json, os, pathlib, signal, sys, time\n"
        "args = sys.argv[1:]\n"
        "snap = {k: os.environ.get(k) for k in ('OPENROUTER_API_KEY', 'ELEVENLABS_API_KEY', 'HF_HUB_OFFLINE', 'TRANSFORMERS_OFFLINE')}\n"
        f"if args and args[0] == 'status':\n"
        f"    pathlib.Path({str(seen_probe)!r}).write_text(json.dumps(snap))\n"
        f"    print(json.dumps({payload!r}))\n"
        f"    raise SystemExit(0)\n"
        f"pathlib.Path({str(seen_serve)!r}).write_text(json.dumps(snap))\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        "sys.stdout.write('READY http://127.0.0.1:43210\\n')\n"
        "sys.stdout.flush()\n"
        "time.sleep(30)\n",
    )
    env = _starter_env(
        user_bin,
        tmp_path,
        OPENROUTER_API_KEY="sk-secret-openrouter",
        ELEVENLABS_API_KEY="el-secret-key",
    )
    probe = probe_local_starter(env)
    assert probe.installed is True
    for snap_path in (seen_probe,):
        snap = json.loads(snap_path.read_text())
        assert snap["OPENROUTER_API_KEY"] is None
        assert snap["ELEVENLABS_API_KEY"] is None
        assert snap["HF_HUB_OFFLINE"] == "1"
        assert snap["TRANSFORMERS_OFFLINE"] == "1"

    with LocalStarterServer(mode="asr", environ=env, startup_timeout=5.0, close_grace=2.0) as srv:
        assert srv.base_url == "http://127.0.0.1:43210"
    snap = json.loads(seen_serve.read_text())
    assert snap["OPENROUTER_API_KEY"] is None
    assert snap["ELEVENLABS_API_KEY"] is None
    assert snap["HF_HUB_OFFLINE"] == "1"
    assert snap["TRANSFORMERS_OFFLINE"] == "1"


def test_p0_local_starter_server_starts_reads_ready_and_tears_down_cleanly(tmp_path: Path) -> None:
    # P0: LocalStarterServer passes `--tts-model=<val>` with `=`, reads loopback READY URL,
    # and terminates/reaps child on close() including SIGKILL escalation when SIGTERM is ignored.
    user_bin = tmp_path / "user-bin"
    args_file = tmp_path / "serve_args.json"
    pid_file = tmp_path / "serve.pid"
    _write_fake_starter(
        user_bin,
        "import json, os, pathlib, signal, sys, time\n"
        f"pathlib.Path({str(args_file)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "if hasattr(signal, 'SIGTERM'):\n"
        "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "sys.stdout.write('READY http://127.0.0.1:45678\\n')\n"
        "sys.stdout.flush()\n"
        "time.sleep(30)\n",
    )
    env = _starter_env(user_bin, tmp_path)
    with LocalStarterServer(
        mode="tts",
        tts_model="-weird-pack",
        environ=env,
        startup_timeout=5.0,
        close_grace=0.15,
    ) as srv:
        assert srv.base_url == "http://127.0.0.1:45678"
        pid = int(pid_file.read_text())
        assert _pid_alive(pid)
    assert json.loads(args_file.read_text()) == ["serve", "--mode", "tts", "--port", "0", "--tts-model=-weird-pack"]
    assert _wait_pid_gone(pid, timeout=3.0)


@pytest.mark.parametrize(
    "bad_ready",
    [
        "READY https://127.0.0.1:8000",
        "READY http://example.com:8000",
        "READY http://169.254.169.254:80",
    ],
    ids=["https", "remote-host", "link-local"],
)
def test_security_non_loopback_ready_url_rejected_and_child_terminated(tmp_path: Path, bad_ready: str) -> None:
    # security (cross-origin / non-loopback exfiltration): LocalStarterServer rejects non-loopback
    # or non-http READY URLs and immediately terminates the child process.
    user_bin = tmp_path / "user-bin"
    pid_file = tmp_path / "bad.pid"
    _write_fake_starter(
        user_bin,
        "import os, pathlib, sys, time\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        f"sys.stdout.write({(bad_ready + chr(10))!r})\n"
        "sys.stdout.flush()\n"
        "time.sleep(30)\n",
    )
    env = _starter_env(user_bin, tmp_path)
    srv = LocalStarterServer(mode="asr", environ=env, startup_timeout=5.0, close_grace=0.2)
    with pytest.raises(LocalStarterError, match="127.0.0.1|loopback|http://"):
        srv.start()
    pid = int(pid_file.read_text())
    assert _wait_pid_gone(pid, timeout=3.0)


def test_p0_local_starter_server_drains_bounded_stderr_and_cleans_up_on_startup_failure(tmp_path: Path) -> None:
    # P0: Chatty stderr (> 128 KiB) never deadlocks startup; non-zero exit surfaces bounded sanitized excerpt.
    user_bin = tmp_path / "user-bin"
    _write_fake_starter(
        user_bin,
        "import sys\n"
        "sys.stderr.write('x' * 150000 + '\\nfinal-diag-token\\n')\n"
        "sys.stderr.flush()\n"
        "raise SystemExit(2)\n",
    )
    env = _starter_env(user_bin, tmp_path)
    srv = LocalStarterServer(mode="asr", environ=env, startup_timeout=5.0, close_grace=0.2)
    with pytest.raises(LocalStarterError) as exc_info:
        srv.start()
    msg = str(exc_info.value)
    assert "final-diag-token" in msg
    assert len(msg) < 600


def test_p0_local_starter_server_win32_job_object_and_nested_job_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P0: On Windows, LocalStarterServer uses Job Object + CREATE_NEW_PROCESS_GROUP | CREATE_SUSPENDED,
    # and falls back safely (closes job handle and resumes child) if assign_process_to_job raises OSError.
    import io

    import scenevoice.tools.local_starter as mod

    events: list[str] = []

    class FakeProc:
        def __init__(self, argv, **kwargs):
            events.append(f"popen:{kwargs.get('creationflags')}")
            self.pid = 4321
            self._handle = 999
            self.returncode: int | None = None
            self.stdout = io.BytesIO(b"READY http://127.0.0.1:49999\n")
            self.stderr = io.BytesIO(b"")

        def poll(self):
            return self.returncode

        def send_signal(self, sig):
            events.append(f"send_signal:{sig}")
            self.returncode = 0

        def wait(self, timeout=None):
            self.returncode = 0 if self.returncode is None else self.returncode
            return self.returncode

        def kill(self):
            events.append("kill")
            self.returncode = 1

    env = {"PATH": str(tmp_path / "user-bin"), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}

    monkeypatch.setattr(mod, "find_local_starter", lambda _env: mod.Found(str(tmp_path / "scenevoice-local.exe"), None))
    monkeypatch.setattr(mod.sys, "platform", "win32")
    monkeypatch.setattr(mod.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(mod.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    monkeypatch.setattr(mod.signal, "CTRL_BREAK_EVENT", 1, raising=False)
    monkeypatch.setattr(mod, "create_kill_on_close_job", lambda: events.append("create_job") or 777)
    monkeypatch.setattr(mod, "assign_process_to_job", lambda j, h: (_ for _ in ()).throw(OSError("nested job")))
    monkeypatch.setattr(mod, "resume_process_threads", lambda pid: events.append(f"resume:{pid}"))
    monkeypatch.setattr(mod, "close_handle", lambda h: events.append(f"close:{h}"))

    with LocalStarterServer(mode="asr", environ=env, startup_timeout=5.0, close_grace=0.5) as srv:
        assert srv.base_url == "http://127.0.0.1:49999"
    assert events == [
        "create_job",
        f"popen:{0x200 | 0x4}",
        "close:777",
        "resume:4321",
        "send_signal:1",
    ]


def test_p0_parse_model_cloning_espeak_and_nullable_default_speaker(tmp_path: Path) -> None:
    # P0: _parse_model reads supports_cloning/requires_espeak/nullable default_speaker, defaults omitted booleans
    # to (False, True), rejects non-bool flags and null default_speaker on non-cloning models, and to_wire_dict emits them.
    user_bin = tmp_path / "user-bin"
    payload = _sample_ws69_payload(
        tts_models=[
            {
                "id": "pocket-tts-int8",
                "pack": "pocket",
                "path": "/data/svl/models/tts/pocket",
                "model_type": "pocket",
                "speakers": [],
                "default_speaker": None,
                "supports_cloning": True,
                "requires_espeak": False,
            },
            {
                "id": "legacy-kokoro",
                "pack": "kokoro",
                "path": "/data/svl/models/tts/kokoro",
                "model_type": "kokoro",
                "speakers": ["af_heart"],
                "default_speaker": "af_heart",
            },
            {
                "id": "bad-non-cloning-null-speaker",
                "pack": "piper",
                "path": "/data/svl/models/tts/piper",
                "model_type": "vits",
                "speakers": [],
                "default_speaker": None,
                "supports_cloning": False,
                "requires_espeak": True,
            },
            {
                "id": "bad-non-bool-cloning",
                "pack": "kitten",
                "path": "/data/svl/models/tts/kitten",
                "model_type": "kitten",
                "speakers": ["s0"],
                "default_speaker": "s0",
                "supports_cloning": 1,
                "requires_espeak": True,
            },
            {
                "id": "bad-non-bool-espeak",
                "pack": "kitten",
                "path": "/data/svl/models/tts/kitten2",
                "model_type": "kitten",
                "speakers": ["s0"],
                "default_speaker": "s0",
                "supports_cloning": False,
                "requires_espeak": "false",
            },
        ]
    )
    _write_fake_starter(user_bin, f"import json; print(json.dumps({payload!r}))\n")
    probe = probe_local_starter(_starter_env(user_bin, tmp_path))
    assert [m.id for m in probe.models] == ["pocket-tts-int8", "legacy-kokoro"]
    pocket, legacy = probe.models
    assert pocket.default_speaker is None
    assert pocket.supports_cloning is True
    assert pocket.requires_espeak is False
    assert pocket.to_wire_dict() == {
        "id": "pocket-tts-int8",
        "pack": "pocket",
        "model_type": "pocket",
        "speakers": [],
        "default_speaker": None,
        "supports_cloning": True,
        "requires_espeak": False,
    }
    assert legacy.supports_cloning is False
    assert legacy.requires_espeak is True
    assert legacy.to_wire_dict() == {
        "id": "legacy-kokoro",
        "pack": "kokoro",
        "model_type": "kokoro",
        "speakers": ["af_heart"],
        "default_speaker": "af_heart",
        "supports_cloning": False,
        "requires_espeak": True,
    }


def test_p0_probe_local_starter_espeak_gate3_per_model_readiness(tmp_path: Path) -> None:
    # P0 (espeak gate 3): model m is ready iff (not m.requires_espeak or espeak_ready);
    # "espeak-ng-data is not ready" is emitted only when models exist, none are ready, and not espeak_ready.
    user_bin = tmp_path / "user-bin"
    pocket_payload = _sample_ws69_payload(
        espeak_ready=False,
        asr_ready=False,
        tts_models=[
            {
                "id": "pocket-tts-int8",
                "pack": "pocket",
                "path": "/data/svl/models/tts/pocket",
                "model_type": "pocket",
                "speakers": [],
                "default_speaker": None,
                "supports_cloning": True,
                "requires_espeak": False,
            }
        ],
    )
    _write_fake_starter(user_bin, f"import json; print(json.dumps({pocket_payload!r}))\n")
    probe_pocket = probe_local_starter(_starter_env(user_bin, tmp_path))
    assert probe_pocket.available is True
    assert probe_pocket.message is None

    # Custom Pocket model (requires_espeak=False) also marks probe available without espeak.
    custom_pocket_payload = _sample_ws69_payload(
        espeak_ready=False,
        asr_ready=False,
        tts_models=[],
        selected_tts={
            "id": "pocket-fp32",
            "pack": None,
            "path": "/custom/pocket",
            "model_type": "pocket",
            "speakers": [],
            "default_speaker": None,
            "supports_cloning": True,
            "requires_espeak": False,
        },
    )
    _write_fake_starter(user_bin, f"import json; print(json.dumps({custom_pocket_payload!r}))\n")
    probe_custom = probe_local_starter(_starter_env(user_bin, tmp_path, **{LOCAL_TTS_MODEL: "/custom/pocket"}))
    assert probe_custom.available is True
    assert probe_custom.message is None

    # Espeak-requiring model only with espeak_ready=False -> unavailable with espeak message.
    kokoro_only_payload = _sample_ws69_payload(espeak_ready=False, asr_ready=False)
    _write_fake_starter(user_bin, f"import json; print(json.dumps({kokoro_only_payload!r}))\n")
    probe_kokoro = probe_local_starter(_starter_env(user_bin, tmp_path))
    assert probe_kokoro.available is False
    assert probe_kokoro.message is not None and "espeak-ng-data is not ready" in probe_kokoro.message
