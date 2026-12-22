"""Loopback-only local HTTP TTS client: perimeter security, probing, synthesis, bounds, and deadlines."""

from __future__ import annotations

import email.parser
import email.policy
import http.server
import io
import json
import os
import socket
import stat
import struct
import tempfile
import threading
import time
import wave
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.io import wavfile

import scenevoice.tools.local_http as local_http_mod
from scenevoice.tools.local_http import (
    LOCAL_HTTP_DEFAULT_ASR_MODEL,
    LOCAL_HTTP_DEFAULT_MODEL,
    LOCAL_HTTP_DESIGN_MAX_BYTES,
    LocalHttp,
    LocalHttpAsr,
    LocalHttpDesign,
    LocalHttpError,
    clone_local_http,
    design_local_http,
    find_local_http,
    find_local_http_asr,
    find_local_http_design,
    local_http_url_problem,
    normalize_local_http_url,
    probe_local_http,
    synthesize_local_http,
    transcribe_local_http,
)


def _pcm16_wav(sample_rate: int = 16000, frames: int = 400, *, channels: int = 1, amplitude: int = 30000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        sample = struct.pack("<h", amplitude) * channels
        wf.writeframes(sample * frames)
    return buf.getvalue()


def _float32_wav(sample_rate: int = 24000, frames: int = 400) -> bytes:
    buf = io.BytesIO()
    data = np.full(frames, 0.5, dtype=np.float32)
    wavfile.write(buf, sample_rate, data)
    return buf.getvalue()


@contextmanager
def _http_stub(handler_fn):
    """Run an in-process HTTP server bound to 127.0.0.1:0."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _dispatch(self, method: str) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else b""
            status, headers, resp_body = handler_fn(method, self.path, dict(self.headers), body)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            if resp_body is not None and "Content-Length" not in headers:
                self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            if resp_body:
                self.wfile.write(resp_body)

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5.0)


@contextmanager
def _raw_tcp_stub(conn_fn):
    """Run a raw TCP server on 127.0.0.1:0; `conn_fn(conn, stop_event)` handles each client socket."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    srv.settimeout(0.05)
    port = srv.getsockname()[1]
    stop = threading.Event()
    workers: list[threading.Thread] = []

    def accept_loop() -> None:
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            t = threading.Thread(target=_handle, args=(conn,), daemon=True)
            workers.append(t)
            t.start()

    def _handle(conn: socket.socket) -> None:
        try:
            conn_fn(conn, stop)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    thread = threading.Thread(target=accept_loop, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        stop.set()
        srv.close()
        thread.join(5.0)
        for w in workers:
            w.join(2.0)


# --- 1. URL validation & normalization (P0 / security: loopback perimeter) ---


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("http://127.0.0.1:8000/", "http://127.0.0.1:8000"),
        ("http://127.0.0.1:8000/v1", "http://127.0.0.1:8000"),
        ("http://127.0.0.1:8000/v1/", "http://127.0.0.1:8000"),
        ("HTTP://LOCALHOST:8000/v1", "http://localhost:8000"),
        ("http://[::1]:8000/v1/", "http://[::1]:8000"),
        ("http://[::1]", "http://[::1]"),
        ("http://127.0.0.1:80", "http://127.0.0.1"),
    ],
)
def test_security_loopback_perimeter_valid_urls_normalize(raw: str, expected: str) -> None:
    # P0 / security (loopback perimeter): valid loopback http:// URLs normalize cleanly.
    assert local_http_url_problem(raw) is None
    assert normalize_local_http_url(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [
        # non-http schemes and POSIX absolute paths
        "https://127.0.0.1:8000",
        "file:///etc/passwd",
        "/etc/passwd",
        # non-loopback hosts
        "http://0.0.0.0:8000",
        "http://127.0.0.2:8000",
        "http://192.168.1.10:8000",
        "http://localhost.evil.com:8000",
        # raw-string pre-urlsplit hazards: whitespace, control chars, \, ?, #, @, empty port
        "http://127.0.0.1:8000\r\nX-Injected: 1",
        " http://127.0.0.1:8000",
        "http://127.0.0.1:8000\\foo",
        "http://127.0.0.1:8000?a=1",
        "http://127.0.0.1:8000#frag",
        "http://user@127.0.0.1:8000",
        "http://127.0.0.1:",
        "http://[::1]:",
        # bad ports & disallowed paths
        "http://127.0.0.1:0",
        "http://127.0.0.1:65536",
        "http://127.0.0.1:8000/v2",
        "http://127.0.0.1:8000/v1/audio/speech",
    ],
)
def test_security_loopback_perimeter_rejects_invalid_urls(bad: str) -> None:
    # P0 / security (loopback perimeter): reject non-loopback, non-http, and malformed URLs.
    problem = local_http_url_problem(bad)
    assert problem is not None and "__stub_unimplemented__" not in problem
    assert normalize_local_http_url(bad) is None


# --- 2. IPv6 Host header bracketing (P0 / security: loopback perimeter) ---


def test_p0_ipv6_host_header_is_bracketed(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0: IPv6 [::1] uses bracketed Host header (never unbracketed ::1:port).
    seen_hosts: list[str] = []

    def handler(method, path, headers, body):
        seen_hosts.append(headers.get("Host", ""))
        return 200, {"Content-Type": "application/json"}, b'{"data": []}'

    with _http_stub(handler) as port:
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda host, p, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))],
        )
        assert probe_local_http(f"http://[::1]:{port}") is None
        assert seen_hosts == [f"[::1]:{port}"]


# --- 3. DNS-rebinding refusal + positive control (P0 / security: loopback perimeter) ---


def test_security_dns_rebinding_refused_before_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0 / security (loopback perimeter): if any resolved IP is non-loopback, refuse before connect.
    connect_calls: list[Any] = []
    real_connect = socket.socket.connect

    def spy_connect(self, address):
        connect_calls.append(address)
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", spy_connect)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, p, *a, **k: [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", p)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", p)),
        ],
    )
    res = synthesize_local_http("http://localhost:8000", "tts-1", "alloy", "Hello.")
    assert isinstance(res, LocalHttpError)
    assert res.kind == "other" and res.status is None
    assert "loopback" in res.message.lower()
    assert connect_calls == []


# --- 4. Connect-phase-only multi-address localhost failover (P0) ---


def test_p0_localhost_failover_retries_connect_error_only(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0: localhost with two verified loopback IPs fails over on connect-phase refusal and sends Host: localhost:<port>.
    seen_hosts: list[str] = []

    def handler(method, path, headers, body):
        seen_hosts.append(headers.get("Host", ""))
        return 200, {"Content-Type": "audio/wav"}, _pcm16_wav()

    # Reserve a closed port so first connect reliably raises ConnectionRefusedError
    closed = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    closed.bind(("127.0.0.1", 0))
    dead_port = closed.getsockname()[1]
    closed.close()

    with _http_stub(handler) as live_port:
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda host, p, *a, **k: [
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", dead_port)),
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", live_port)),
            ],
        )
        res = synthesize_local_http(f"http://localhost:{live_port}", "tts-1", "alloy", "Hello.")
        assert isinstance(res, bytes) and res.startswith(b"RIFF")
        assert seen_hosts == [f"localhost:{live_port}"]


