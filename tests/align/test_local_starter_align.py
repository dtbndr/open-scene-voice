"""P0/P1 & security tests for `--aligner {openrouter,local,local-http}`, starter ASR, StopSignals, and offline E2E."""

from __future__ import annotations

import hashlib
import io
import json
import os
import signal
import struct
import sys
import time
import wave
from pathlib import Path

import pytest
from align_run_helper import (
    BODIES,
    KEY,
    SCENE1,
    SCENE2_FULL,
    NoTerminal,
    body,
    pack_dir,
    record_entries,
)
from record_helper import local_http_entry, write_record
from tools_helper import tool_env as win_tool_env

from scenevoice.align import split_sentences
from scenevoice.align.local_aligner import (
    AlignerUnavailable,
    make_local_starter_aligner,
)
from scenevoice.align.run_align import run_align
from scenevoice.align.scene_timings import SceneTimings
from scenevoice.cli.main import main
from scenevoice.pack import LineTiming
from scenevoice.tools.local_starter import LOCAL_STARTER_TOOL
from scenevoice.tools.settings import LOCAL_HTTP_ASR_URL


def _pcm16_wav(sample_rate: int = 24000, frames: int = 4000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 10000) * frames)
    return buf.getvalue()


def _write_fake_starter(bin_dir: Path, body_src: str) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "_fake_starter_align_impl.py"
    script.write_text(body_src, encoding="utf-8")
    if os.name == "nt":
        exe = bin_dir / f"{LOCAL_STARTER_TOOL}.cmd"
        exe.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = bin_dir / LOCAL_STARTER_TOOL
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    return exe


def _starter_env(user_bin: Path, tmp_path: Path, **extra: str) -> dict[str, str]:
    return win_tool_env({"PATH": str(user_bin), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"), **extra})


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x1000, 0, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_uint32(0)
            return bool(kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))) and code.value == 259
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


def _poisoned_transcriber(key: str):
    raise AssertionError("paid call without confirm: OpenRouter transcriber was called")


def _kokoro_entry(ordinal: int, wav: bytes) -> dict[str, object]:
    return {
        "ordinal": ordinal,
        "sha256": hashlib.sha256(wav).hexdigest(),
        "voice": "af_heart",
        "model": "local-kokoro",
        "instruction": None,
        "alignment": None,
    }


def _stub_starter_script(
    *,
    pid_file: Path,
    espeak_ready: bool,
    asr_ready: bool,
    asr_responses: list[bytes],
    wav_bytes: bytes | None = None,
) -> str:
    payload = {
        "ok": True,
        "data_dir": "/d",
        "espeak_data_dir": "/d/e",
        "espeak_ready": espeak_ready,
        "default_tts": "kokoro-en-v0_19",
        "tts_models": [
            {
                "id": "kokoro-en-v0_19",
                "pack": "kokoro",
                "path": "/d/tts/kokoro",
                "model_type": "kokoro",
                "language": "en",
                "sample_rate": 24000,
                "speakers": ["af_heart", "am_adam"],
                "default_speaker": "af_heart",
                "supports_instructions": False,
                "default": True,
            }
        ],
        "asr": {"id": "base.en", "ready": asr_ready, "path": "/d/asr"},
    }
    return (
        "import http.server, json, os, pathlib, signal, sys\n"
        f"PAYLOAD = {payload!r}\n"
        f"PID_FILE = pathlib.Path({str(pid_file)!r})\n"
        f"ASR_REPLIES = {[r.decode('utf-8') for r in asr_responses]!r}\n"
        f"WAV = {wav_bytes!r}\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] == 'status':\n"
        "    print(json.dumps(PAYLOAD))\n"
        "    raise SystemExit(0)\n"
        "PID_FILE.write_text(str(os.getpid()))\n"
        "idx = [0]\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_POST(self):\n"
        "        length = int(self.headers.get('Content-Length', '0'))\n"
        "        _ = self.rfile.read(length)\n"
        "        if self.path == '/v1/audio/speech' and WAV is not None:\n"
        "            self.send_response(200)\n"
        "            self.send_header('Content-Type', 'audio/wav')\n"
        "            self.send_header('Content-Length', str(len(WAV)))\n"
        "            self.end_headers()\n"
        "            self.wfile.write(WAV)\n"
        "            return\n"
        "        if self.path == '/v1/audio/transcriptions':\n"
        "            raw = ASR_REPLIES[min(idx[0], len(ASR_REPLIES) - 1)].encode('utf-8')\n"
        "            idx[0] += 1\n"
        "            self.send_response(200)\n"
        "            self.send_header('Content-Type', 'application/json')\n"
        "            self.send_header('Content-Length', str(len(raw)))\n"
        "            self.end_headers()\n"
        "            self.wfile.write(raw)\n"
        "            return\n"
        "        self.send_response(404)\n"
        "        self.end_headers()\n"
        "srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)\n"
        "signal.signal(signal.SIGTERM, lambda *_: os._exit(0))\n"
        "sys.stdout.write(f'READY http://127.0.0.1:{srv.server_address[1]}\\n')\n"
        "sys.stdout.flush()\n"
        "srv.serve_forever()\n"
    )


