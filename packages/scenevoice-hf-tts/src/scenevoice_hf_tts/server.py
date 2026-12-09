"""Hardened loopback HTTP server for offline Hugging Face TTS models."""

from __future__ import annotations

import http.server
import importlib
import io
import json
import math
import os
import socket
import struct
import sys
import threading
import urllib.parse
import wave
from collections.abc import Iterable
from typing import Any

from scenevoice_hf_tts.backends import BadRequestError, TtsBackend
from scenevoice_hf_tts.resolve import ModelSpec

MAX_REQUEST_BODY_BYTES = 64 * 1024
_BIND_HOST = "127.0.0.1"


def _single_line(message: str) -> str:
    return " ".join(str(message).splitlines()).strip()


def _try_import_numpy() -> Any | None:
    try:
        return importlib.import_module("numpy")
    except ImportError:
        return None


def _flatten_samples(value: Any) -> list[float]:
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [float(value)]
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        out: list[float] = []
        for item in value:
            out.extend(_flatten_samples(item))
        return out
    raise ValueError(f"Unsupported audio sample type: {type(value).__name__}")


def _encode_wav_pcm16(samples: Any, sample_rate: int) -> bytes:
    """Encode float32 audio samples clamped to [-1.0, 1.0] as 16-bit mono PCM WAV."""
    if not isinstance(sample_rate, int) or isinstance(sample_rate, bool) or sample_rate <= 0:
        raise ValueError("Invalid sample_rate")

    np_mod = _try_import_numpy()
    if np_mod is not None:
        arr = np_mod.asarray(samples, dtype=np_mod.float32).reshape(-1)
        if arr.size == 0:
            raise ValueError("Empty audio samples")
        # Check finiteness BEFORE clip (np.clip maps +-Inf to +-1.0 and lets NaN reach int16).
        if not bool(np_mod.all(np_mod.isfinite(arr))):
            raise ValueError("Non-finite audio samples")
        clipped = np_mod.clip(arr, -1.0, 1.0)
        pcm_bytes = np_mod.rint(clipped * 32767.0).astype("<i2").tobytes()
    else:
        flat = _flatten_samples(samples)
        if not flat:
            raise ValueError("Empty audio samples")
        ints: list[int] = []
        for sample in flat:
            # Check finiteness BEFORE clamping (max(-1.0, min(1.0, nan)) returns 1.0).
            if not math.isfinite(sample):
                raise ValueError("Non-finite audio samples")
            clamped = max(-1.0, min(1.0, sample))
            ints.append(int(round(clamped * 32767.0)))
        pcm_bytes = struct.pack(f"<{len(ints)}h", *ints)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class _HfTtsRequestHandler(http.server.BaseHTTPRequestHandler):
    server: HfTtsHttpServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        text = _single_line(message) if message else f"HTTP {code}"
        self._send_json(code, {"error": text or f"HTTP {code}"})
        self.close_connection = True

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if getattr(self, "command", "") != "HEAD":
            self.wfile.write(body)
        self.wfile.flush()

    def _send_wav(self, wav_bytes: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(wav_bytes)))
        self.end_headers()
        self.wfile.write(wav_bytes)
        self.wfile.flush()

    def handle_one_request(self) -> None:
        try:
            self.raw_requestline = self.rfile.readline(65537)
            if len(self.raw_requestline) > 65536:
                self.requestline = ""
                self.request_version = ""
                self.command = ""
                self.send_error(414, "Request-URI too long")
                return
            if not self.raw_requestline:
                self.close_connection = True
                return
            if not self.parse_request():
                return
            self._dispatch_request()
        except (TimeoutError, OSError):
            self.close_connection = True

    def _check_perimeter(self) -> bool:
        if self.headers.get_all("Origin"):
            self._send_json(403, {"error": "Origin header is not allowed"})
            self.close_connection = True
            return False

        hosts = self.headers.get_all("Host")
        if hosts is None or len(hosts) != 1:
            self._send_json(403, {"error": "Missing or duplicate Host header"})
            self.close_connection = True
            return False

        bound_port = self.server.server_port
        allowed_hosts = {
            "127.0.0.1",
            "localhost",
            f"127.0.0.1:{bound_port}",
            f"localhost:{bound_port}",
        }
        if hosts[0].strip().lower() not in allowed_hosts:
            self._send_json(403, {"error": "Disallowed Host header"})
            self.close_connection = True
            return False

        return True

    def _dispatch_request(self) -> None:
        if not self._check_perimeter():
            return

        path = urllib.parse.urlsplit(self.path).path
        if self.command not in {"GET", "POST"}:
            self._send_json(405, {"error": "Method not allowed"})
            self.close_connection = True
            return

        if path == "/v1/models":
            if self.command != "GET":
                self._send_json(405, {"error": "Method not allowed"})
                self.close_connection = True
                return
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [{"id": self.server.spec.model_id, "object": "model"}],
                },
            )
            return

        if path == "/health":
            if self.command != "GET":
                self._send_json(405, {"error": "Method not allowed"})
                self.close_connection = True
                return
            self._send_json(
                200,
                {
                    "status": "ok",
                    "model": self.server.spec.model_id,
                    "backend": self.server.spec.backend,
                    "speakers": list(self.server.spec.speakers),
                },
            )
            return

        if path == "/v1/audio/speech":
            if self.command != "POST":
                self._send_json(405, {"error": "Method not allowed"})
                self.close_connection = True
                return
            self._handle_speech()
            return

        self._send_json(404, {"error": "Not found"})
        self.close_connection = True

    def _handle_speech(self) -> None:
        if self.headers.get_all("Transfer-Encoding"):
            self._send_json(400, {"error": "Transfer-Encoding is not supported"})
            self.close_connection = True
            return

        cl_values = self.headers.get_all("Content-Length")
        if not cl_values:
            self._send_json(411, {"error": "Content-Length header is required"})
            self.close_connection = True
            return
        if len(cl_values) != 1:
            self._send_json(400, {"error": "Duplicate Content-Length header"})
            self.close_connection = True
            return

        raw_cl = cl_values[0].strip()
        if not raw_cl or not raw_cl.isascii() or not raw_cl.isdigit():
            self._send_json(400, {"error": "Invalid Content-Length header"})
            self.close_connection = True
            return

        content_length = int(raw_cl)
        if content_length > MAX_REQUEST_BODY_BYTES:
            self._send_json(413, {"error": f"Request body exceeds {MAX_REQUEST_BODY_BYTES} bytes"})
            self.close_connection = True
            return

        raw_body = self.rfile.read(content_length) if content_length > 0 else b""
        if len(raw_body) != content_length:
            self._send_json(400, {"error": "Incomplete request body"})
            self.close_connection = True
            return

        try:
            text_body = raw_body.decode("utf-8")
        except UnicodeDecodeError:
            self._send_json(400, {"error": "Request body must be valid UTF-8"})
            return

        try:
            payload = json.loads(text_body)
        except ValueError:
            self._send_json(400, {"error": "Request body must be valid JSON"})
            return

        if not isinstance(payload, dict):
            self._send_json(400, {"error": "Request body must be a JSON object"})
            return

        model_val = payload.get("model")
        if model_val is not None and not isinstance(model_val, str):
            self._send_json(400, {"error": "Field 'model' must be a string"})
            return

        raw_input = payload.get("input")
        if not isinstance(raw_input, str) or not raw_input.strip():
            self._send_json(400, {"error": "Field 'input' must be a non-blank string"})
            return

        raw_voice = payload.get("voice")
        if not isinstance(raw_voice, str) or not raw_voice.strip():
            self._send_json(400, {"error": "Field 'voice' must be a non-blank string"})
            return

        raw_format = payload.get("response_format", "wav")
        if raw_format is not None and (not isinstance(raw_format, str) or raw_format != "wav"):
            self._send_json(400, {"error": "Only response_format='wav' is supported"})
            return

        raw_instructions = payload.get("instructions")
        if raw_instructions is not None and not isinstance(raw_instructions, str):
            self._send_json(400, {"error": "Field 'instructions' must be a string"})
            return

        try:
            with self.server.inference_lock:
                samples, sample_rate = self.server.backend.synthesize(
                    raw_input,
                    raw_voice,
                    instructions=raw_instructions,
                )
        except BadRequestError as exc:
            self._send_json(400, {"error": _single_line(str(exc)) or "Bad request"})
            return
        except Exception as exc:
            sys.stderr.write(f"error: synthesis failed: {_single_line(str(exc)) or type(exc).__name__}\n")
            sys.stderr.flush()
            self._send_json(500, {"error": "Synthesis failed"})
            return

        try:
            wav_bytes = _encode_wav_pcm16(samples, sample_rate)
        except Exception:
            self._send_json(500, {"error": "Failed to encode audio response"})
            return

        self._send_wav(wav_bytes)


class HfTtsHttpServer(http.server.ThreadingHTTPServer):
    """Loopback-only ThreadingHTTPServer with Windows SO_EXCLUSIVEADDRUSE and inference serialization."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, spec: ModelSpec, backend: TtsBackend, port: int = 0) -> None:
        self.spec = spec
        self.backend = backend
        self.inference_lock = threading.Lock()
        super().__init__((_BIND_HOST, port), _HfTtsRequestHandler)

    def server_bind(self) -> None:
        if os.name == "nt":
            self.allow_reuse_address = False
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None:
                self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        else:
            self.allow_reuse_address = True
        super().server_bind()


def create_server(spec: ModelSpec, backend: TtsBackend, port: int = 0) -> HfTtsHttpServer:
    """Create and bind a hardened loopback HTTP server on 127.0.0.1:<port>."""
    return HfTtsHttpServer(spec=spec, backend=backend, port=port)