def test_p0_localhost_failover_never_retries_after_connect_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0: once connect() succeeds, a mid-response disconnect does NOT retry a second IP.
    second_hit = False

    def drop_conn(conn: socket.socket, stop: threading.Event) -> None:
        conn.recv(4096)
        # Close immediately without writing a response (RemoteDisconnected)

    def second_handler(method, path, headers, body):
        nonlocal second_hit
        second_hit = True
        return 200, {"Content-Type": "audio/wav"}, _pcm16_wav()

    with _raw_tcp_stub(drop_conn) as drop_port, _http_stub(second_handler) as live_port:
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda host, p, *a, **k: [
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", drop_port)),
                (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", live_port)),
            ],
        )
        res = synthesize_local_http(f"http://localhost:{drop_port}", "tts-1", "alloy", "Hello.")
        assert isinstance(res, LocalHttpError)
        assert res.kind == "provider_down" and res.status is None
        assert second_hit is False


# --- 5. Proxy-env bypass (P0 / security: loopback perimeter) ---


def test_security_proxy_env_is_bypassed(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0 / security (loopback perimeter): HTTP_PROXY/ALL_PROXY never divert loopback traffic.
    def handler(method, path, headers, body):
        if path != "/v1/models":
            return 400, {}, b"proxy syntax leaked"
        return 200, {"Content-Type": "application/json"}, b'{"data": []}'

    with _http_stub(handler) as port:
        monkeypatch.setenv("HTTP_PROXY", "http://198.51.100.1:9999")
        monkeypatch.setenv("HTTPS_PROXY", "http://198.51.100.1:9999")
        monkeypatch.setenv("ALL_PROXY", "http://198.51.100.1:9999")
        assert probe_local_http(f"http://127.0.0.1:{port}") is None


# --- 6. Redirect refusal (P0 / security: loopback perimeter) ---


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        (302, {"Location": "http://example.com/evil"}),
        (302, {}),
        (304, {}),
    ],
)
def test_security_redirects_are_refused_preserving_status(status: int, headers: dict[str, str]) -> None:
    # P0 / security (loopback perimeter): 3xx redirects (with or without Location) are refused, preserving status.
    seen_paths: list[str] = []

    def handler(method, path, req_headers, body):
        seen_paths.append(path)
        if path == "/evil":
            return 200, {"Content-Type": "audio/wav"}, _pcm16_wav()
        return status, headers, b""

    with _http_stub(handler) as port:
        res = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(res, LocalHttpError)
        assert res.kind == "other" and res.status == status
        assert seen_paths == ["/v1/audio/speech"]


# --- 7. Non-200 2xx rejection & HTTPException mapping (P0) ---


@pytest.mark.parametrize("status", [201, 202, 204])
def test_p0_non_200_2xx_rejected_as_other(status: int) -> None:
    # P0: non-200 2xx responses are rejected as kind="other" with status preserved.
    def handler(method, path, headers, body):
        return status, {}, b""

    with _http_stub(handler) as port:
        res = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(res, LocalHttpError)
        assert res.kind == "other" and res.status == status


def test_p0_malformed_non_http_response_maps_to_provider_down() -> None:
    # P0: non-HTTP garbage from peer maps cleanly to provider_down without unhandled HTTPException.
    def garbage(conn: socket.socket, stop: threading.Event) -> None:
        conn.recv(4096)
        conn.sendall(b"NOT_HTTP_AT_ALL\r\n\r\n")

    with _raw_tcp_stub(garbage) as port:
        res = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(res, LocalHttpError)
        assert res.kind == "provider_down" and res.status is None


