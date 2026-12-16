"""P0 and security (cross-origin request) tests for hardened loopback HTTP server."""

from __future__ import annotations

import base64
import http.client
import io
import json
import math
import socket
import sys
import threading
import time
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from scenevoice.align.parse_transcription import parse_transcription
from scenevoice.tools.local_http import (
    probe_local_http,
    synthesize_local_http,
    transcribe_local_http,
)
from scenevoice_local import server as server_mod
from scenevoice_local.discovery import DiscoveredTtsModel
from scenevoice_local.offline import ClientInputError


def _make_wav_bytes(sample_rate: int = 24000, n_frames: int = 2400) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


def _make_model(
    *,
    model_id: str = "kokoro-en-v0_19",
    pack: str | None = "kokoro",
    speakers: list[str] | None = None,
    n_speakers: int | None = None,
) -> DiscoveredTtsModel:
    spk = speakers if speakers is not None else ["af_bella", "am_michael"]
    count = n_speakers if n_speakers is not None else len(spk)
    speaker_map = {name: idx for idx, name in enumerate(spk)}
    return DiscoveredTtsModel(
        id=model_id,
        pack=pack,
        model_dir=Path("/tmp/fake-model"),
        onnx_path=Path("/tmp/fake-model/model.onnx"),
        tokens_path=Path("/tmp/fake-model/tokens.txt"),
        voices_path=Path("/tmp/fake-model/voices.bin"),
        model_type="kokoro",
        language="en-us",
        display_language="English",
        sample_rate=24000,
        n_speakers=count,
        speakers=spk,
        speaker_map=speaker_map,
        default_speaker=spk[0],
        max_token_len=None,
        per_sentence=False,
        metadata={},
    )


class _StubTtsEngine:
    def __init__(
        self,
        model: DiscoveredTtsModel | None = None,
        *,
        on_synthesize: Any = None,
    ) -> None:
        self.model = model or _make_model()
        self.calls: list[tuple[str, str | None, float]] = []
        self._on_synthesize = on_synthesize
        self._wav = _make_wav_bytes(sample_rate=self.model.sample_rate)

    def synthesize(self, text: str, *, voice: str | None = None, speed: float = 1.0) -> bytes:
        self.calls.append((text, voice, speed))
        if self._on_synthesize is not None:
            return self._on_synthesize(text, voice, speed)
        return self._wav


class _StubAsrEngine:
    def __init__(self, *, on_transcribe: Any = None) -> None:
        self.calls: list[bytes] = []
        self._on_transcribe = on_transcribe

    def transcribe(self, wav_bytes: bytes) -> dict[str, Any]:
        self.calls.append(wav_bytes)
        if self._on_transcribe is not None:
            return self._on_transcribe(wav_bytes)
        words = [
            {"word": "hello", "start": 0.0, "end": 0.4},
            {"word": "world", "start": 0.45, "end": 0.9},
        ]
        return {
            "text": "hello world",
            "words": words,
            "segments": [
                {"id": 0, "start": 0.0, "end": 0.9, "text": "hello world", "words": list(words)}
            ],
        }


@contextmanager
def _running_server(
    *,
    mode: str = "all",
    tts_engine: Any = None,
    asr_engine: Any = None,
) -> Iterator[tuple[server_mod.LocalHttpServer, int]]:
    srv = server_mod.create_server(
        host="127.0.0.1",
        port=0,
        mode=mode,
        tts_engine=tts_engine,
        asr_engine=asr_engine,
    )
    port = int(srv.server_address[1])
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield srv, port
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5.0)


