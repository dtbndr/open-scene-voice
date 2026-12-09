"""Offline CLI end-to-end tests for `--model hf-tts`: language rejection, single warm child launch, and teardown."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np
from align_run_helper import NoTerminal
from cli_usage_helper import run_usage
from scipy.io import wavfile
from tools_helper import fake_tool

from scenevoice.cli.main import main
from scenevoice.tools.hf_tts import HF_TTS_COMMAND
from scenevoice.tools.settings import HF_TTS_MODEL

MODEL = "hf-tts"


def _error_line(captured) -> str:
    lines = [ln for ln in captured.err.splitlines() if "error:" in ln]
    assert len(lines) == 1
    return lines[0]


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        synchronize = 0x00100000
        wait_timeout = 0x00000102
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(synchronize, False, pid)
        if not handle:
            return False
        try:
            return int(kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0)) == wait_timeout
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_pid_exited(pid: int, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while _pid_alive(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def _fake_hf_wrapper(spawn_log: Path, pid_file: Path, req_log: Path) -> str:
    return (
        "import http.server, io, json, os, signal, struct, sys, wave\n"
        f"with open({str(spawn_log)!r}, 'a', encoding='utf-8') as f: f.write('spawn\\n')\n"
        f"with open({str(pid_file)!r}, 'w', encoding='utf-8') as f: f.write(str(os.getpid()))\n"
        "def _wav():\n"
        "    buf = io.BytesIO()\n"
        "    with wave.open(buf, 'wb') as wf:\n"
        "        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)\n"
        "        wf.writeframes(struct.pack('<h', 32000) * 1600)\n"
        "    return buf.getvalue()\n"
        "WAV = _wav()\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_POST(self):\n"
        "        n = int(self.headers.get('Content-Length', '0') or '0')\n"
        "        body = json.loads(self.rfile.read(n).decode('utf-8'))\n"
        f"        with open({str(req_log)!r}, 'a', encoding='utf-8') as f:\n"
        "            f.write(json.dumps(body) + '\\n')\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Type', 'audio/wav')\n"
        "        self.send_header('Content-Length', str(len(WAV)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(WAV)\n"
        "srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)\n"
        "port = srv.server_address[1]\n"
        "def _stop(*a): raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM, _stop)\n"
        "print(f'READY http://127.0.0.1:{port}', flush=True)\n"
        "try:\n"
        "    srv.serve_forever(poll_interval=0.05)\n"
        "except (KeyboardInterrupt, SystemExit):\n"
        "    pass\n"
        "finally:\n"
        "    srv.server_close()\n"
    )


def test_p1_cli_rejects_language_with_hf_tts_hint(probes, capsys):
    # P1: --language is refused at CLI parse time for hf-tts with its provider hint.
    captured = run_usage(
        probes,
        ["plan.json", "--out", str(probes.out), "--model", MODEL, "--voice", "serena", "--language", "en-GB"],
        capsys,
    )
    assert _error_line(captured) == (
        "scenevoice synth: error: argument --language: not supported with a Hugging Face TTS model "
        "(Hugging Face TTS voices use the configured model's language in this release)"
    )


def test_p0_cli_hf_tts_e2e_one_warm_launch_and_clean_teardown(tmp_path, monkeypatch, capsys):
    # P0: CLI synth --model hf-tts voices all scenes with one warm wrapper launch, records model_ref, and leaves no child running.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", NoTerminal())

    user_bin = tmp_path / "user-bin"
    spawn_log = tmp_path / "spawns.log"
    pid_file = tmp_path / "wrapper.pid"
    req_log = tmp_path / "requests.jsonl"
    fake_tool(user_bin, HF_TTS_COMMAND, _fake_hf_wrapper(spawn_log, pid_file, req_log))

    model_dir = tmp_path / "hf-model"
    model_dir.mkdir()
    monkeypatch.setenv("PATH", str(user_bin))
    monkeypatch.setenv(HF_TTS_MODEL, str(model_dir))
    monkeypatch.setenv("SCENEVOICE_TOOLS_FILE", str(tmp_path / "tools.env"))

    plan_path = tmp_path / "plan.json"
    plan_path.write_text(
        json.dumps(
            {
                "scenes": [
                    {"ordinal": 1, "title": "One", "body": "First scene."},
                    {"ordinal": 2, "title": "Two", "body": "Second scene."},
                ]
            }
        ),
        encoding="utf-8",
    )
    out_dir = tmp_path / "pack"

    code = main(
        [
            "synth",
            str(plan_path),
            "--out",
            str(out_dir),
            "--model",
            MODEL,
            "--voice",
            "serena",
            "--instruction",
            "Speak warmly.",
        ]
    )
    cap = capsys.readouterr()
    assert code == 0, cap.err
    assert cap.out == ""

    # Exactly one warm child process launched for both scenes
    assert len(spawn_log.read_text(encoding="utf-8").splitlines()) == 1
    reqs = [json.loads(line) for line in req_log.read_text(encoding="utf-8").splitlines()]
    assert len(reqs) == 2
    assert [r["input"] for r in reqs] == ["First scene.", "Second scene."]
    assert all(r["instructions"] == "Speak warmly." for r in reqs)

    # Child process is torn down on exit
    pid = int(pid_file.read_text(encoding="utf-8").strip())
    assert _wait_pid_exited(pid), f"hf-tts child pid {pid} still alive after teardown"

    # WAV normalized and synth_record.json carries model_ref
    rate, samples = wavfile.read(out_dir / "audio" / "001.wav")
    assert rate == 24000
    assert samples.ndim == 1 and samples.dtype == np.int16
    assert int(np.max(np.abs(samples))) <= 29205

    record = json.loads((out_dir / "synth_record.json").read_text(encoding="utf-8"))
    assert len(record["scenes"]) == 2
    assert all(e["model"] == MODEL and e["model_ref"] == str(model_dir) for e in record["scenes"])