def test_p1_truncated_content_length_wav_returns_provider_down() -> None:
    # P1: a Content-Length WAV truncated mid-body must fail as provider_down, never return silently clipped audio.
    full_wav = _pcm16_wav(sample_rate=24000, frames=2000)
    truncated = full_wav[: len(full_wav) // 2]

    def send_truncated(conn: socket.socket, stop: threading.Event) -> None:
        conn.recv(4096)
        header = (
            f"HTTP/1.1 200 OK\r\n"
            f"Content-Type: audio/wav\r\n"
            f"Content-Length: {len(full_wav)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        conn.sendall(header + truncated)

    with _raw_tcp_stub(send_truncated) as port:
        res = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(res, LocalHttpError)
        assert res.kind == "provider_down" and res.status is None


# --- 8. find_local_http (P0: zero network I/O) ---


def test_p0_find_local_http_presence_and_default_model(no_sockets: None, tmp_path) -> None:
    # P0: find_local_http does zero network I/O, normalizes URL, and defaults model to "tts-1".
    base_env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    missing = find_local_http(base_env)
    assert isinstance(missing, str) and "SCENEVOICE_LOCAL_HTTP_URL" in missing

    found = find_local_http({**base_env, "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000/v1/"})
    assert found == LocalHttp(base_url="http://127.0.0.1:8000", model=LOCAL_HTTP_DEFAULT_MODEL)

    custom = find_local_http(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_MODEL": "kokoro-v1",
        }
    )
    assert custom == LocalHttp(base_url="http://127.0.0.1:8000", model="kokoro-v1", model_explicit=True)


# --- 9. probe_local_http (/v1/models + single /health fallback on 404/405) ---


@pytest.mark.parametrize("models_status", [404, 405])
def test_p1_probe_falls_back_to_health_on_404_or_405(models_status: int) -> None:
    # P1: probe tries GET /v1/models and falls back once to GET /health on 404 or 405; never calls /v1/audio/speech.
    seen: list[tuple[str, str]] = []

    def handler(method, path, headers, body):
        seen.append((method, path))
        if path == "/v1/models":
            return models_status, {}, b"not found"
        if path == "/health":
            return 200, {}, b"ok"
        return 500, {}, b"unexpected"

    with _http_stub(handler) as port:
        assert probe_local_http(f"http://127.0.0.1:{port}/v1") is None
        assert seen == [("GET", "/v1/models"), ("GET", "/health")]


def test_p1_probe_does_not_fallback_on_500() -> None:
    # P1: non-404/405 failure on /v1/models returns an error without calling /health.
    seen: list[str] = []

    def handler(method, path, headers, body):
        seen.append(path)
        return 500, {}, b"boom"

    with _http_stub(handler) as port:
        problem = probe_local_http(f"http://127.0.0.1:{port}")
        assert problem is not None and "500" in problem
        assert seen == ["/v1/models"]


# --- 10. synthesize_local_http payload, keyless boundary, normalization ---


def test_p0_synthesize_payload_keyless_and_wav_normalization(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0 / security (key leak): POST /v1/audio/speech sends JSON (instructions only when non-blank),
    # never sends Authorization, and normalizes IEEE float WAV to 24 kHz mono 16-bit PCM.
    seen: list[tuple[dict[str, str], dict[str, Any]]] = []

    def handler(method, path, headers, body):
        assert method == "POST" and path == "/v1/audio/speech"
        seen.append(({k.lower(): v for k, v in headers.items()}, json.loads(body.decode("utf-8"))))
        return 200, {"Content-Type": "audio/wav"}, _float32_wav(sample_rate=16000, frames=400)

    monkeypatch.setenv("ELEVENLABS_API_KEY", "secret-key")
    monkeypatch.setenv("VERTEX_AUTHORIZATION_KEY", "secret-vertex")
    with _http_stub(handler) as port:
        wav1 = synthesize_local_http(f"http://127.0.0.1:{port}/v1", "tts-1", "alloy", "Hello.", instruction="   ")
        wav2 = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.", instruction="warm tone")

    assert isinstance(wav1, bytes) and isinstance(wav2, bytes)
    assert "authorization" not in seen[0][0]
    assert seen[0][1] == {"model": "tts-1", "input": "Hello.", "voice": "alloy", "response_format": "wav"}
    assert seen[1][1]["instructions"] == "warm tone"

    with wave.open(io.BytesIO(wav1), "rb") as wf:
        assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (24000, 1, 2)


def test_p0_synthesize_blank_text_returns_invalid_input(no_sockets: None) -> None:
    # P0: blank text returns invalid_input without touching the network.
    res = synthesize_local_http("http://127.0.0.1:8000", "tts-1", "alloy", "   \n")
    assert isinstance(res, LocalHttpError)
    assert res.kind == "invalid_input" and res.status is None


def test_p0_synthesize_local_http_cloning_payload_omits_null_voice_and_reference_text() -> None:
    # P0: voice=None omits "voice", reference_text=None omits "reference_text", and non-None values serialize.
    seen: list[dict[str, Any]] = []

    def handler(method, path, headers, body):
        assert method == "POST" and path == "/v1/audio/speech"
        seen.append(json.loads(body.decode("utf-8")))
        return 200, {"Content-Type": "audio/wav"}, _float32_wav(sample_rate=24000, frames=400)

    with _http_stub(handler) as port:
        wav1 = synthesize_local_http(
            f"http://127.0.0.1:{port}",
            "tts-1",
            None,
            "Cloned line.",
            reference_audio="UklGRg==",
            reference_text=None,
        )
        wav2 = synthesize_local_http(
            f"http://127.0.0.1:{port}",
            "tts-1",
            None,
            "Cloned line.",
            reference_audio="UklGRg==",
            reference_text="Reference transcript.",
        )

    assert isinstance(wav1, bytes) and isinstance(wav2, bytes)
    assert seen[0] == {
        "model": "tts-1",
        "input": "Cloned line.",
        "response_format": "wav",
        "reference_audio": "UklGRg==",
    }
    assert "voice" not in seen[0] and "reference_text" not in seen[0]
    assert seen[1] == {
        "model": "tts-1",
        "input": "Cloned line.",
        "response_format": "wav",
        "reference_audio": "UklGRg==",
        "reference_text": "Reference transcript.",
    }


# --- 11. WAV bounds (WS63-02) & response byte cap ---


def test_p0_wav_bounds_reject_out_of_range_rate_and_oversized_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0: out-of-range sample rate (1 Hz) and projected frames exceeding LOCAL_HTTP_MAX_OUTPUT_FRAMES
    # are rejected as status=200, kind="other" before resampling.
    responses = iter(
        [
            _pcm16_wav(sample_rate=1, frames=10),
            _pcm16_wav(sample_rate=8000, frames=100),  # 100 * 24000/8000 = 300 projected frames
            b"not a wav file",
        ]
    )

    def handler(method, path, headers, body):
        return 200, {"Content-Type": "audio/wav"}, next(responses)

    with _http_stub(handler) as port:
        r_rate = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(r_rate, LocalHttpError) and r_rate.status == 200 and r_rate.kind == "other"

        monkeypatch.setattr(local_http_mod, "LOCAL_HTTP_MAX_OUTPUT_FRAMES", 50)
        r_frames = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(r_frames, LocalHttpError) and r_frames.status == 200 and r_frames.kind == "other"

        r_corrupt = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(r_corrupt, LocalHttpError) and r_corrupt.status == 200 and r_corrupt.kind == "other"


def test_security_response_size_cap_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0 / security: responses larger than LOCAL_HTTP_MAX_BYTES are rejected as status=200, kind="other".
    wav = _pcm16_wav(sample_rate=24000, frames=200)

    def handler(method, path, headers, body):
        return 200, {"Content-Type": "audio/wav"}, wav

    with _http_stub(handler) as port:
        monkeypatch.setattr(local_http_mod, "LOCAL_HTTP_MAX_BYTES", len(wav) - 1)
        res = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(res, LocalHttpError)
        assert res.status == 200 and res.kind == "other"
        assert "exceeded" in res.message.lower()


# --- 12. Monotonic deadline enforcement while peer is still sending (WS63-03) ---


@pytest.mark.parametrize("mode", ["headers", "body"])
def test_p0_monotonic_deadline_interrupts_slow_drip_peer(mode: str) -> None:
    # P0: total monotonic deadline interrupts both slow-dripped headers and slow-dripped body
    # while the peer is still actively sending, returning provider_down near the deadline.
    def slow_drip(conn: socket.socket, stop: threading.Event) -> None:
        conn.recv(4096)
        if mode == "headers":
            conn.sendall(b"HTTP/1.1 200 OK\r\n")
            for _ in range(100):
                if stop.is_set():
                    break
                conn.sendall(b"X-Drip: a\r\n")
                time.sleep(0.03)
        else:
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
            for _ in range(100):
                if stop.is_set():
                    break
                conn.sendall(b"a" * 16)
                time.sleep(0.03)

    with _raw_tcp_stub(slow_drip) as port:
        start = time.monotonic()
        res = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.", timeout=0.25)
        elapsed = time.monotonic() - start
        assert isinstance(res, LocalHttpError)
        assert res.kind == "provider_down" and res.status is None
        assert elapsed < 1.5


# --- 13. HTTP error classification & 300-char single-line excerpt truncation ---


@pytest.mark.parametrize(
    ("status", "expected_kind"),
    [
        (500, "provider_down"),
        (503, "provider_down"),
        (400, "invalid_input"),
        (422, "invalid_input"),
        (401, "other"),
        (429, "other"),
    ],
)
def test_p0_http_error_classification_and_excerpt_truncation(status: int, expected_kind: str) -> None:
    # P0: 5xx -> provider_down, 400/422 -> invalid_input, other 4xx -> other; error excerpt is a single printable line <= 300 chars.
    long_body = ("line one\r\nline two\t" + "x" * 500).encode("utf-8")

    def handler(method, path, headers, body):
        return status, {"Content-Type": "text/plain"}, long_body

    with _http_stub(handler) as port:
        res = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(res, LocalHttpError)
        assert res.status == status and res.kind == expected_kind
        assert "\n" not in res.message and "\r" not in res.message
        prefix = f"HTTP {status}: "
        assert res.message.startswith(prefix)
        assert len(res.message) - len(prefix) <= 300


@pytest.mark.parametrize(
    ("status", "body", "expected_excerpt"),
    [
        (
            400,
            b'{"detail":"Qwen3-TTS reference voice cloning does not support \'instruct\'."}',
            "Qwen3-TTS reference voice cloning does not support 'instruct'.",
        ),
        (
            422,
            b'{"detail":[{"loc":["body","input"],"msg":"Field required"},{"loc":["body","model"],"msg":"Invalid model"}]}',
            "Field required; Invalid model",
        ),
        (
            400,
            b'{"error":{"message":"Unsupported instruction"}}',
            "Unsupported instruction",
        ),
        (
            400,
            b"{not-json\nline2",
            "{not-json line2",
        ),
    ],
)
def test_p1_http_error_extracts_json_detail_and_error_message(
    status: int, body: bytes, expected_excerpt: str
) -> None:
    # P1 (issue #3): local-http 400/422 extracts FastAPI detail/list or OpenAI error.message cleanly as invalid_input.
    def handler(method, path, headers, req_body):
        return status, {"Content-Type": "application/json"}, body

    with _http_stub(handler) as port:
        res = synthesize_local_http(f"http://127.0.0.1:{port}", "tts-1", "alloy", "Hello.")
        assert isinstance(res, LocalHttpError)
        assert res.status == status and res.kind == "invalid_input"
        assert res.message == f"HTTP {status}: {expected_excerpt}"
        assert len(res.message) - len(f"HTTP {status}: ") <= 300


# --- 14. find_local_http_asr (P0: zero network I/O, precedence, defaults) ---


def test_p0_find_local_http_asr_explicit_url_overrides_shared_url(no_sockets: None, tmp_path) -> None:
    # P0: explicit SCENEVOICE_LOCAL_HTTP_ASR_URL wins over SCENEVOICE_LOCAL_HTTP_URL;
    # ASR model defaults to "whisper-1" independently of SCENEVOICE_LOCAL_HTTP_MODEL.
    base_env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    found = find_local_http_asr(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_MODEL": "kokoro",
            "SCENEVOICE_LOCAL_HTTP_ASR_URL": "http://127.0.0.1:8001/v1/",
        }
    )
    assert found == LocalHttpAsr(
        base_url="http://127.0.0.1:8001",
        model=LOCAL_HTTP_DEFAULT_ASR_MODEL,
        model_explicit=False,
    )

    explicit_model = find_local_http_asr(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_ASR_URL": "http://127.0.0.1:8001",
            "SCENEVOICE_LOCAL_HTTP_ASR_MODEL": "Systran/faster-whisper-small",
        }
    )
    assert explicit_model == LocalHttpAsr(
        base_url="http://127.0.0.1:8001",
        model="Systran/faster-whisper-small",
        model_explicit=True,
    )