def test_p0_align_lazy_backend_skips_local_and_openrouter_when_record_covers_all_scenes(tmp_path: Path) -> None:
    # P0 (cross-slice acceptance): with valid record timings covering all scenes (listen_scenes == 0),
    # neither scenevoice-local nor local-http-asr installed, and no OPENROUTER_API_KEY,
    # run_align(..., aligner="local") completes cleanly from the record without spawning anything.
    plan, out, wavs = pack_dir(tmp_path, BODIES)
    write_record(out, *record_entries(wavs, BODIES, [{0: 0.2}, {0: 0.1}]))
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    env = _starter_env(empty_bin, tmp_path)
    err = io.StringIO()
    code = run_align(
        plan, NoTerminal(), env, tmp_path / ".env", out, _poisoned_transcriber, err,
        key_file_path=tmp_path / "keys.env", aligner="local", local_aligner_factory=None,
    )
    assert code == 0, err.getvalue()
    assert err.getvalue().splitlines()[-1].endswith("2 from synth record, 0 aligned locally")
    assert (out / "line_timings.json").exists()


def test_p0_starter_aligner_requires_asr_ready_only_not_espeak_and_tears_down(tmp_path: Path) -> None:
    # P0 + security (paid call without confirm): --aligner local checks asr_ready ONLY (not espeak_ready),
    # starts on-demand ASR server, aligns scenes, closes child in finally, and never falls back to OpenRouter.
    plan, out, _ = pack_dir(tmp_path, BODIES)
    user_bin = tmp_path / "bin"
    pid_file = tmp_path / "asr.pid"
    _write_fake_starter(
        user_bin,
        _stub_starter_script(
            pid_file=pid_file,
            espeak_ready=False,
            asr_ready=True,
            asr_responses=[body(SCENE1), body(SCENE2_FULL)],
        ),
    )
    env = _starter_env(user_bin, tmp_path, OPENROUTER_API_KEY=KEY)
    err = io.StringIO()
    code = run_align(
        plan, NoTerminal(), env, tmp_path / ".env", out, _poisoned_transcriber, err,
        key_file_path=tmp_path / "keys.env", aligner="local", local_aligner_factory=None,
    )
    assert code == 0, err.getvalue()
    assert err.getvalue().splitlines()[-1].endswith("0 from synth record, 2 aligned locally")
    assert (out / "line_timings.json").exists()
    assert _wait_pid_gone(int(pid_file.read_text()), timeout=3.0)

    # Negative control: when asr_ready=False, make_local_starter_aligner raises AlignerUnavailable.
    # P1: recovery hint emits valid `scenevoice-local setup` (never `--asr`).
    _write_fake_starter(
        user_bin,
        _stub_starter_script(pid_file=pid_file, espeak_ready=True, asr_ready=False, asr_responses=[]),
    )
    with pytest.raises(AlignerUnavailable) as exc_info:
        make_local_starter_aligner(env, out)
    err_msg = str(exc_info.value)
    assert f"{LOCAL_STARTER_TOOL} setup" in err_msg
    assert "--asr" not in err_msg


