"""Offline CLI tests for `--model local-http`: usage, end-to-end synth + redo + local align, display name."""

from __future__ import annotations

import http.server
import io
import json
import struct
import sys
import threading
import wave
from contextlib import contextmanager
from typing import Any

import numpy as np
from align_run_helper import BODIES, NoTerminal, pack_dir
from record_helper import sha_of, write_record
from scipy.io import wavfile

from scenevoice.cli.main import main
from scenevoice.pack import (
    SAMPLE_FRAMES_PER_TIMELINE_FRAME,
    check_line_timings,
    check_pack_plan,
)
from scenevoice.synth import load_scene_wavs
from scenevoice.tools.settings import (
    LOCAL_HTTP_ASR_URL,
    LOCAL_HTTP_MODEL,
    LOCAL_HTTP_URL,
)

MODEL = "local-http"


def _pcm16_wav(sample_rate: int = 16000, frames: int = 1600, *, amplitude: int = 32000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", amplitude) * frames)
    return buf.getvalue()


@contextmanager
def _http_stub(handler_fn):
    """Run an in-process HTTP server bound to 127.0.0.1:0."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else b""
            status, headers, resp_body = handler_fn(self.path, dict(self.headers), body)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            if resp_body is not None and "Content-Length" not in headers:
                self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            if resp_body:
                self.wfile.write(resp_body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5.0)


def test_p1_align_unavailable_names_local_http_display_name(tmp_path, monkeypatch, capsys):
    # P1: run_align displays "Local HTTP" (not "Local_http") when no local aligner is available on a local-http pack.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(sys, "stdin", NoTerminal())

    plan, out, wavs = pack_dir(tmp_path, BODIES[:1])
    entry = {
        "ordinal": 1,
        "sha256": sha_of(wavs[0]),
        "voice": "alloy",
        "model": MODEL,
        "instruction": "Calm.",
        "alignment": None,
    }
    write_record(out, entry)

    def poisoned_transcriber(key):
        raise AssertionError("OpenRouter must not be touched for a local-http pack")

    code = main(["align", str(plan), str(out)], transcriber_factory=poisoned_transcriber)
    captured = capsys.readouterr()
    assert code == 1 and captured.out == ""
    assert "This pack uses Local HTTP, so line markers are found on your computer" in captured.err
    assert LOCAL_HTTP_ASR_URL in captured.err and "scenevoice tools set" in captured.err
    assert "Local_http" not in captured.err


def test_p0_e2e_synth_redo_and_local_align_over_loopback_stub(tmp_path, monkeypatch, capsys):
    # P0 + security (key leak, paid call without confirm): offline synth (all + --scene N with --instruction) and
    # local align against an in-process loopback stub server; 24 kHz mono -1 dBFS WAVs, no Authorization header,
    # empty stdout, and fresh line_timings.json without hosted keys.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", NoTerminal())
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-SENTINEL-never-sent")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-SENTINEL-never-sent")

    received: list[tuple[str, dict[str, str], dict[str, Any]]] = []
    asr_received: list[tuple[str, dict[str, str], bytes]] = []
    source_wav = _pcm16_wav(sample_rate=16000, frames=1600, amplitude=32000)
    asr_replies = [
        json.dumps(
            {
                "text": "Welcome back.",
                "words": [
                    {"word": "Welcome", "start": 0.05, "end": 0.3},
                    {"word": "back.", "start": 0.32, "end": 0.6},
                ],
            }
        ).encode("utf-8"),
        json.dumps(
            {
                "text": "Here we go.",
                "segments": [
                    {
                        "words": [
                            {"word": "Here", "start": 0.1, "end": 0.25},
                            {"word": "we", "start": 0.28, "end": 0.4},
                            {"word": "go.", "start": 0.42, "end": 0.65},
                        ]
                    }
                ],
            }
        ).encode("utf-8"),
    ]

    def handler(path: str, headers: dict[str, str], body: bytes):
        if path == "/v1/audio/speech":
            payload = json.loads(body.decode("utf-8"))
            received.append((path, headers, payload))
            return 200, {"Content-Type": "audio/wav"}, source_wav
        if path == "/v1/audio/transcriptions":
            reply = asr_replies[len(asr_received)]
            asr_received.append((path, headers, body))
            return 200, {"Content-Type": "application/json"}, reply
        return 404, {"Content-Type": "text/plain"}, b"not found"

    plan_path = tmp_path / "plan.json"
    plan_doc = {
        "scenes": [
            {"ordinal": 1, "title": "Opening", "body": "Welcome back."},
            {"ordinal": 2, "title": "Next", "body": "Here we go."},
        ]
    }
    plan_path.write_text(json.dumps(plan_doc), encoding="utf-8")
    out_dir = tmp_path / "pack"

    with _http_stub(handler) as port:
        monkeypatch.setenv(LOCAL_HTTP_URL, f"http://127.0.0.1:{port}")
        monkeypatch.setenv(LOCAL_HTTP_MODEL, "stub-tts")

        # Full synth with --instruction
        code = main([
            "synth", str(plan_path), "--out", str(out_dir),
            "--model", MODEL, "--voice", "my-voice", "--instruction", "Speak calmly.",
        ])
        cap = capsys.readouterr()
        assert code == 0, cap.err
        assert cap.out == ""
        assert len(received) == 2
        for path, headers, payload in received:
            assert path == "/v1/audio/speech"
            assert not any(k.lower() == "authorization" for k in headers)
            assert payload["model"] == "stub-tts"
            assert payload["voice"] == "my-voice"
            assert payload["response_format"] == "wav"
            assert payload["instructions"] == "Speak calmly."

        # Verify WAV invariants: 24 kHz mono 16-bit PCM with -1 dBFS peak ceiling
        rate, samples = wavfile.read(out_dir / "audio" / "001.wav")
        assert rate == 24000
        assert samples.ndim == 1 and samples.dtype == np.int16
        assert int(np.max(np.abs(samples))) <= 29205

        # Verify synth_record.json carries instruction and null alignment (no language key)
        record = json.loads((out_dir / "synth_record.json").read_text(encoding="utf-8"))
        assert len(record["scenes"]) == 2
        assert record["scenes"][0]["model"] == MODEL
        assert record["scenes"][0]["instruction"] == "Speak calmly."
        assert "language" not in record["scenes"][0]
        assert record["scenes"][0]["alignment"] is None

        # Redo --scene 1 with matching --instruction
        code_redo = main([
            "synth", str(plan_path), "--out", str(out_dir),
            "--model", MODEL, "--voice", "my-voice", "--instruction", "Speak calmly.",
            "--scene", "1",
        ])
        cap_redo = capsys.readouterr()
        assert code_redo == 0, cap_redo.err
        assert cap_redo.out == ""
        assert len(received) == 3

        # Local align runs end-to-end over the loopback stub via the real default local_aligner_factory,
        # without touching OpenRouter or sending any Authorization header, and writes fresh line_timings.json.
        def poisoned_transcriber(key):
            raise AssertionError("OpenRouter must not be called for local-http align")

        code_align = main(
            ["align", str(plan_path), str(out_dir)],
            transcriber_factory=poisoned_transcriber,
        )
        cap_align = capsys.readouterr()
        assert code_align == 0, cap_align.err
        assert cap_align.out == ""
        assert len(asr_received) == 2
        for path, headers, body in asr_received:
            assert path == "/v1/audio/transcriptions"
            assert not any(k.lower() == "authorization" for k in headers)
            assert b"SENTINEL" not in body
            assert b'name="model"\r\n\r\nwhisper-1\r\n' in body
            assert b'name="response_format"\r\n\r\nverbose_json\r\n' in body
            assert b'name="timestamp_granularities[]"\r\n\r\nword\r\n' in body

        scenes = check_pack_plan(plan_path, None)
        wavs = load_scene_wavs(scenes, out_dir, SAMPLE_FRAMES_PER_TIMELINE_FRAME)
        checked = check_line_timings(out_dir, scenes, wavs)
        assert not isinstance(checked, str)
        freshness, absent = checked
        assert not absent and sorted(freshness.fresh) == [1, 2] and freshness.unusable == []