def test_p0_find_local_http_asr_invalid_asr_url_never_falls_back(no_sockets: None, tmp_path) -> None:
    # P0 / security (loopback perimeter): invalid SCENEVOICE_LOCAL_HTTP_ASR_URL returns its problem
    # and NEVER silently falls back to a valid SCENEVOICE_LOCAL_HTTP_URL.
    base_env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    problem = find_local_http_asr(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_ASR_URL": "https://example.com",
        }
    )
    assert isinstance(problem, str)
    assert "SCENEVOICE_LOCAL_HTTP_ASR_URL" in problem
    assert "__stub_unimplemented__" not in problem


def test_p0_find_local_http_asr_fallback_and_unconfigured_hint(no_sockets: None, tmp_path) -> None:
    # P0: unset ASR URL falls back to SCENEVOICE_LOCAL_HTTP_URL; both unset gives actionable tools set hint.
    base_env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    fallback = find_local_http_asr({**base_env, "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000/v1"})
    assert fallback == LocalHttpAsr(
        base_url="http://127.0.0.1:8000",
        model=LOCAL_HTTP_DEFAULT_ASR_MODEL,
        model_explicit=False,
    )

    missing = find_local_http_asr(base_env)
    assert isinstance(missing, str)
    assert "scenevoice tools set" in missing


# --- 15. transcribe_local_http (P0 / security: multipart, keyless, bounds, deadline) ---


def _parse_multipart(content_type: str, body: bytes) -> dict[str, tuple[dict[str, str], bytes]]:
    raw = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii") + body
    msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(raw)
    assert msg.is_multipart()
    parts: dict[str, tuple[dict[str, str], bytes]] = {}
    for part in msg.iter_parts():
        disp = part.get_content_disposition()
        assert disp == "form-data"
        name = part.get_param("name", header="content-disposition")
        assert isinstance(name, str)
        meta = {
            "filename": str(part.get_filename() or ""),
            "content_type": part.get_content_type(),
        }
        payload = part.get_payload(decode=True)
        assert isinstance(payload, bytes)
        parts[name] = (meta, payload)
    return parts


def test_p0_transcribe_local_http_multipart_payload_keyless_and_raw_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0 / security (key leak): POST /v1/audio/transcriptions sends OpenAI-compatible multipart form,
    # omits language, never sends Authorization, and returns raw 200 bytes without parsing JSON.
    seen: list[tuple[str, str, dict[str, str], bytes]] = []
    wav = _pcm16_wav(sample_rate=16000, frames=160)
    raw_reply = b"not-json-raw-bytes-returned-verbatim"

    def handler(method, path, headers, body):
        seen.append((method, path, {k.lower(): v for k, v in headers.items()}, body))
        return 200, {"Content-Type": "application/json"}, raw_reply

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-secret-never-send")
    with _http_stub(handler) as port:
        res = transcribe_local_http(f"http://127.0.0.1:{port}/v1", "whisper-1", wav)

    assert res == raw_reply
    assert len(seen) == 1
    method, path, headers, body = seen[0]
    assert (method, path) == ("POST", "/v1/audio/transcriptions")
    assert "authorization" not in headers
    parts = _parse_multipart(headers["content-type"], body)
    assert set(parts) == {"file", "model", "response_format", "timestamp_granularities[]"}
    assert "language" not in parts
    assert parts["file"] == ({"filename": "scene.wav", "content_type": "audio/wav"}, wav)
    assert parts["model"][1] == b"whisper-1"
    assert parts["response_format"][1] == b"verbose_json"
    assert parts["timestamp_granularities[]"][1] == b"word"


def test_p0_transcribe_local_http_boundary_avoids_payload_collision() -> None:
    # P0: multipart boundary is chosen so arbitrary binary WAV bytes never collide with the delimiter.
    seen: list[tuple[str, bytes]] = []
    wav = b"RIFF" + b"\r\n--scenevoice-boundary--\r\n" * 4 + bytes(range(256))

    def handler(method, path, headers, body):
        ct = {k.lower(): v for k, v in headers.items()}["content-type"]
        seen.append((ct, body))
        return 200, {"Content-Type": "application/json"}, b'{"words": []}'

    with _http_stub(handler) as port:
        res = transcribe_local_http(f"http://127.0.0.1:{port}", "whisper-1", wav)

    assert res == b'{"words": []}'
    parts = _parse_multipart(seen[0][0], seen[0][1])
    assert parts["file"][1] == wav


