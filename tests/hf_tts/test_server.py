"""Tests for scenevoice_hf_tts.server and WS63 local_http integration (P0/P1 & named security)."""

from __future__ import annotations

import http.client
import importlib
import io
import json
import math
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from scenevoice_hf_tts import cli, server
from scenevoice_hf_tts.backends import BackendError, BadRequestError, KokoroBackend
from scenevoice_hf_tts.resolve import ModelSpec
from scenevoice_hf_tts.server import (
    MAX_REQUEST_BODY_BYTES,
    HfTtsHttpServer,
    create_server,
)

from scenevoice.tools.local_http import probe_local_http, synthesize_local_http


def _sample_spec(tmp_path: Path) -> ModelSpec:
    snap = tmp_path / "model-snap"
    snap.mkdir(parents=True, exist_ok=True)
    (snap / "config.json").write_text(
        json.dumps(
            {
                "model_type": "qwen3_tts",
                "tts_model_type": "custom_voice",
                "talker_config": {"spk_id": {"Ryan": 0, "Aiden": 1}},
            }
        ),
        encoding="utf-8",
    )
    (snap / "model.safetensors").write_bytes(b"stub")
    return ModelSpec(
        model_id="org/qwen3-custom",
        snapshot_dir=snap,
        backend="mlx-audio",
        model_type="qwen3_tts",
        speakers=("aiden", "ryan"),
        speaker_map=None,
        supports_instructions=True,
    )


class _FakeBackend:
    def __init__(self, handler: Any | None = None) -> None:
        self.calls: list[tuple[str, str, str | None]] = []
        self._handler = handler

    def synthesize(self, text: str, voice: str, *, instructions: str | None = None) -> tuple[Any, int]:
        self.calls.append((text, voice, instructions))
        if self._handler is not None:
            return self._handler(text, voice, instructions)
        # 0.05s sine wave at 24 kHz
        samples = [0.25 * math.sin(2.0 * math.pi * 440.0 * i / 24000.0) for i in range(1200)]
        return samples, 24000