def _raw_http(port: int, raw_request: bytes, *, timeout: float = 5.0) -> tuple[int, dict[str, str], bytes]:
    """Send raw HTTP bytes to 127.0.0.1:port and parse status, lowercase headers, and body."""
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        try:
            sock.sendall(raw_request)
        except (BrokenPipeError, ConnectionResetError):
            pass
        chunks: list[bytes] = []
        while True:
            try:
                data = sock.recv(65536)
            except (TimeoutError, ConnectionResetError):
                break
            if not data:
                break
            chunks.append(data)
    raw = b"".join(chunks)
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("iso-8859-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return status, headers, body


def _build_multipart(
    fields: list[tuple[str, bytes | str, str | None]],
    *,
    boundary: str = "test-boundary-123",
) -> tuple[str, bytes]:
    parts: list[bytes] = []
    b_bytes = boundary.encode("ascii")
    for name, value, filename in fields:
        disp = f'Content-Disposition: form-data; name="{name}"'
        if filename is not None:
            disp += f'; filename="{filename}"'
        raw_val = value.encode("utf-8") if isinstance(value, str) else value
        parts.append(b"--" + b_bytes + b"\r\n" + disp.encode("utf-8") + b"\r\n\r\n" + raw_val + b"\r\n")
    parts.append(b"--" + b_bytes + b"--\r\n")
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


# ---------------------------------------------------------------------------
# Socket binding & perimeter security (P2, security: cross-origin request)
# ---------------------------------------------------------------------------


def test_socket_binding_loopback_only_and_socket_options(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rule: server binds 127.0.0.1 only with OS-appropriate reuse option and never SO_REUSEPORT (P2, security: cross-origin request)."""
    with pytest.raises(ValueError, match="127\\.0\\.0\\.1"):
        server_mod.create_server(host="0.0.0.0", port=0, mode="all")

    recorded: list[tuple[int, int, int]] = []
    orig_setsockopt = socket.socket.setsockopt

    def _spy_setsockopt(self: socket.socket, level: int, optname: int, value: Any, *args: Any) -> Any:
        if isinstance(value, int):
            recorded.append((level, optname, value))
        return orig_setsockopt(self, level, optname, value, *args)

    monkeypatch.setattr(socket.socket, "setsockopt", _spy_setsockopt)
    srv = server_mod.create_server(host="127.0.0.1", port=0, mode="all")
    try:
        assert srv.server_address[0] == "127.0.0.1"
        assert srv.daemon_threads is True
        opt_names = [opt for _lvl, opt, _val in recorded]
        reuseport = getattr(socket, "SO_REUSEPORT", None)
        if reuseport is not None:
            assert reuseport not in opt_names
        if sys.platform == "win32":
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None:
                assert exclusive in opt_names
        else:
            assert socket.SO_REUSEADDR in opt_names
    finally:
        srv.server_close()


def test_origin_header_rejected_without_cors_headers() -> None:
    """Rule: any Origin header returns 403 JSON and never emits Access-Control-* headers (P2, security: cross-origin request)."""
    with _running_server(mode="all", tts_engine=_StubTtsEngine(), asr_engine=_StubAsrEngine()) as (_srv, port):
        # Positive control: no Origin -> 200 and no Access-Control-* headers.
        status_ok, hdrs_ok, _ = _raw_http(
            port, f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode()
        )
        assert status_ok == 200
        assert not any(k.startswith("access-control-") for k in hdrs_ok)

        for origin in ("http://evil.example", "null", ""):
            status, hdrs, body = _raw_http(
                port,
                f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: {origin}\r\nConnection: close\r\n\r\n".encode(),
            )
            assert status == 403
            assert not any(k.startswith("access-control-") for k in hdrs)
            assert "error" in json.loads(body)


def test_host_header_strict_port_bound_loopback_allowlist() -> None:
    """Rule: only 127.0.0.1:<port> and localhost:<port> (case-insensitive) are accepted; missing/duplicate/other Host returns 403 JSON (P2, security: cross-origin request)."""
    with _running_server(mode="all", tts_engine=_StubTtsEngine(), asr_engine=_StubAsrEngine()) as (_srv, port):
        for good_host in (f"127.0.0.1:{port}", f"localhost:{port}", f"LOCALHOST:{port}"):
            status, _, _ = _raw_http(
                port, f"GET /health HTTP/1.1\r\nHost: {good_host}\r\nConnection: close\r\n\r\n".encode()
            )
            assert status == 200, f"expected 200 for {good_host!r}, got {status}"

        bad_requests = [
            b"GET /health HTTP/1.1\r\nConnection: close\r\n\r\n",  # missing Host
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nHost: evil.example\r\nConnection: close\r\n\r\n".encode(),
            b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",  # portless when port != 80
            b"GET /health HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n",
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1.evil:{port}\r\nConnection: close\r\n\r\n".encode(),
            b"GET /health HTTP/1.1\r\nHost: 127.0.0.1:9999\r\nConnection: close\r\n\r\n",
            f"GET /health HTTP/1.1\r\nHost: 0.0.0.0:{port}\r\nConnection: close\r\n\r\n".encode(),
        ]
        for raw in bad_requests:
            status, _, body = _raw_http(port, raw)
            assert status == 403, f"expected 403 for {raw!r}, got {status}"
            assert "error" in json.loads(body)

    # Portless 127.0.0.1 and localhost allowed ONLY when port == 80.
    assert server_mod.is_allowed_host("127.0.0.1", 80) is True
    assert server_mod.is_allowed_host("LOCALHOST", 80) is True
    assert server_mod.is_allowed_host("127.0.0.1", 8080) is False
    assert server_mod.is_allowed_host("localhost", 8080) is False


# ---------------------------------------------------------------------------
# Framing & bounded memory perimeter (P0, bounded memory)
# ---------------------------------------------------------------------------


def test_uri_too_long_returns_414_json() -> None:
    """Rule: URI > 65536 bytes returns 414 JSON (P0, bounded memory)."""
    with _running_server(mode="all", tts_engine=_StubTtsEngine()) as (_srv, port):
        long_path = "/" + ("a" * (server_mod.MAX_URI_BYTES + 10))
        status, hdrs, body = _raw_http(
            port, f"GET {long_path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode()
        )
        assert status == 414
        assert "application/json" in hdrs.get("content-type", "")
        assert "error" in json.loads(body)


def test_post_framing_transfer_encoding_and_content_length_rejected() -> None:
    """Rule: POST rejects Transfer-Encoding (400), missing Content-Length (411), and duplicate/negative/invalid Content-Length (400) (P0, bounded memory)."""
    with _running_server(mode="all", tts_engine=_StubTtsEngine()) as (_srv, port):
        cases = [
            (
                f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n0\r\n\r\n",
                400,
            ),
            (
                f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n",
                411,
            ),
            (
                f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: 2\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{{}}",
                400,
            ),
            (
                f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: -5\r\nConnection: close\r\n\r\n",
                400,
            ),
            (
                f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: abc\r\nConnection: close\r\n\r\n",
                400,
            ),
        ]
        for raw, expected in cases:
            status, _, body = _raw_http(port, raw.encode())
            assert status == expected, f"expected {expected} for {raw!r}, got {status}"
            assert "error" in json.loads(body)


def test_body_caps_enforced_before_reading_rfile(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rule: TTS (>64 KiB) and ASR (>105 MiB body or >100 MiB WAV) body caps return 413 JSON before reading unbounded bytes (P0, bounded memory)."""
    with _running_server(mode="all", tts_engine=_StubTtsEngine(), asr_engine=_StubAsrEngine()) as (_srv, port):
        # TTS body > 64 KiB (send full 64 KiB + 1 byte payload so a bypassed cap fails fast instead of hanging)
        oversized_tts = json.dumps({"model": "tts-1", "input": "a" * (server_mod.MAX_TTS_BODY_BYTES + 1)}).encode()
        assert len(oversized_tts) > server_mod.MAX_TTS_BODY_BYTES
        status_tts, _, body_tts = _raw_http(
            port,
            (
                f"POST /v1/audio/speech HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Content-Type: application/json\r\n"
                f"Content-Length: {len(oversized_tts)}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode()
            + oversized_tts,
        )
        assert status_tts == 413
        assert "error" in json.loads(body_tts)

        # ASR Content-Length > 105 MiB rejected purely from header without sending/allocating 105 MB
        over_asr_len = server_mod.MAX_ASR_BODY_BYTES + 1
        status_asr, _, body_asr = _raw_http(
            port,
            (
                f"POST /v1/audio/transcriptions HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Content-Type: multipart/form-data; boundary=x\r\n"
                f"Content-Length: {over_asr_len}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode(),
        )
        assert status_asr == 413
        assert "error" in json.loads(body_asr)

        # Decoded WAV part > MAX_ASR_WAV_BYTES rejected with 413 without allocating 100 MB
        monkeypatch.setattr(server_mod, "MAX_ASR_WAV_BYTES", 64)
        ct, mp_body = _build_multipart([("file", b"R" * 100, "big.wav"), ("model", "whisper-1", None)])
        status_wav, _, body_wav = _raw_http(
            port,
            (
                f"POST /v1/audio/transcriptions HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Content-Type: {ct}\r\n"
                f"Content-Length: {len(mp_body)}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode()
            + mp_body,
        )
        assert status_wav == 413
        assert "error" in json.loads(body_wav)


# ---------------------------------------------------------------------------
# Endpoints, mode gating, concurrency & 400 error mapping (P0, WS68 contract)
# ---------------------------------------------------------------------------


def test_health_stays_responsive_while_tts_holds_inference_lock() -> None:
    """Rule: GET /health returns {ok, mode} and stays responsive while a slow synthesis holds the inference lock (P0, WS68 contract)."""
    entered = threading.Event()
    release = threading.Event()

    def _slow_synth(_text: str, _voice: str | None, _speed: float) -> bytes:
        entered.set()
        release.wait(timeout=5.0)
        return _make_wav_bytes()

    with _running_server(mode="all", tts_engine=_StubTtsEngine(on_synthesize=_slow_synth), asr_engine=_StubAsrEngine()) as (_srv, port):
        tts_result: list[int] = []

        def _call_tts() -> None:
            payload = json.dumps({"model": "tts-1", "input": "hello"}).encode()
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            conn.request("POST", "/v1/audio/speech", body=payload, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            resp.read()
            tts_result.append(resp.status)
            conn.close()

        worker = threading.Thread(target=_call_tts, daemon=True)
        worker.start()
        assert entered.wait(timeout=3.0), "TTS worker did not enter synthesize"

        t0 = time.monotonic()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
        conn.request("GET", "/health")
        resp = conn.getresponse()
        health_body = json.loads(resp.read())
        elapsed = time.monotonic() - t0
        conn.close()

        release.set()
        worker.join(timeout=3.0)

        assert resp.status == 200
        assert health_body == {"ok": True, "mode": "all"}
        assert elapsed < 1.0
        assert tts_result == [200]


def test_models_endpoint_lists_only_loaded_engines_with_exact_metadata() -> None:
    """Rule: GET /v1/models lists only loaded engines with exact WS68 metadata for all, tts, and asr modes (P0, WS68 contract)."""
    model = _make_model()
    with _running_server(mode="all", tts_engine=_StubTtsEngine(model), asr_engine=_StubAsrEngine()) as (_srv, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request("GET", "/v1/models")
        resp = conn.getresponse()
        data = json.loads(resp.read())
        conn.close()
        assert resp.status == 200
        assert data == {
            "object": "list",
            "data": [
                {
                    "id": model.id,
                    "object": "model",
                    "kind": "tts",
                    "speakers": ["af_bella", "am_michael"],
                    "default_speaker": "af_bella",
                    "model_type": "kokoro",
                    "language": "en-us",
                    "sample_rate": 24000,
                    "supports_instructions": False,
                    "supports_cloning": False,
                    "requires_espeak": True,
                },
                {"id": "base.en", "object": "model", "kind": "asr"},
            ],
        }

    with _running_server(mode="tts", tts_engine=_StubTtsEngine(model), asr_engine=None) as (_srv, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request("GET", "/v1/models")
        data_tts = json.loads(conn.getresponse().read())
        conn.close()
        assert [entry["kind"] for entry in data_tts["data"]] == ["tts"]

    with _running_server(mode="asr", tts_engine=None, asr_engine=_StubAsrEngine()) as (_srv, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request("GET", "/v1/models")
        data_asr = json.loads(conn.getresponse().read())
        conn.close()
        assert [entry["kind"] for entry in data_asr["data"]] == ["asr"]


def test_speech_endpoint_contract_aliases_mode_gating_and_400_mapping() -> None:
    """Rule: POST /v1/audio/speech enforces mode gating, model aliases, voice/speed/format validation, and 400 mapping (P0, WS68 contract)."""
    # 404 when TTS disabled (--mode asr)
    with _running_server(mode="asr", tts_engine=None, asr_engine=_StubAsrEngine()) as (_srv, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request(
            "POST",
            "/v1/audio/speech",
            body=json.dumps({"model": "tts-1", "input": "hi"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        body = json.loads(resp.read())
        conn.close()
        assert resp.status == 404
        assert "error" in body

    # Built-in kokoro pack: accepts tts-1, default, model.id, and own pack alias ("kokoro"); rejects other pack alias ("piper").
    kokoro_engine = _StubTtsEngine(_make_model(model_id="kokoro-en-v0_19", pack="kokoro"))
    with _running_server(mode="tts", tts_engine=kokoro_engine) as (_srv, port):
        for ok_payload in (
            {"model": "tts-1", "input": "hello", "instructions": "ignored cleanly"},
            {"model": "default", "input": "hello", "voice": "am_michael", "speed": 0.5, "response_format": "wav"},
            {"model": "kokoro-en-v0_19", "input": "hello", "speed": 2.0},
            {"model": "kokoro", "input": "hello"},
        ):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            conn.request("POST", "/v1/audio/speech", body=json.dumps(ok_payload).encode(), headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            wav = resp.read()
            conn.close()
            assert resp.status == 200, f"failed for {ok_payload!r}"
            assert resp.getheader("Content-Type") == "audio/wav"
            assert wav.startswith(b"RIFF")

        bad_bodies: list[bytes] = [
            b"{malformed json",
            b'["not-an-object"]',
            json.dumps({"model": "piper", "input": "hi"}).encode(),  # another pack's alias
            json.dumps({"model": "unknown-model", "input": "hi"}).encode(),
            json.dumps({"model": "tts-1", "input": "   "}).encode(),
            json.dumps({"model": "tts-1", "input": "hi", "voice": "no_such_voice"}).encode(),
            json.dumps({"model": "tts-1", "input": "hi", "voice": 123}).encode(),
            json.dumps({"model": "tts-1", "input": "hi", "response_format": "mp3"}).encode(),
            json.dumps({"model": "tts-1", "input": "hi", "speed": True}).encode(),
            json.dumps({"model": "tts-1", "input": "hi", "speed": 0.49}).encode(),
            json.dumps({"model": "tts-1", "input": "hi", "speed": 2.01}).encode(),
            b'{"model": "tts-1", "input": "hi", "speed": NaN}',
        ]
        for raw_body in bad_bodies:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            conn.request("POST", "/v1/audio/speech", body=raw_body, headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            err = json.loads(resp.read())
            conn.close()
            assert resp.status == 400, f"expected 400 for {raw_body!r}, got {resp.status}"
            assert "error" in err

    # Custom model (pack=None) single-speaker: rejects ANY pack alias, accepts "0"/"default", maps ClientInputError -> 400.
    def _empty_phoneme(text: str, _voice: str | None, _speed: float) -> bytes:
        if text == "!!!":
            raise ClientInputError("Input text produced no speakable phonemes")
        return _make_wav_bytes()

    custom_engine = _StubTtsEngine(
        _make_model(model_id="my-custom-vits", pack=None, speakers=["default"], n_speakers=1),
        on_synthesize=_empty_phoneme,
    )
    with _running_server(mode="tts", tts_engine=custom_engine) as (_srv, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request("POST", "/v1/audio/speech", body=json.dumps({"model": "my-custom-vits", "input": "hi", "voice": "0"}).encode(), headers={"Content-Type": "application/json"})
        assert conn.getresponse().status == 200
        conn.close()

        for bad in ({"model": "kokoro", "input": "hi"}, {"model": "tts-1", "input": "!!!"}):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            conn.request("POST", "/v1/audio/speech", body=json.dumps(bad).encode(), headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            assert resp.status == 400
            assert "error" in json.loads(resp.read())
            conn.close()


def test_transcriptions_endpoint_contract_mode_gating_and_400_mapping() -> None:
    """Rule: POST /v1/audio/transcriptions enforces mode gating, multipart/field validation, and 400 mapping (P0, WS68 contract)."""
    # 404 when ASR disabled (--mode tts)
    with _running_server(mode="tts", tts_engine=_StubTtsEngine(), asr_engine=None) as (_srv, port):
        ct, mp = _build_multipart([("file", _make_wav_bytes(), "scene.wav")])
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request("POST", "/v1/audio/transcriptions", body=mp, headers={"Content-Type": ct})
        resp = conn.getresponse()
        assert resp.status == 404
        assert "error" in json.loads(resp.read())
        conn.close()

    def _on_transcribe(wav: bytes) -> dict[str, Any]:
        if wav == b"corrupt-wav":
            raise ClientInputError("Invalid or unsupported WAV audio")
        return _StubAsrEngine().transcribe(wav)

    with _running_server(mode="asr", asr_engine=_StubAsrEngine(on_transcribe=_on_transcribe)) as (_srv, port):
        # Happy path with optional fields
        ct, mp = _build_multipart(
            [
                ("file", _make_wav_bytes(), "scene.wav"),
                ("model", "base.en", None),
                ("response_format", "verbose_json", None),
                ("timestamp_granularities[]", "word", None),
                ("language", "en", None),
            ]
        )
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request("POST", "/v1/audio/transcriptions", body=mp, headers={"Content-Type": ct})
        resp = conn.getresponse()
        doc = json.loads(resp.read())
        conn.close()
        assert resp.status == 200
        assert doc["text"] == "hello world"
        assert len(doc["words"]) == 2
        assert len(doc["segments"][0]["words"]) == 2

        # Bad multipart / missing file / empty file / bad model / bad format / corrupt WAV -> 400
        bad_requests: list[tuple[str, bytes]] = [
            ("application/json", b"{}"),
            ("multipart/form-data; boundary=abc", b"not-valid-multipart"),
            _build_multipart([("model", "whisper-1", None)]),  # missing file
            _build_multipart([("file", b"", "empty.wav")]),  # empty file
            _build_multipart([("file", _make_wav_bytes(), "a.wav"), ("model", "large-v3", None)]),
            _build_multipart([("file", _make_wav_bytes(), "a.wav"), ("response_format", "srt", None)]),
            _build_multipart([("file", b"corrupt-wav", "bad.wav")]),
        ]
        for bad_ct, bad_body in bad_requests:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            conn.request("POST", "/v1/audio/transcriptions", body=bad_body, headers={"Content-Type": bad_ct})
            resp = conn.getresponse()
            err = json.loads(resp.read())
            conn.close()
            assert resp.status == 400, f"expected 400 for ct={bad_ct!r}, got {resp.status}"
            assert "error" in err


# ---------------------------------------------------------------------------
# Cross-contract WS68 integration with real scenevoice.tools.local_http (P0)
# ---------------------------------------------------------------------------


def test_ws68_cross_contract_round_trip_with_scenevoice_local_http() -> None:
    """Rule: real server.py round-trips with scenevoice.tools.local_http probe, synth, transcribe, and parse_transcription (P0, WS68 integration)."""
    tts = _StubTtsEngine(_make_model())
    asr = _StubAsrEngine()
    with _running_server(mode="all", tts_engine=tts, asr_engine=asr) as (_srv, port):
        base_url = f"http://127.0.0.1:{port}"
        assert probe_local_http(base_url) is None

        wav = synthesize_local_http(
            base_url,
            "tts-1",
            "af_bella",
            "Hello world",
            instruction="warm tone",
        )
        assert isinstance(wav, bytes), f"expected WAV bytes, got {wav!r}"
        assert wav.startswith(b"RIFF")

        raw_json = transcribe_local_http(base_url, "whisper-1", wav)
        assert isinstance(raw_json, bytes), f"expected JSON bytes, got {raw_json!r}"

        heard = parse_transcription(raw_json, allow_segment_words=True)
        assert heard == [("hello", 0.0), ("world", 0.45)]


# ---------------------------------------------------------------------------
# P0: Pocket TTS cloning HTTP contract (GET /v1/models & POST /v1/audio/speech)
# ---------------------------------------------------------------------------


def _make_pocket_model() -> DiscoveredTtsModel:
    return DiscoveredTtsModel(
        id="sherpa-onnx-pocket-tts-int8-2026-01-26",
        pack="pocket",
        model_dir=Path("/tmp/fake-pocket"),
        onnx_path=None,
        tokens_path=None,
        voices_path=None,
        model_type="pocket",
        language="en-us",
        display_language=None,
        sample_rate=24000,
        n_speakers=1,
        speakers=[],
        speaker_map={},
        default_speaker=None,
        max_token_len=None,
        per_sentence=False,
        metadata={},
        pocket_files=None,
        supports_cloning=True,
        requires_espeak=False,
    )


def _make_non_silent_wav(sample_rate: int = 8000, duration_s: float = 2.0) -> bytes:
    nframes = int(round(sample_rate * duration_s))
    t = np.arange(nframes, dtype=np.float64) / sample_rate
    pcm = (np.sin(2.0 * math.pi * 440.0 * t) * 16000.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class _StubCloningTtsEngine:
    def __init__(self, model: DiscoveredTtsModel | None = None) -> None:
        self.model = model or _make_pocket_model()
        self.calls: list[dict[str, Any]] = []
        self._wav = _make_wav_bytes(sample_rate=self.model.sample_rate)

    def synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        speed: float = 1.0,
        reference_audio: Any = None,
        reference_sample_rate: int | None = None,
        reference_text: str | None = None,
    ) -> bytes:
        self.calls.append(
            {
                "text": text,
                "voice": voice,
                "speed": speed,
                "reference_audio": reference_audio,
                "reference_sample_rate": reference_sample_rate,
                "reference_text": reference_text,
            }
        )
        return self._wav


def test_p0_models_endpoint_emits_pocket_cloning_capabilities() -> None:
    """P0: GET /v1/models emits supports_cloning=True, requires_espeak=False, default_speaker=None for Pocket."""
    engine = _StubCloningTtsEngine(_make_pocket_model())
    with _running_server(mode="tts", tts_engine=engine) as (_srv, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request("GET", "/v1/models")
        resp = conn.getresponse()
        data = json.loads(resp.read())
        conn.close()
        assert resp.status == 200
        assert data == {
            "object": "list",
            "data": [
                {
                    "id": "sherpa-onnx-pocket-tts-int8-2026-01-26",
                    "object": "model",
                    "kind": "tts",
                    "speakers": [],
                    "default_speaker": None,
                    "model_type": "pocket",
                    "language": "en-us",
                    "sample_rate": 24000,
                    "supports_instructions": False,
                    "supports_cloning": True,
                    "requires_espeak": False,
                }
            ],
        }


def test_p0_speech_cloning_contract_happy_path_and_400_413_bounds() -> None:
    """P0: POST /v1/audio/speech enforces cloning wire contract, voice/reference_text rules, and exact 400/413 status codes."""
    valid_wav = _make_non_silent_wav(sample_rate=8000, duration_s=2.0)
    valid_b64 = base64.b64encode(valid_wav).decode("ascii")
    short_b64 = base64.b64encode(_make_non_silent_wav(sample_rate=8000, duration_s=0.5)).decode("ascii")

    # 1. Non-cloning model rejects reference_audio with 400
    with _running_server(mode="tts", tts_engine=_StubTtsEngine(_make_model())) as (_srv, port):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request(
            "POST",
            "/v1/audio/speech",
            body=json.dumps({"model": "tts-1", "input": "hi", "reference_audio": valid_b64}).encode(),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        assert resp.status == 400
        assert "error" in json.loads(resp.read())
        conn.close()

    # 2. Cloning model happy paths + 400 + 413
    engine = _StubCloningTtsEngine(_make_pocket_model())
    with _running_server(mode="tts", tts_engine=engine) as (_srv, port):
        # Happy paths: omitted voice, null voice, arbitrary non-blank voice; omitted vs null vs str reference_text
        for payload, exp_voice, exp_ref_text in [
            ({"model": "pocket", "input": "hello", "reference_audio": valid_b64}, None, None),
            ({"model": "tts-1", "input": "hello", "voice": None, "reference_audio": valid_b64, "reference_text": None}, None, None),
            ({"model": "default", "input": "hello", "voice": "custom:alice", "reference_audio": valid_b64, "reference_text": "hi"}, "custom:alice", "hi"),
        ]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            conn.request("POST", "/v1/audio/speech", body=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            wav = resp.read()
            conn.close()
            assert resp.status == 200, f"failed for {payload!r}"
            assert wav.startswith(b"RIFF")
            last = engine.calls[-1]
            assert last["voice"] == exp_voice
            assert last["reference_text"] == exp_ref_text
            assert last["reference_sample_rate"] == 8000
            assert isinstance(last["reference_audio"], np.ndarray)

        # Body > 64 KiB (non-cloning cap) succeeds on cloning model up to 4 MiB
        med_wav = _make_non_silent_wav(sample_rate=24000, duration_s=2.0)  # ~96 KiB raw -> ~128 KiB b64
        med_body = json.dumps({"model": "pocket", "input": "hello", "reference_audio": base64.b64encode(med_wav).decode("ascii")}).encode()
        assert len(med_body) > server_mod.MAX_TTS_BODY_BYTES
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request("POST", "/v1/audio/speech", body=med_body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        assert resp.status == 200

        # 400 cases on cloning model
        bad_400_payloads: list[dict[str, Any]] = [
            {"model": "pocket", "input": "hello"},  # missing reference_audio
            {"model": "pocket", "input": "hello", "reference_audio": "   "},  # blank reference_audio
            {"model": "pocket", "input": "hello", "reference_audio": 123},  # non-string reference_audio
            {"model": "pocket", "input": "hello", "reference_audio": "!!!not-base64!!!"},  # invalid base64
            {"model": "pocket", "input": "hello", "reference_audio": base64.b64encode(b"not-wav").decode("ascii")},  # corrupt WAV
            {"model": "pocket", "input": "hello", "reference_audio": short_b64},  # out-of-bounds duration (<1.5s)
            {"model": "pocket", "input": "hello", "reference_audio": valid_b64, "reference_text": 123},  # bad reference_text type
            {"model": "pocket", "input": "hello", "reference_audio": valid_b64, "reference_text": True},  # bool reference_text
            {"model": "pocket", "input": "hello", "reference_audio": valid_b64, "voice": "   "},  # blank voice
        ]
        for bad in bad_400_payloads:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
            conn.request("POST", "/v1/audio/speech", body=json.dumps(bad).encode(), headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            err = json.loads(resp.read())
            conn.close()
            assert resp.status == 400, f"expected 400 for {bad!r}, got {resp.status}"
            assert "error" in err

        # 413: decoded reference_audio WAV > 2 MiB (body is ~2.7 MiB, below 4 MiB body cap)
        over_2mib_b64 = base64.b64encode(b"R" * (2 * 1024 * 1024 + 1)).decode("ascii")
        over_2mib_body = json.dumps({"model": "pocket", "input": "hello", "reference_audio": over_2mib_b64}).encode()
        assert len(over_2mib_body) < 4 * 1024 * 1024
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        conn.request("POST", "/v1/audio/speech", body=over_2mib_body, headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        err_2mib = json.loads(resp.read())
        conn.close()
        assert resp.status == 413
        assert "error" in err_2mib

        # 413: request body Content-Length > 4 MiB rejected before reading unbounded bytes
        over_4mib_len = 4 * 1024 * 1024 + 1
        status_4mib, _, body_4mib = _raw_http(
            port,
            (
                f"POST /v1/audio/speech HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Content-Type: application/json\r\n"
                f"Content-Length: {over_4mib_len}\r\n"
                f"Connection: close\r\n\r\n"
            ).encode(),
        )
        assert status_4mib == 413
        assert "error" in json.loads(body_4mib)