def test_p0_transcribe_local_http_rejects_empty_wav_without_socket(no_sockets: None) -> None:
    # P0: empty WAV fails with invalid_input before opening any socket.
    res = transcribe_local_http("http://127.0.0.1:8000", "whisper-1", b"")
    assert isinstance(res, LocalHttpError)
    assert res.kind == "invalid_input" and res.status is None


def test_security_transcribe_local_http_upload_cap_rejects_oversized_wav_before_socket(
    no_sockets: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P0 / security (bounded memory): WAV larger than LOCAL_HTTP_ASR_MAX_UPLOAD_BYTES fails before multipart/socket.
    monkeypatch.setattr(local_http_mod, "LOCAL_HTTP_ASR_MAX_UPLOAD_BYTES", 64)
    res = transcribe_local_http("http://127.0.0.1:8000", "whisper-1", b"x" * 65)
    assert isinstance(res, LocalHttpError)
    assert res.kind == "other" and res.status is None
    assert "exceeded" in res.message.lower()


def test_security_transcribe_local_http_response_cap_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0 / security (bounded memory): ASR responses larger than LOCAL_HTTP_ASR_MAX_RESPONSE_BYTES are rejected.
    payload = b'{"words": [{"word": "hello", "start": 0.0}]}'

    def handler(method, path, headers, body):
        return 200, {"Content-Type": "application/json"}, payload

    with _http_stub(handler) as port:
        monkeypatch.setattr(local_http_mod, "LOCAL_HTTP_ASR_MAX_RESPONSE_BYTES", len(payload) - 1)
        res = transcribe_local_http(f"http://127.0.0.1:{port}", "whisper-1", _pcm16_wav(frames=80))
        assert isinstance(res, LocalHttpError)
        assert res.status == 200 and res.kind == "other"
        assert "exceeded" in res.message.lower()


@pytest.mark.parametrize(
    ("status", "headers", "expected_kind"),
    [
        (503, {}, "provider_down"),
        (400, {}, "invalid_input"),
        (401, {}, "other"),
        (302, {"Location": "http://example.com/evil"}, "other"),
    ],
)
def test_p0_transcribe_local_http_error_classification(
    status: int, headers: dict[str, str], expected_kind: str
) -> None:
    # P0 / security (loopback perimeter): 5xx -> provider_down, 400 -> invalid_input, other 4xx and 3xx redirect -> other.
    def handler(method, path, req_headers, body):
        return status, headers, b"err"

    with _http_stub(handler) as port:
        res = transcribe_local_http(f"http://127.0.0.1:{port}", "whisper-1", _pcm16_wav(frames=80))
        assert isinstance(res, LocalHttpError)
        assert res.status == status and res.kind == expected_kind


def test_p0_stalled_getaddrinfo_honors_total_timeout_without_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0: a stalled socket.getaddrinfo for localhost times out within the caller's deadline without opening a socket.
    release = threading.Event()
    connect_calls: list[Any] = []
    real_connect = socket.socket.connect

    def spy_connect(self, address):
        connect_calls.append(address)
        return real_connect(self, address)

    def stalled_getaddrinfo(host, port, *args, **kwargs):
        release.wait(5.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))]

    monkeypatch.setattr(socket.socket, "connect", spy_connect)
    monkeypatch.setattr(socket, "getaddrinfo", stalled_getaddrinfo)
    try:
        start = time.monotonic()
        res = transcribe_local_http("http://localhost:8000", "whisper-1", _pcm16_wav(frames=80), timeout=0.2)
        elapsed = time.monotonic() - start
    finally:
        release.set()

    assert isinstance(res, LocalHttpError)
    assert res.kind == "provider_down" and res.status is None
    assert "timed out" in res.message.lower()
    assert elapsed < 1.5
    assert connect_calls == []


def test_p0_getaddrinfo_latency_counts_against_remaining_socket_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0: resolver delay consumes from the same total monotonic deadline as subsequent socket I/O.
    def slow_drip(conn: socket.socket, stop: threading.Event) -> None:
        conn.recv(4096)
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
        for _ in range(100):
            if stop.is_set():
                break
            conn.sendall(b"a" * 16)
            time.sleep(0.03)

    with _raw_tcp_stub(slow_drip) as port:
        def slow_resolve(host, p, *args, **kwargs):
            time.sleep(0.15)
            return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))]

        monkeypatch.setattr(socket, "getaddrinfo", slow_resolve)
        start = time.monotonic()
        res = transcribe_local_http(f"http://localhost:{port}", "whisper-1", _pcm16_wav(frames=80), timeout=0.30)
        elapsed = time.monotonic() - start

    assert isinstance(res, LocalHttpError)
    assert res.kind == "provider_down" and res.status is None
    assert elapsed < 1.5


# --- 16. clone_local_http (P0 / security: inline data URI, x_vector_only_mode, dual instruction, perimeter) ---