@contextmanager
def _running_server(spec: ModelSpec, backend: Any) -> Iterator[HfTtsHttpServer]:
    srv = create_server(spec, backend, port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        thread.join(timeout=5.0)
        srv.server_close()


def _raw_http(port: int, payload: bytes, *, timeout: float = 5.0) -> tuple[int, dict[str, list[str]], bytes]:
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(payload)
        chunks: list[bytes] = []
        while True:
            try:
                data = sock.recv(65536)
            except ConnectionResetError:
                break
            if not data:
                break
            chunks.append(data)
    raw = b"".join(chunks)
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("iso-8859-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    headers: dict[str, list[str]] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers.setdefault(k.strip().lower(), []).append(v.strip())
    return status, headers, body


def test_server_binds_loopback_and_windows_exclusive_addr_use(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """P2 (security: loopback-only bind and Windows SO_EXCLUSIVEADDRUSE port-hijack prevention)."""
    spec = _sample_spec(tmp_path)
    backend = _FakeBackend()

    srv = create_server(spec, backend, port=0)
    try:
        assert srv.server_address[0] == "127.0.0.1"
        assert srv.server_port > 0
    finally:
        srv.server_close()

    # Verify Windows socket hardening via monkeypatched os.name == "nt" and SO_EXCLUSIVEADDRUSE
    events: list[tuple[str, Any]] = []
    fake_exclusive = 0x5EED

    class _RecordingSocket:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._bound: tuple[str, int] = ("127.0.0.1", 54321)

        def setsockopt(self, level: int, optname: int, value: int) -> None:
            events.append(("setsockopt", (level, optname, value)))

        def bind(self, addr: tuple[str, int]) -> None:
            events.append(("bind", addr))
            self._bound = (addr[0], 54321 if addr[1] == 0 else addr[1])

        def getsockname(self) -> tuple[str, int]:
            return self._bound

        def listen(self, backlog: int) -> None:
            events.append(("listen", backlog))

        def close(self) -> None:
            events.append(("close", None))

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(socket, "SO_EXCLUSIVEADDRUSE", fake_exclusive, raising=False)
    monkeypatch.setattr(socket, "socket", _RecordingSocket)

    win_srv = create_server(spec, backend, port=0)
    try:
        assert win_srv.allow_reuse_address is False
        assert ("setsockopt", (socket.SOL_SOCKET, fake_exclusive, 1)) in events
        assert ("setsockopt", (socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)) not in events
        opt_idx = events.index(("setsockopt", (socket.SOL_SOCKET, fake_exclusive, 1)))
        bind_idx = events.index(("bind", ("127.0.0.1", 0)))
        assert opt_idx < bind_idx
    finally:
        win_srv.server_close()


def test_perimeter_rejects_any_origin_header_across_all_verbs(tmp_path: Path) -> None:
    """P2 (security: cross-origin — reject ANY Origin header with JSON 403 and zero Access-Control-* headers across all verbs)."""
    spec = _sample_spec(tmp_path)
    with _running_server(spec, _FakeBackend()) as srv:
        port = srv.server_port
        # Positive control: valid Host, no Origin -> 200
        status, headers, _body = _raw_http(port, f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        assert status == 200
        assert headers.get("content-type") == ["application/json"]

        for verb in ("GET", "POST", "OPTIONS", "HEAD", "PUT", "DELETE", "PATCH", "BREW"):
            for origin_line in ("Origin: http://evil.example", "Origin:"):
                req = (
                    f"{verb} /v1/audio/speech HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port}\r\n"
                    f"{origin_line}\r\n"
                    f"Content-Length: 0\r\n\r\n"
                ).encode()
                st, hdrs, body = _raw_http(port, req)
                assert st == 403, f"verb={verb} {origin_line!r} returned {st}"
                assert hdrs.get("content-type") == ["application/json"]
                assert "content-length" in hdrs
                assert not any(k.startswith("access-control-") for k in hdrs)
                if verb != "HEAD":
                    parsed = json.loads(body.decode("utf-8"))
                    assert isinstance(parsed.get("error"), str) and parsed["error"]


def test_perimeter_enforces_exact_bound_port_host_allowlist(tmp_path: Path) -> None:
    """P2 (security: cross-origin / DNS rebinding — require exactly one Host matching exact bound port on 127.0.0.1 or localhost)."""
    spec = _sample_spec(tmp_path)
    with _running_server(spec, _FakeBackend()) as srv:
        port = srv.server_port
        other_port = port + 1 if port < 65535 else port - 1

        # Positive controls
        for good_host in ("127.0.0.1", "localhost", f"127.0.0.1:{port}", f"LOCALHOST:{port}"):
            st, _hdrs, _body = _raw_http(port, f"GET /health HTTP/1.1\r\nHost: {good_host}\r\n\r\n".encode())
            assert st == 200, f"expected 200 for allowed Host {good_host!r}, got {st}"

        # Negative equivalence classes across verbs
        bad_host_headers = [
            "",  # missing Host
            f"Host: 127.0.0.1:{port}\r\nHost: 127.0.0.1:{port}\r\n",  # duplicate Host
            f"Host: 127.0.0.1:{other_port}\r\n",  # wrong port
            "Host: evil.com\r\n",  # disallowed host
            f"Host: 0.0.0.0:{port}\r\n",  # wildcard bind address
            "Host: 127.0.0.2\r\n",  # non-127.0.0.1 loopback
        ]
        for verb in ("GET", "POST", "OPTIONS", "HEAD", "PUT", "DELETE", "PATCH", "BREW"):
            for host_block in bad_host_headers:
                req = f"{verb} /health HTTP/1.1\r\n{host_block}\r\n".encode()
                st, hdrs, body = _raw_http(port, req)
                assert st == 403, f"verb={verb} host_block={host_block!r} returned {st}"
                assert hdrs.get("content-type") == ["application/json"]
                assert not any(k.startswith("access-control-") for k in hdrs)
                if verb != "HEAD":
                    assert isinstance(json.loads(body.decode("utf-8")).get("error"), str)


def test_unsupported_verbs_return_json_405_and_unknown_paths_return_json_404(tmp_path: Path) -> None:
    """P1 (API contract: valid-Host/no-Origin unsupported verbs return JSON 405 and unknown paths return JSON 404, never HTML)."""
    spec = _sample_spec(tmp_path)
    with _running_server(spec, _FakeBackend()) as srv:
        port = srv.server_port

        for verb, path in (
            ("PUT", "/v1/audio/speech"),
            ("DELETE", "/v1/models"),
            ("OPTIONS", "/v1/audio/speech"),
            ("PATCH", "/health"),
            ("HEAD", "/health"),
            ("BREW", "/health"),
            ("GET", "/v1/audio/speech"),
            ("POST", "/health"),
        ):
            st, hdrs, body = _raw_http(port, f"{verb} {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            assert st == 405, f"{verb} {path} returned {st}"
            assert hdrs.get("content-type") == ["application/json"]
            assert "content-length" in hdrs
            if verb != "HEAD":
                assert b"<html" not in body.lower()
                assert isinstance(json.loads(body.decode("utf-8")).get("error"), str)

        for verb in ("GET", "POST"):
            st, hdrs, body = _raw_http(
                port,
                f"{verb} /does-not-exist HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: 0\r\n\r\n".encode(),
            )
            assert st == 404, f"{verb} /does-not-exist returned {st}"
            assert hdrs.get("content-type") == ["application/json"]
            assert b"<html" not in body.lower()
            assert isinstance(json.loads(body.decode("utf-8")).get("error"), str)


def test_speech_rejects_transfer_encoding_invalid_content_length_oversized_and_bad_json(tmp_path: Path) -> None:
    """P2 (security: request smuggling & body-cap DoS — reject Transfer-Encoding, bad Content-Length, >64 KiB before reading, and invalid UTF-8/JSON)."""
    spec = _sample_spec(tmp_path)
    with _running_server(spec, _FakeBackend()) as srv:
        port = srv.server_port

        # Transfer-Encoding -> 400
        st, hdrs, _ = _raw_http(
            port,
            f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n".encode(),
        )
        assert st == 400
        assert hdrs.get("content-type") == ["application/json"]

        # Missing Content-Length -> 411
        st, hdrs, _ = _raw_http(
            port,
            f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode(),
        )
        assert st == 411
        assert hdrs.get("content-type") == ["application/json"]

        # Duplicate, non-integer, and negative Content-Length -> 400
        for bad_cl in (
            "Content-Length: 2\r\nContent-Length: 2\r\n",
            "Content-Length: abc\r\n",
            "Content-Length: -5\r\n",
        ):
            st, hdrs, _ = _raw_http(
                port,
                f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n{bad_cl}\r\n".encode(),
            )
            assert st == 400, f"bad_cl={bad_cl!r} returned {st}"
            assert hdrs.get("content-type") == ["application/json"]

        # Content-Length > 65536 -> 413 BEFORE reading body (no body bytes sent)
        st, hdrs, _ = _raw_http(
            port,
            f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: {MAX_REQUEST_BODY_BYTES + 1}\r\n\r\n".encode(),
        )
        assert st == 413
        assert hdrs.get("content-type") == ["application/json"]

        # Invalid UTF-8, invalid JSON, non-object JSON -> 400
        for bad_body in (b"\xff\xfe", b"{not-json", b'["not-an-object"]'):
            req = (
                f"POST /v1/audio/speech HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Content-Length: {len(bad_body)}\r\n\r\n"
            ).encode() + bad_body
            st, hdrs, _ = _raw_http(port, req)
            assert st == 400, f"bad_body={bad_body!r} returned {st}"
            assert hdrs.get("content-type") == ["application/json"]


def test_endpoints_models_health_speech_validation_and_sanitized_errors(tmp_path: Path) -> None:
    """P0 (WS63/WS65 HTTP contract: /v1/models, /health, /v1/audio/speech fields, BadRequestError->400, runtime error->500 sanitized)."""
    spec = _sample_spec(tmp_path)
    secret_path = str(tmp_path / "secret_weights.bin")
    mode: dict[str, str] = {"error": ""}

    def _handler(text: str, voice: str, instructions: str | None) -> tuple[Any, int]:
        if mode["error"] == "bad_request":
            raise BadRequestError("Unknown voice 'ghost'\nwith extra line")
        if mode["error"] == "backend":
            raise BackendError(
                f"mlx-audio synthesis failed: Traceback (most recent call last):\n  File '{secret_path}', line 42"
            )
        if mode["error"] == "runtime":
            raise RuntimeError(f"Traceback (most recent call last):\n  File '{secret_path}', line 99")
        return [0.0, 0.25, -0.25, 0.0], 24000

    backend = _FakeBackend(_handler)
    with _running_server(spec, backend) as srv:
        port = srv.server_port

        # GET /v1/models
        st, hdrs, body = _raw_http(port, f"GET /v1/models HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        assert st == 200
        assert hdrs.get("content-type") == ["application/json"]
        assert json.loads(body.decode("utf-8")) == {
            "object": "list",
            "data": [{"id": "org/qwen3-custom", "object": "model"}],
        }

        # GET /health
        st, hdrs, body = _raw_http(port, f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        assert st == 200
        assert hdrs.get("content-type") == ["application/json"]
        assert json.loads(body.decode("utf-8")) == {
            "status": "ok",
            "model": "org/qwen3-custom",
            "backend": "mlx-audio",
            "speakers": ["aiden", "ryan"],
        }

        def _post_json(payload: dict[str, Any]) -> tuple[int, dict[str, list[str]], bytes]:
            raw = json.dumps(payload).encode("utf-8")
            req = (
                f"POST /v1/audio/speech HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Content-Type: application/json\r\n"
                f"Content-Length: {len(raw)}\r\n\r\n"
            ).encode() + raw
            return _raw_http(port, req)

        # Valid POST with default model "tts-1" and instructions
        st, hdrs, body = _post_json(
            {"model": "tts-1", "input": "Hello", "voice": "ryan", "response_format": "wav", "instructions": "Warm"}
        )
        assert st == 200
        assert hdrs.get("content-type") == ["audio/wav"]
        assert body[:4] == b"RIFF"
        assert backend.calls[-1] == ("Hello", "ryan", "Warm")

        # Valid POST with repo ID model and omitted response_format
        st, _hdrs, body = _post_json({"model": "org/qwen3-custom", "input": "Hi", "voice": "aiden"})
        assert st == 200
        assert body[:4] == b"RIFF"

        # Invalid fields -> 400
        for bad_payload in (
            {"model": "tts-1", "input": "   ", "voice": "ryan"},
            {"model": "tts-1", "input": "Hi", "voice": ""},
            {"model": "tts-1", "input": "Hi", "voice": "ryan", "response_format": "mp3"},
            {"model": "tts-1", "input": "Hi", "voice": "ryan", "instructions": 123},
        ):
            st, hdrs, _ = _post_json(bad_payload)
            assert st == 400, f"payload={bad_payload!r} returned {st}"
            assert hdrs.get("content-type") == ["application/json"]

        # BadRequestError -> 400 single-line JSON
        mode["error"] = "bad_request"
        st, hdrs, body = _post_json({"model": "tts-1", "input": "Hi", "voice": "ghost"})
        assert st == 400
        assert hdrs.get("content-type") == ["application/json"]
        err_msg = json.loads(body.decode("utf-8"))["error"]
        assert "\n" not in err_msg and "ghost" in err_msg

        # BackendError and unexpected RuntimeError -> 500 single-line sanitized JSON (no traceback or path leak)
        for err_mode in ("backend", "runtime"):
            mode["error"] = err_mode
            st, hdrs, body = _post_json({"model": "tts-1", "input": "Hi", "voice": "ryan"})
            assert st == 500
            assert hdrs.get("content-type") == ["application/json"]
            assert "content-length" in hdrs
            assert b"\n" not in body
            raw_text = body.decode("utf-8")
            err_msg = json.loads(raw_text)["error"]
            assert isinstance(err_msg, str) and err_msg
            assert "\n" not in err_msg
            assert "Traceback" not in raw_text
            assert secret_path not in raw_text


def test_speech_serializes_concurrent_inference_behind_lock(tmp_path: Path) -> None:
    """P0 (concurrency safety: concurrent POST /v1/audio/speech requests serialize behind threading.Lock)."""
    spec = _sample_spec(tmp_path)
    state_lock = threading.Lock()
    active = 0
    max_active = 0

    def _slow_handler(text: str, voice: str, instructions: str | None) -> tuple[Any, int]:
        nonlocal active, max_active
        with state_lock:
            active += 1
            if active > max_active:
                max_active = active
        time.sleep(0.08)
        with state_lock:
            active -= 1
        return [0.0, 0.1, -0.1], 24000

    with _running_server(spec, _FakeBackend(_slow_handler)) as srv:
        port = srv.server_port
        results: list[int] = []

        def _worker() -> None:
            raw = json.dumps({"model": "tts-1", "input": "Hello", "voice": "ryan", "response_format": "wav"}).encode()
            req = (
                f"POST /v1/audio/speech HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Content-Length: {len(raw)}\r\n\r\n"
            ).encode() + raw
            st, _hdrs, _body = _raw_http(port, req)
            results.append(st)

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        assert results == [200, 200]
        assert max_active == 1


@pytest.mark.parametrize("disable_numpy", [False, True], ids=["numpy_fast_path", "stdlib_struct_fallback"])
def test_wav_encoding_clamps_and_rejects_non_finite_empty_and_bad_rate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    disable_numpy: bool,
) -> None:
    """P0 (WAV encoding: [-1.0, 1.0] clamped 16-bit mono PCM and 500 on NaN/Inf/empty/sample_rate<=0 on both numpy and struct.pack paths)."""
    if disable_numpy:
        real_import = importlib.import_module

        def _no_numpy(name: str, package: str | None = None) -> Any:
            if name == "numpy":
                raise ImportError("numpy disabled for fallback test")
            return real_import(name, package)

        monkeypatch.setattr(importlib, "import_module", _no_numpy)

    spec = _sample_spec(tmp_path)
    next_result: dict[str, Any] = {"samples": [-1.5, -1.0, 0.0, 1.0, 1.5], "sr": 24000}

    def _handler(text: str, voice: str, instructions: str | None) -> tuple[Any, int]:
        return next_result["samples"], next_result["sr"]

    with _running_server(spec, _FakeBackend(_handler)) as srv:
        port = srv.server_port

        def _call() -> tuple[int, bytes]:
            raw = json.dumps({"model": "tts-1", "input": "Hi", "voice": "ryan", "response_format": "wav"}).encode()
            req = (
                f"POST /v1/audio/speech HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Content-Length: {len(raw)}\r\n\r\n"
            ).encode() + raw
            st, _hdrs, body = _raw_http(port, req)
            return st, body

        st, body = _call()
        assert st == 200
        with wave.open(io.BytesIO(body), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == 24000
            frames = wf.readframes(wf.getnframes())
        decoded = struct.unpack(f"<{len(frames) // 2}h", frames)
        assert decoded == (-32767, -32767, 0, 32767, 32767)

        for bad_samples, bad_sr in (
            ([0.0, float("nan"), 0.0], 24000),
            ([0.0, float("inf"), 0.0], 24000),
            ([0.0, float("-inf"), 0.0], 24000),
            ([], 24000),
            ([0.0, 0.1], 0),
            ([0.0, 0.1], -16000),
        ):
            next_result["samples"] = bad_samples
            next_result["sr"] = bad_sr
            st, _body = _call()
            assert st == 500, f"expected 500 for samples={bad_samples!r} sr={bad_sr!r}, got {st}"


def test_end_to_end_ws63_local_http_probe_and_synthesize(tmp_path: Path) -> None:
    """P0 (WS63 contract integration: probe_local_http and synthesize_local_http succeed against live loopback server.py)."""
    spec = _sample_spec(tmp_path)
    backend = _FakeBackend()
    with _running_server(spec, backend) as srv:
        base_url = f"http://127.0.0.1:{srv.server_port}"

        assert probe_local_http(base_url) is None

        wav_bytes = synthesize_local_http(
            base_url,
            "tts-1",
            "ryan",
            "Hello from SceneVoice.",
            instruction="Calm and clear.",
        )
        assert isinstance(wav_bytes, bytes), f"expected WAV bytes, got {wav_bytes!r}"
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == 24000
            assert wf.getnframes() > 0
        assert backend.calls == [("Hello from SceneVoice.", "ryan", "Calm and clear.")]


def test_cli_uses_create_server_by_default_and_exits_zero_on_signal(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """P0 (CLI wiring & cross-platform graceful shutdown: cli.main defaults to server.create_server, emits READY, serves /health, exits 0 on signal)."""
    spec = _sample_spec(tmp_path)
    backend = _FakeBackend()
    monkeypatch.setattr(cli, "resolve_model", lambda m, backend="auto": spec)
    monkeypatch.setattr(cli, "load_backend", lambda s: backend)

    registered: dict[int, Any] = {}
    orig_signal = signal.signal

    def _capture_signal(signum: int, handler: Any) -> Any:
        if callable(handler) and getattr(handler, "__name__", "") == "_handle_stop":
            registered[signum] = handler
        return orig_signal(signum, handler)

    monkeypatch.setattr(signal, "signal", _capture_signal)

    bound_port: list[int] = []
    real_create = server.create_server

    def _spy_create(s: ModelSpec, b: Any, port: int = 0) -> HfTtsHttpServer:
        srv = real_create(s, b, port)
        bound_port.append(srv.server_port)
        return srv

    monkeypatch.setattr(cli, "create_server", _spy_create, raising=False)
    monkeypatch.setattr(server, "create_server", _spy_create)

    health_status: list[int] = []

    def _client_and_stop() -> None:
        deadline = time.monotonic() + 5.0
        while (not bound_port or signal.SIGINT not in registered) and time.monotonic() < deadline:
            time.sleep(0.02)
        if bound_port:
            conn = http.client.HTTPConnection("127.0.0.1", bound_port[0], timeout=3.0)
            try:
                conn.request("GET", "/health")
                resp = conn.getresponse()
                resp.read()
                health_status.append(resp.status)
            finally:
                conn.close()
        if signal.SIGINT in registered:
            registered[signal.SIGINT](signal.SIGINT, None)

    driver = threading.Thread(target=_client_and_stop, daemon=True)
    driver.start()
    rc = cli.main(["--model", str(spec.snapshot_dir)])
    driver.join(timeout=5.0)

    assert rc == 0
    assert bound_port
    assert health_status == [200]
    assert capsys.readouterr().out == f"READY http://127.0.0.1:{bound_port[0]}\n"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows graceful shutdown uses SIGBREAK/SIGINT; external TerminateProcess/proc.terminate() is forced termination that bypasses Python handlers",
)
def test_cli_subprocess_sigterm_graceful_shutdown_posix(tmp_path: Path) -> None:
    """P0 (CLI POSIX lifecycle: subprocess emits READY on stdout, serves /health, and exits 0 on SIGTERM)."""
    spec = _sample_spec(tmp_path)
    child_script = (
        "import sys, types\n"
        "from scenevoice_hf_tts import cli\n"
        "fake_utils = types.ModuleType('mlx_audio.tts.utils')\n"
        "class _FakeModel:\n"
        "    sample_rate = 24000\n"
        "    def generate(self, **kw): return []\n"
        "fake_utils.load_model = lambda path: _FakeModel()\n"
        "sys.modules['mlx_audio'] = types.ModuleType('mlx_audio')\n"
        "sys.modules['mlx_audio.tts'] = types.ModuleType('mlx_audio.tts')\n"
        "sys.modules['mlx_audio.tts.utils'] = fake_utils\n"
        "raise SystemExit(cli.main(['--model', sys.argv[1], '--backend', 'mlx-audio']))\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", child_script, str(spec.snapshot_dir)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        ready_line = proc.stdout.readline()
        assert ready_line.startswith("READY http://127.0.0.1:"), f"unexpected stdout={ready_line!r}"
        port = int(ready_line.strip().rsplit(":", 1)[1])

        st, _hdrs, body = _raw_http(port, f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        assert st == 200
        assert json.loads(body.decode("utf-8"))["status"] == "ok"

        proc.send_signal(signal.SIGTERM)
        rc = proc.wait(timeout=10)
        assert rc == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_p0_http_kokoro_health_speech_24khz_and_unknown_voice_400(tmp_path: Path) -> None:
    """P0 (Kokoro HTTP integration): /health reports backend='kokoro' and speakers, POST /v1/audio/speech returns 200 audio/wav at 24 kHz ignoring instructions, and unknown voice returns 400 JSON listing speakers."""
    snap = tmp_path / "kokoro-http"
    (snap / "voices").mkdir(parents=True)
    (snap / "config.json").write_text(
        json.dumps(
            {
                "multispeaker": True,
                "istftnet": {"upsample_rates": [10, 6]},
                "plbert": {"hidden_size": 768},
                "vocab": {"a": 1},
            }
        ),
        encoding="utf-8",
    )
    (snap / "kokoro-v1_0.pth").write_bytes(b"stub")
    (snap / "voices" / "jf_alpha.pt").write_bytes(b"stub")
    (snap / "voices" / "jm_kumo.pt").write_bytes(b"stub")

    spec = ModelSpec(
        model_id="hexgrad/Kokoro-82M",
        snapshot_dir=snap,
        backend="kokoro",
        model_type="kokoro",
        speakers=("jf_alpha", "jm_kumo"),
        speaker_map=None,
        supports_instructions=False,
        weight_file="kokoro-v1_0.pth",
    )

    class _FakeKPipeline:
        def __init__(self, *, lang_code: str, repo_id: str, model: Any) -> None:
            self.lang_code = lang_code

        def __call__(self, text: str, *, voice: Any, split_pattern: str) -> list[Any]:
            samples = [0.25 * math.sin(2.0 * math.pi * 440.0 * i / 24000.0) for i in range(600)]
            return [("gs", "ps", samples)]

    class _FakeTorch:
        @staticmethod
        def load(path: str, **kwargs: Any) -> object:
            return object()

    backend = KokoroBackend(spec, object(), _FakeKPipeline, _FakeTorch())
    with _running_server(spec, backend) as srv:
        port = srv.server_port

        # GET /health
        st, hdrs, body = _raw_http(port, f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        assert st == 200
        assert hdrs.get("content-type") == ["application/json"]
        assert json.loads(body.decode("utf-8")) == {
            "status": "ok",
            "model": "hexgrad/Kokoro-82M",
            "backend": "kokoro",
            "speakers": ["jf_alpha", "jm_kumo"],
        }

        def _post(payload: dict[str, Any]) -> tuple[int, dict[str, list[str]], bytes]:
            raw = json.dumps(payload).encode("utf-8")
            req = (
                f"POST /v1/audio/speech HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                f"Content-Type: application/json\r\n"
                f"Content-Length: {len(raw)}\r\n\r\n"
            ).encode() + raw
            return _raw_http(port, req)

        # Valid Kokoro voice -> 200 audio/wav at 24 kHz (ignoring instructions)
        st, hdrs, body = _post(
            {"model": "tts-1", "input": "Konnichiwa", "voice": "JF_ALPHA", "instructions": "ignored"}
        )
        assert st == 200
        assert hdrs.get("content-type") == ["audio/wav"]
        with wave.open(io.BytesIO(body), "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == 24000
            assert wf.getnframes() == 600

        # Unknown voice -> 400 JSON listing available speakers
        st, hdrs, body = _post({"model": "tts-1", "input": "Hello", "voice": "ghost_voice"})
        assert st == 400
        assert hdrs.get("content-type") == ["application/json"]
        err_msg = json.loads(body.decode("utf-8"))["error"]
        assert "jf_alpha" in err_msg and "jm_kumo" in err_msg