def test_p0_align_explicit_local_http_and_implicit_provider_routing_and_wrapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P0 + security (paid call without confirm):
    # - explicit --aligner local-http uses make_local_http_aligner, formats as aligned locally, never wraps with _LOCAL_VOICE_NOT_READY
    # - implicit aligner=None routes local-kokoro pack to starter (wrapped with "This pack uses Local starter")
    # - explicit --aligner local on local-kokoro pack does NOT wrap with _LOCAL_VOICE_NOT_READY
    http_root = tmp_path / "http-pack"
    http_root.mkdir()
    plan, out_http, wavs_http = pack_dir(http_root, BODIES)
    write_record(out_http, *[local_http_entry(n, w) for n, w in enumerate(wavs_http, 1)])
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    env_unconfigured = _starter_env(empty_bin, tmp_path, OPENROUTER_API_KEY=KEY)

    # Explicit --aligner local-http unconfigured: fails with LOCAL_HTTP_ASR_URL, NOT wrapped with _LOCAL_VOICE_NOT_READY.
    err_http = io.StringIO()
    code_http = run_align(
        plan, NoTerminal(), env_unconfigured, tmp_path / ".env", out_http, _poisoned_transcriber, err_http,
        key_file_path=tmp_path / "keys.env", progress_mode="json", aligner="local-http", local_aligner_factory=None,
    )
    assert code_http == 1
    msg_http = json.loads(err_http.getvalue().splitlines()[0])["message"]
    assert LOCAL_HTTP_ASR_URL in msg_http
    assert not msg_http.startswith("This pack uses ")

    # Explicit --aligner local-http configured: succeeds and reports "aligned locally".
    responses = iter([body(SCENE1), body(SCENE2_FULL)])
    monkeypatch.setattr(
        "scenevoice.align.local_aligner.transcribe_local_http",
        lambda base_url, model, wav: next(responses),
    )
    err_http_ok = io.StringIO()
    code_http_ok = run_align(
        plan, NoTerminal(), {**env_unconfigured, LOCAL_HTTP_ASR_URL: "http://127.0.0.1:8123"},
        tmp_path / ".env", out_http, _poisoned_transcriber, err_http_ok,
        key_file_path=tmp_path / "keys.env", aligner="local-http", local_aligner_factory=None,
    )
    assert code_http_ok == 0, err_http_ok.getvalue()
    assert err_http_ok.getvalue().splitlines()[-1].endswith("0 from synth record, 2 aligned locally")

    # Implicit aligner=None on a local-kokoro pack routes to starter and wraps with "This pack uses Local starter".
    kokoro_root = tmp_path / "kokoro-pack"
    kokoro_root.mkdir()
    plan_k, out_k, wavs_k = pack_dir(kokoro_root, BODIES)
    write_record(out_k, *[_kokoro_entry(n, w) for n, w in enumerate(wavs_k, 1)])
    err_k_imp = io.StringIO()
    code_k_imp = run_align(
        plan_k, NoTerminal(), env_unconfigured, tmp_path / ".env", out_k, _poisoned_transcriber, err_k_imp,
        key_file_path=tmp_path / "keys.env", progress_mode="json", aligner=None, local_aligner_factory=None,
    )
    assert code_k_imp == 1
    msg_k_imp = json.loads(err_k_imp.getvalue().splitlines()[0])["message"]
    assert msg_k_imp.startswith("This pack uses Local starter, so line markers are found on your computer, and ")

    # Explicit --aligner local on the same pack does NOT wrap with "This pack uses ".
    err_k_exp = io.StringIO()
    code_k_exp = run_align(
        plan_k, NoTerminal(), env_unconfigured, tmp_path / ".env", out_k, _poisoned_transcriber, err_k_exp,
        key_file_path=tmp_path / "keys.env", progress_mode="json", aligner="local", local_aligner_factory=None,
    )
    assert code_k_exp == 1
    msg_k_exp = json.loads(err_k_exp.getvalue().splitlines()[0])["message"]
    assert not msg_k_exp.startswith("This pack uses ")
    assert LOCAL_STARTER_TOOL in msg_k_exp