def test_p0_clone_local_http_payload_ref_text_instruction_keyless_and_wav_normalization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # P0 / security (key leak): POST /v1/audio/speech sends inline data:audio/wav;base64 ref_audio, task_type="Base",
    # omits "voice", strips ref_text (or sets x_vector_only_mode: True when absent/blank), sends both
    # "instructions" and "instruct" when instruction is non-blank, never sends Authorization, and normalizes WAV.
    import base64

    seen: list[tuple[dict[str, str], dict[str, Any]]] = []
    ref_wav = _pcm16_wav(sample_rate=24000, frames=160)
    expected_ref_uri = "data:audio/wav;base64," + base64.b64encode(ref_wav).decode("ascii")

    def handler(method, path, headers, body):
        assert method == "POST" and path == "/v1/audio/speech"
        seen.append(({k.lower(): v for k, v in headers.items()}, json.loads(body.decode("utf-8"))))
        return 200, {"Content-Type": "audio/wav"}, _float32_wav(sample_rate=16000, frames=400)

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-secret-never-send")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "secret-key")
    with _http_stub(handler) as port:
        wav_with_ref = clone_local_http(
            f"http://127.0.0.1:{port}/v1",
            "mlx-community/Qwen3-TTS-12Hz-0.6B-Base",
            "Hello cloned world.",
            ref_wav,
            ref_text="  Reference transcript.  ",
            instruction="   ",
        )
        wav_no_ref = clone_local_http(
            f"http://127.0.0.1:{port}",
            "tts-1",
            "No transcript.",
            ref_wav,
            ref_text=None,
        )
        wav_blank_ref_with_inst = clone_local_http(
            f"http://127.0.0.1:{port}",
            "tts-1",
            "Blank transcript.",
            ref_wav,
            ref_text="  \t\n ",
            instruction="Warm narrator.",
        )

    assert isinstance(wav_with_ref, bytes)
    assert isinstance(wav_no_ref, bytes)
    assert isinstance(wav_blank_ref_with_inst, bytes)
    assert len(seen) == 3

    for headers, payload in seen:
        assert "authorization" not in headers
        assert "voice" not in payload
        assert payload["ref_audio"] == expected_ref_uri
        assert payload["task_type"] == "Base"
        assert payload["response_format"] == "wav"

    # Non-blank ref_text: stripped, x_vector_only_mode omitted; blank instruction omitted.
    assert seen[0][1] == {
        "model": "mlx-community/Qwen3-TTS-12Hz-0.6B-Base",
        "input": "Hello cloned world.",
        "response_format": "wav",
        "ref_audio": expected_ref_uri,
        "task_type": "Base",
        "ref_text": "Reference transcript.",
    }
    assert "x_vector_only_mode" not in seen[0][1]
    assert "instructions" not in seen[0][1] and "instruct" not in seen[0][1]

    # Absent ref_text: ref_text omitted, x_vector_only_mode is JSON boolean True.
    assert seen[1][1] == {
        "model": "tts-1",
        "input": "No transcript.",
        "response_format": "wav",
        "ref_audio": expected_ref_uri,
        "task_type": "Base",
        "x_vector_only_mode": True,
    }
    assert seen[1][1]["x_vector_only_mode"] is True
    assert "ref_text" not in seen[1][1]

    # Blank ref_text + non-blank instruction: x_vector_only_mode True + both instructions and instruct.
    assert seen[2][1] == {
        "model": "tts-1",
        "input": "Blank transcript.",
        "response_format": "wav",
        "ref_audio": expected_ref_uri,
        "task_type": "Base",
        "x_vector_only_mode": True,
        "instructions": "Warm narrator.",
        "instruct": "Warm narrator.",
    }
    assert seen[2][1]["x_vector_only_mode"] is True

    with wave.open(io.BytesIO(wav_with_ref), "rb") as wf:
        assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (24000, 1, 2)


def test_p0_clone_local_http_rejects_blank_text_and_empty_ref_audio_without_socket(no_sockets: None) -> None:
    # P0: blank text or empty ref_audio_wav returns invalid_input before touching the network.
    ref_wav = _pcm16_wav(sample_rate=24000, frames=80)
    blank = clone_local_http("http://127.0.0.1:8000", "tts-1", "   \n", ref_wav)
    assert isinstance(blank, LocalHttpError)
    assert blank.kind == "invalid_input" and blank.status is None

    empty_ref = clone_local_http("http://127.0.0.1:8000", "tts-1", "Hello.", b"")
    assert isinstance(empty_ref, LocalHttpError)
    assert empty_ref.kind == "invalid_input" and empty_ref.status is None


def test_security_clone_local_http_enforces_loopback_redirect_cap_wav_bounds_and_error_kinds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # P0 / security (loopback perimeter, bounded memory, error-kind isolation):
    # clone_local_http rejects non-loopback URLs, refuses redirects, enforces response byte cap and WAV bounds,
    # and preserves LocalHttpError kinds (5xx -> provider_down, 401/429 -> other).
    ref_wav = _pcm16_wav(sample_rate=24000, frames=80)
    bad_url = clone_local_http("https://example.com", "tts-1", "Hello.", ref_wav)
    assert isinstance(bad_url, LocalHttpError)
    assert bad_url.kind == "other" and bad_url.status is None
    assert "http://" in bad_url.message and "__stub_unimplemented__" not in bad_url.message

    responses = iter(
        [
            (302, {"Location": "http://example.com/evil"}, b""),
            (503, {}, b"unavailable"),
            (401, {}, b"unauthorized"),
            (429, {}, b"rate limited"),
            (200, {"Content-Type": "audio/wav"}, _pcm16_wav(sample_rate=24000, frames=200)),
            (200, {"Content-Type": "audio/wav"}, _pcm16_wav(sample_rate=1, frames=10)),
        ]
    )

    def handler(method, path, headers, body):
        return next(responses)

    with _http_stub(handler) as port:
        url = f"http://127.0.0.1:{port}"
        r_redir = clone_local_http(url, "tts-1", "Hello.", ref_wav)
        assert isinstance(r_redir, LocalHttpError) and r_redir.status == 302 and r_redir.kind == "other"

        r_503 = clone_local_http(url, "tts-1", "Hello.", ref_wav)
        assert isinstance(r_503, LocalHttpError) and r_503.status == 503 and r_503.kind == "provider_down"

        r_401 = clone_local_http(url, "tts-1", "Hello.", ref_wav)
        assert isinstance(r_401, LocalHttpError) and r_401.status == 401 and r_401.kind == "other"

        r_429 = clone_local_http(url, "tts-1", "Hello.", ref_wav)
        assert isinstance(r_429, LocalHttpError) and r_429.status == 429 and r_429.kind == "other"

        monkeypatch.setattr(local_http_mod, "LOCAL_HTTP_MAX_BYTES", 64)
        r_cap = clone_local_http(url, "tts-1", "Hello.", ref_wav)
        assert isinstance(r_cap, LocalHttpError) and r_cap.status == 200 and r_cap.kind == "other"
        assert "exceeded" in r_cap.message.lower()

        monkeypatch.undo()
        r_rate = clone_local_http(url, "tts-1", "Hello.", ref_wav)
        assert isinstance(r_rate, LocalHttpError) and r_rate.status == 200 and r_rate.kind == "other"


