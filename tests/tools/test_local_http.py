"""Loopback-only local HTTP TTS client: perimeter security, probing, synthesis, bounds, and deadlines."""

from __future__ import annotations

import email.parser
import email.policy
import http.server
import io
import json
import socket
import struct
import threading
import time
import wave
from contextlib import contextmanager
from typing import Any

import numpy as np
import pytest
from scipy.io import wavfile

import scenevoice.tools.local_http as local_http_mod
from scenevoice.tools.local_http import (
    LOCAL_HTTP_DEFAULT_ASR_MODEL,
    LOCAL_HTTP_DEFAULT_MODEL,
    LocalHttp,
    LocalHttpAsr,
    LocalHttpError,
    find_local_http,
    find_local_http_asr,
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
        (400, "other"),
        (401, "other"),
        (429, "other"),
    ],
)
def test_p0_http_error_classification_and_excerpt_truncation(status: int, expected_kind: str) -> None:
    # P0: 5xx -> provider_down, 4xx -> other; error excerpt is a single printable line <= 300 chars.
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
        (400, {}, "other"),
        (302, {"Location": "http://example.com/evil"}, "other"),
    ],
)
def test_p0_transcribe_local_http_error_classification(
    status: int, headers: dict[str, str], expected_kind: str
) -> None:
    # P0 / security (loopback perimeter): 5xx -> provider_down, 4xx and 3xx redirect -> other.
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