@pytest.mark.parametrize("trigger", ["keyboard-interrupt", "sigterm"])
def test_p0_run_align_closes_local_aligner_on_interrupt_and_restores_signals(tmp_path: Path, trigger: str) -> None:
    # P0: StopSignals in run_align catches KeyboardInterrupt/SIGTERM, emits FAIL interrupted,
    # closes local_aligner in finally under latched signals, and restores prior handlers.
    orig_int = signal.getsignal(signal.SIGINT)
    orig_term = signal.getsignal(signal.SIGTERM)

    def _unhandled_term(signum, frame):
        raise AssertionError("SIGTERM was not intercepted by StopSignals in run_align")

    if trigger == "sigterm":
        signal.signal(signal.SIGTERM, _unhandled_term)
    before_int = signal.getsignal(signal.SIGINT)
    before_term = signal.getsignal(signal.SIGTERM)
    plan, out, _ = pack_dir(tmp_path, BODIES)

    class _CloseableAligner:
        def __init__(self) -> None:
            self.closed = 0

        def __call__(self, scene, wav):
            if trigger == "keyboard-interrupt":
                raise KeyboardInterrupt
            signal.raise_signal(signal.SIGTERM)
            lines = [LineTiming(t, 0) for t in split_sentences(scene.body)]
            return SceneTimings(scene.ordinal, hashlib.sha256(wav.data).hexdigest(), lines)

        def close(self) -> None:
            self.closed += 1

    created: list[_CloseableAligner] = []

    def factory(environ, directory):
        a = _CloseableAligner()
        created.append(a)
        return a

    err = io.StringIO()
    try:
        try:
            code = run_align(
                plan, NoTerminal(), {}, tmp_path / ".env", out, _poisoned_transcriber, err,
                key_file_path=tmp_path / "keys.env", aligner="local", local_aligner_factory=factory,
            )
        except KeyboardInterrupt:
            pytest.fail("KeyboardInterrupt escaped run_align instead of returning 1 with FAIL interrupted")
        assert code == 1
        assert "FAIL interrupted" in err.getvalue()
        assert len(created) == 1 and created[0].closed == 1
        assert signal.getsignal(signal.SIGINT) == before_int
        assert signal.getsignal(signal.SIGTERM) == before_term
    finally:
        signal.signal(signal.SIGINT, orig_int)
        signal.signal(signal.SIGTERM, orig_term)


def test_p0_offline_e2e_starter_synth_align_pack_with_stub_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # P0: full offline E2E with stub scenevoice-local binary:
    # synth --model local-kokoro -> align (default) -> align --aligner local -> pack
    user_bin = tmp_path / "bin"
    pid_file = tmp_path / "e2e.pid"
    wav_bytes = _pcm16_wav()
    _write_fake_starter(
        user_bin,
        _stub_starter_script(
            pid_file=pid_file,
            espeak_ready=True,
            asr_ready=True,
            asr_responses=[body(SCENE1), body(SCENE2_FULL)],
            wav_bytes=wav_bytes,
        ),
    )
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "scenes": [
                    {"ordinal": 1, "title": "Opening", "body": BODIES[0]},
                    {"ordinal": 2, "title": "Closing", "body": BODIES[1]},
                ]
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    env = _starter_env(user_bin, tmp_path)
    monkeypatch.setenv("PATH", env["PATH"])
    monkeypatch.setenv("SCENEVOICE_TOOLS_FILE", env["SCENEVOICE_TOOLS_FILE"])
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)

    assert main(["synth", str(plan), "--out", str(out), "--voice", "af_heart", "--model", "local-kokoro"]) == 0
    capsys.readouterr()
    synth_pid = int(pid_file.read_text())
    assert _wait_pid_gone(synth_pid, timeout=3.0)
    rec = json.loads((out / "synth_record.json").read_text(encoding="utf-8"))
    assert [s["model"] for s in rec["scenes"]] == ["local-kokoro", "local-kokoro"]

    # Default align (implicit starter routing)
    assert main(["align", str(plan), str(out)], transcriber_factory=_poisoned_transcriber) == 0
    capsys.readouterr()
    align_pid_1 = int(pid_file.read_text())
    assert _wait_pid_gone(align_pid_1, timeout=3.0)
    assert (out / "line_timings.json").exists()

    # Explicit --aligner local
    assert main(["align", "--aligner", "local", str(plan), str(out)], transcriber_factory=_poisoned_transcriber) == 0
    capsys.readouterr()
    align_pid_2 = int(pid_file.read_text())
    assert _wait_pid_gone(align_pid_2, timeout=3.0)

    # Pack
    assert main(["pack", str(plan), str(out)]) == 0
    assert (out / "scene_manifest.csv").exists()