def test_p0_security_clone_local_http_temp_path_fallback_permissions_and_cleanup() -> None:
    # P0 + security (temp-file cleanup & permissions / no library path disclosure):
    # HTTP 400 "Reference audio file not found: data:audio/wav;base64,..." triggers a single retry with a
    # private (0600 on POSIX) temp .wav containing exact ref_audio_wav bytes, fires on_temp_path_fallback,
    # returns normalized 24 kHz WAV, and unlinks the temp file on both success and retry HTTP 500.
    ref_wav = _pcm16_wav(sample_rate=24000, frames=160)
    seen_refs: list[str] = []
    observed_files: list[tuple[str, bytes, int]] = []
    retry_status = 200

    def handler(method, path, headers, body):
        payload = json.loads(body.decode("utf-8"))
        ref = payload["ref_audio"]
        seen_refs.append(ref)
        if ref.startswith("data:audio/wav;base64,"):
            detail = f"Reference audio file not found: {ref[:48]}..."
            return 400, {"Content-Type": "application/json"}, json.dumps({"detail": detail}).encode("utf-8")
        p = Path(ref)
        assert p.is_file() and p.suffix == ".wav"
        mode = stat.S_IMODE(os.stat(p).st_mode)
        observed_files.append((ref, p.read_bytes(), mode))
        if retry_status != 200:
            return retry_status, {"Content-Type": "text/plain"}, b"server boom"
        return 200, {"Content-Type": "audio/wav"}, _float32_wav(sample_rate=16000, frames=400)

    with _http_stub(handler) as port:
        url = f"http://127.0.0.1:{port}"
        # 1. Default call without callback: retries once via temp file, normalizes WAV, cleans up temp file.
        res_default = clone_local_http(url, "tts-1", "Hello.", ref_wav, ref_text="Ref line.")
        assert isinstance(res_default, bytes)
        with wave.open(io.BytesIO(res_default), "rb") as wf:
            assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (24000, 1, 2)
        assert len(seen_refs) == 2
        assert seen_refs[0].startswith("data:audio/wav;base64,")
        assert len(observed_files) == 1
        temp_path_1, temp_bytes_1, temp_mode_1 = observed_files[0]
        assert temp_bytes_1 == ref_wav
        if os.name != "nt":
            assert temp_mode_1 == 0o600
        assert not Path(temp_path_1).exists()

        # 2. With on_temp_path_fallback: callback fires on fallback success.
        latched: list[bool] = []
        res_cb = clone_local_http(
            url,
            "tts-1",
            "Hello again.",
            ref_wav,
            on_temp_path_fallback=lambda: latched.append(True),
        )
        assert isinstance(res_cb, bytes)
        assert latched == [True]
        assert not Path(observed_files[1][0]).exists()

        # 3. Retry returns HTTP 500: temp file is still unlinked and callback does not fire.
        retry_status = 500
        latched_fail: list[bool] = []
        res_fail = clone_local_http(
            url,
            "tts-1",
            "Fail retry.",
            ref_wav,
            on_temp_path_fallback=lambda: latched_fail.append(True),
        )
        assert isinstance(res_fail, LocalHttpError)
        assert res_fail.status == 500 and res_fail.kind == "provider_down"
        assert latched_fail == []
        assert len(observed_files) == 3
        assert not Path(observed_files[2][0]).exists()


def test_p0_clone_local_http_prefer_temp_path_and_no_temp_file_on_validation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # P0: prefer_temp_path=True skips data-URI probe and sends a single temp-path request, cleaning up afterward;
    # invalid/non-loopback URL or blank text never creates a temp file.
    ref_wav = _pcm16_wav(sample_rate=24000, frames=160)
    seen_refs: list[str] = []
    latched: list[bool] = []

    def handler(method, path, headers, body):
        payload = json.loads(body.decode("utf-8"))
        ref = payload["ref_audio"]
        seen_refs.append(ref)
        assert not ref.startswith("data:")
        assert Path(ref).read_bytes() == ref_wav
        return 200, {"Content-Type": "audio/wav"}, _pcm16_wav(sample_rate=24000, frames=200)

    with _http_stub(handler) as port:
        res = clone_local_http(
            f"http://127.0.0.1:{port}",
            "tts-1",
            "Direct temp path.",
            ref_wav,
            prefer_temp_path=True,
            on_temp_path_fallback=lambda: latched.append(True),
        )
        assert isinstance(res, bytes)
        assert len(seen_refs) == 1
        assert not Path(seen_refs[0]).exists()
        assert latched == []

    # Validation failures (non-loopback URL, blank text, empty ref) must never touch tempfile.mkstemp.
    def forbid_mkstemp(*args: Any, **kwargs: Any):
        raise AssertionError("tempfile.mkstemp must not be called on validation error")

    monkeypatch.setattr(tempfile, "mkstemp", forbid_mkstemp)
    bad_url = clone_local_http("https://example.com", "tts-1", "Hello.", ref_wav, prefer_temp_path=True)
    assert isinstance(bad_url, LocalHttpError) and bad_url.kind == "other"
    blank_text = clone_local_http("http://127.0.0.1:8000", "tts-1", "   ", ref_wav, prefer_temp_path=True)
    assert isinstance(blank_text, LocalHttpError) and blank_text.kind == "invalid_input"


@pytest.mark.parametrize(
    ("status", "body", "expected_kind"),
    [
        (400, b'{"detail":"Model not found"}', "invalid_input"),
        (401, b'{"detail":"Unauthorized"}', "other"),
        (429, b'{"detail":"Rate limited"}', "other"),
        (500, b'{"detail":"Reference audio file not found: data:audio/wav;base64,abc"}', "provider_down"),
    ],
)
def test_p0_clone_local_http_no_fallback_on_unrelated_errors(
    monkeypatch: pytest.MonkeyPatch, status: int, body: bytes, expected_kind: str
) -> None:
    # P0: unrelated HTTP 400, 401, 429, or 500 never triggers temp-file fallback or a second request.
    calls: list[dict[str, Any]] = []

    def handler(method, path, headers, req_body):
        calls.append(json.loads(req_body.decode("utf-8")))
        return status, {"Content-Type": "application/json"}, body

    def forbid_mkstemp(*args: Any, **kwargs: Any):
        raise AssertionError("tempfile.mkstemp must not be called for non-matching errors")

    monkeypatch.setattr(tempfile, "mkstemp", forbid_mkstemp)
    with _http_stub(handler) as port:
        res = clone_local_http(f"http://127.0.0.1:{port}", "tts-1", "Hello.", _pcm16_wav(frames=80))
        assert isinstance(res, LocalHttpError)
        assert res.status == status and res.kind == expected_kind
        assert len(calls) == 1


# --- 17. find_local_http_design & design_local_http (P0 / security: precedence, fail-closed, raw WAV) ---


def test_p0_find_local_http_design_url_and_model_precedence_and_fail_closed(
    no_sockets: None, tmp_path
) -> None:
    # P0 / security (loopback perimeter): find_local_http_design enforces URL precedence
    # (DESIGN_URL -> URL, fail-closed on invalid DESIGN_URL), model precedence
    # (model_override -> DESIGN_MODEL -> MODEL -> "tts-1"), model_explicit tracking,
    # short-circuit on valid model_override, and fail-closed validation on invalid model settings.
    base_env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}

    # Both URLs unset -> actionable hint.
    missing = find_local_http_design(base_env)
    assert isinstance(missing, str) and "__stub_unimplemented__" not in missing
    assert "scenevoice tools set" in missing

    # Fallback URL + default model -> model_explicit=False.
    fallback = find_local_http_design({**base_env, "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000/v1"})
    assert fallback == LocalHttpDesign(
        base_url="http://127.0.0.1:8000",
        model=LOCAL_HTTP_DEFAULT_MODEL,
        model_explicit=False,
    )

    # DESIGN_URL overrides URL; MODEL fallback sets model_explicit=True.
    from_shared_model = find_local_http_design(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_DESIGN_URL": "http://127.0.0.1:8002/v1/",
            "SCENEVOICE_LOCAL_HTTP_MODEL": "shared-model",
        }
    )
    assert from_shared_model == LocalHttpDesign(
        base_url="http://127.0.0.1:8002",
        model="shared-model",
        model_explicit=True,
    )

    # DESIGN_MODEL overrides MODEL.
    from_design_model = find_local_http_design(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_MODEL": "shared-model",
            "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL": "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        }
    )
    assert from_design_model == LocalHttpDesign(
        base_url="http://127.0.0.1:8000",
        model="mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        model_explicit=True,
    )

    # Valid model_override overrides and short-circuits past an invalid DESIGN_MODEL.
    overridden = find_local_http_design(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL": "bad\nmodel",
        },
        model_override="  override-model  ",
    )
    assert overridden == LocalHttpDesign(
        base_url="http://127.0.0.1:8000",
        model="override-model",
        model_explicit=True,
    )

    # Invalid DESIGN_URL fails closed and NEVER falls back to valid URL.
    bad_design_url = find_local_http_design(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_DESIGN_URL": "https://example.com",
        }
    )
    assert isinstance(bad_design_url, str) and "__stub_unimplemented__" not in bad_design_url
    assert "SCENEVOICE_LOCAL_HTTP_DESIGN_URL" in bad_design_url

    # Invalid model_override (blank or non-printable) fails closed without falling back.
    for bad_override in ("", "   ", "bad\nmodel"):
        err = find_local_http_design(
            {
                **base_env,
                "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
                "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL": "good-design-model",
            },
            model_override=bad_override,
        )
        assert isinstance(err, str) and "__stub_unimplemented__" not in err

    # Invalid DESIGN_MODEL fails closed without falling back to valid MODEL.
    bad_design_model = find_local_http_design(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_MODEL": "good-shared-model",
            "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL": "bad\nmodel",
        }
    )
    assert isinstance(bad_design_model, str) and "__stub_unimplemented__" not in bad_design_model
    assert "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL" in bad_design_model

    # Unset DESIGN_MODEL + invalid MODEL fails closed without falling back to "tts-1".
    bad_shared_model = find_local_http_design(
        {
            **base_env,
            "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_MODEL": "bad\nmodel",
        }
    )
    assert isinstance(bad_shared_model, str) and "__stub_unimplemented__" not in bad_shared_model
    assert "SCENEVOICE_LOCAL_HTTP_MODEL" in bad_shared_model


def test_p0_design_local_http_payload_keyless_and_raw_validated_wav(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # P0 / security (key leak): POST /v1/audio/speech sends VoiceDesign JSON omitting voice/ref_audio/ref_text,
    # never sends Authorization, enforces 25 MiB cap constant, and returns raw validated WAV without resampling.
    assert LOCAL_HTTP_DESIGN_MAX_BYTES == 25 * 1024 * 1024

    seen: list[tuple[dict[str, str], dict[str, Any]]] = []
    raw_reply = _float32_wav(sample_rate=16000, frames=400)

    def handler(method, path, headers, body):
        assert method == "POST" and path == "/v1/audio/speech"
        seen.append(({k.lower(): v for k, v in headers.items()}, json.loads(body.decode("utf-8"))))
        return 200, {"Content-Type": "audio/wav"}, raw_reply

    def forbid_normalize(*args: Any, **kwargs: Any) -> bytes:
        raise AssertionError("design_local_http must not call wav_to_24k_mono_ceiling")

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-secret-never-send")
    monkeypatch.setattr(local_http_mod, "wav_to_24k_mono_ceiling", forbid_normalize)

    with _http_stub(handler) as port:
        res = design_local_http(
            f"http://127.0.0.1:{port}/v1",
            "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
            "The morning sun rose quietly.",
            "Warm baritone narrator with gentle cadence",
        )

    assert res == raw_reply
    assert len(seen) == 1
    headers, payload = seen[0]
    assert "authorization" not in headers
    assert payload == {
        "model": "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        "input": "The morning sun rose quietly.",
        "response_format": "wav",
        "instructions": "Warm baritone narrator with gentle cadence",
        "instruct": "Warm baritone narrator with gentle cadence",
        "task_type": "VoiceDesign",
    }
    for omitted in ("voice", "ref_audio", "ref_text"):
        assert omitted not in payload


def test_p0_design_local_http_rejects_blank_prompt_and_text_without_socket(no_sockets: None) -> None:
    # P0: blank prompt or blank text returns invalid_input before opening any socket.
    blank_prompt = design_local_http("http://127.0.0.1:8000", "tts-1", "Hello world.", "   \t ")
    assert isinstance(blank_prompt, LocalHttpError)
    assert blank_prompt.kind == "invalid_input" and blank_prompt.status is None

    blank_text = design_local_http("http://127.0.0.1:8000", "tts-1", "  \n ", "Warm narrator")
    assert isinstance(blank_text, LocalHttpError)
    assert blank_text.kind == "invalid_input" and blank_text.status is None


def test_security_design_local_http_enforces_loopback_redirect_cap_wav_bounds_and_error_kinds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # P0 / security (loopback perimeter, bounded memory): design_local_http rejects non-loopback URLs,
    # refuses redirects, enforces LOCAL_HTTP_DESIGN_MAX_BYTES and _check_wav_bounds, and maps 5xx/4xx kinds.
    bad_url = design_local_http("https://example.com", "tts-1", "Hello.", "Warm narrator")
    assert isinstance(bad_url, LocalHttpError)
    assert bad_url.kind == "other" and bad_url.status is None
    assert "http://" in bad_url.message and "__stub_unimplemented__" not in bad_url.message

    responses = iter(
        [
            (302, {"Location": "http://example.com/evil"}, b""),
            (503, {}, b"unavailable"),
            (404, {}, b"model not found"),
            (200, {"Content-Type": "audio/wav"}, _pcm16_wav(sample_rate=24000, frames=200)),
            (200, {"Content-Type": "audio/wav"}, b""),
            (200, {"Content-Type": "audio/wav"}, b"not-a-wav"),
            (200, {"Content-Type": "audio/wav"}, _pcm16_wav(sample_rate=1, frames=10)),
        ]
    )

    def handler(method, path, headers, body):
        return next(responses)

    with _http_stub(handler) as port:
        url = f"http://127.0.0.1:{port}"
        r_redir = design_local_http(url, "tts-1", "Hello.", "Warm narrator")
        assert isinstance(r_redir, LocalHttpError) and r_redir.status == 302 and r_redir.kind == "other"

        r_503 = design_local_http(url, "tts-1", "Hello.", "Warm narrator")
        assert isinstance(r_503, LocalHttpError) and r_503.status == 503 and r_503.kind == "provider_down"

        r_404 = design_local_http(url, "tts-1", "Hello.", "Warm narrator")
        assert isinstance(r_404, LocalHttpError) and r_404.status == 404 and r_404.kind == "other"

        monkeypatch.setattr(local_http_mod, "LOCAL_HTTP_DESIGN_MAX_BYTES", 64)
        r_cap = design_local_http(url, "tts-1", "Hello.", "Warm narrator")
        assert isinstance(r_cap, LocalHttpError) and r_cap.status == 200 and r_cap.kind == "other"
        assert "exceeded" in r_cap.message.lower()

        monkeypatch.undo()
        for _ in range(3):
            r_bad_wav = design_local_http(url, "tts-1", "Hello.", "Warm narrator")
            assert isinstance(r_bad_wav, LocalHttpError) and r_bad_wav.status == 200 and r_bad_wav.kind == "other"
