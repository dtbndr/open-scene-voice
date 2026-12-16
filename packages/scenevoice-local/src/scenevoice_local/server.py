"""Hardened 127.0.0.1-only ThreadingHTTPServer implementing the WS68 local HTTP contract."""

from __future__ import annotations

import base64
import binascii
import json
import math
import socket
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast

from scenevoice_local.multipart import (
    MultipartError,
    MultipartTooLargeError,
    parse_multipart_form,
)
from scenevoice_local.offline import ClientInputError
from scenevoice_local.wav_codec import decode_reference_wav_float32

MAX_URI_BYTES: int = 65536
MAX_TTS_BODY_BYTES: int = 64 * 1024
MAX_CLONING_TTS_BODY_BYTES: int = 4 * 1024 * 1024
MAX_REFERENCE_AUDIO_WAV_BYTES: int = 2 * 1024 * 1024
MAX_ASR_BODY_BYTES: int = 105 * 1024 * 1024
MAX_ASR_WAV_BYTES: int = 100 * 1024 * 1024
REQUEST_TIMEOUT_SECONDS: float = 30.0
MIN_SPEED: float = 0.5
MAX_SPEED: float = 2.0


class _PayloadTooLargeError(ValueError):
    """Raised when a decoded request payload exceeds its size limit (maps to HTTP 413)."""

VALID_MODES: frozenset[str] = frozenset({"all", "tts", "asr"})
ASR_MODEL_ALIASES: frozenset[str] = frozenset({"whisper-1", "base.en", "default"})
ASR_RESPONSE_FORMATS: frozenset[str] = frozenset({"verbose_json", "json"})


def is_allowed_host(host_header: str, port: int) -> bool:
    """Allow only 127.0.0.1:<port> and localhost:<port> (portless only on port 80)."""
    normalized = host_header.strip().lower()
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if port == 80:
        allowed.update({"127.0.0.1", "localhost"})
    return normalized in allowed


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")


def _validate_speech_request(
    payload: dict[str, Any], model: Any
) -> tuple[str, str | None, float, Any, int | None, str | None]:
    allowed_models = {"tts-1", "default", model.id}
    if model.pack is not None:
        allowed_models.add(model.pack)
    if "model" in payload:
        req_model = payload["model"]
        if not isinstance(req_model, str) or req_model not in allowed_models:
            raise ClientInputError(f"Unknown model {req_model!r}")

    text = payload.get("input")
    if not isinstance(text, str) or not text.strip():
        raise ClientInputError("Field 'input' must be a non-blank string")

    supports_cloning = bool(getattr(model, "supports_cloning", False))

    raw_voice = payload.get("voice")
    voice: str | None = None
    if raw_voice is not None:
        if not isinstance(raw_voice, str):
            raise ClientInputError("Field 'voice' must be a string")
        if supports_cloning:
            if not raw_voice.strip():
                raise ClientInputError("Field 'voice' must not be blank")
            voice = raw_voice
        else:
            valid_single = model.n_speakers == 1 and raw_voice in ("default", "0")
            if raw_voice not in model.speaker_map and not valid_single:
                raise ClientInputError(f"Unknown voice {raw_voice!r}")
            voice = raw_voice

    raw_fmt = payload.get("response_format")
    if raw_fmt is not None and raw_fmt != "wav":
        raise ClientInputError(f"Unsupported response_format {raw_fmt!r}; only 'wav' is supported")

    raw_speed = payload.get("speed")
    speed = 1.0
    if raw_speed is not None:
        if isinstance(raw_speed, bool) or not isinstance(raw_speed, (int, float)):
            raise ClientInputError("Field 'speed' must be a finite number in [0.5, 2.0]")
        speed = float(raw_speed)
        if not math.isfinite(speed) or speed < MIN_SPEED or speed > MAX_SPEED:
            raise ClientInputError("Field 'speed' must be a finite number in [0.5, 2.0]")

    raw_ref_text = payload.get("reference_text")
    if raw_ref_text is not None and not isinstance(raw_ref_text, str):
        raise ClientInputError("Field 'reference_text' must be a string or null")
    ref_text: str | None = raw_ref_text

    ref_samples: Any = None
    ref_sample_rate: int | None = None
    raw_ref_audio = payload.get("reference_audio")
    if not supports_cloning:
        if raw_ref_audio is not None:
            raise ClientInputError("Field 'reference_audio' is not supported by this model")
    else:
        if not isinstance(raw_ref_audio, str) or not raw_ref_audio.strip():
            raise ClientInputError("Field 'reference_audio' must be a non-empty base64 string")
        try:
            ref_wav_bytes = base64.b64decode(raw_ref_audio.encode("ascii"), validate=True)
        except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
            raise ClientInputError(f"Invalid base64 in 'reference_audio': {exc}") from exc
        if len(ref_wav_bytes) > MAX_REFERENCE_AUDIO_WAV_BYTES:
            raise _PayloadTooLargeError(
                f"Decoded reference_audio exceeds {MAX_REFERENCE_AUDIO_WAV_BYTES} bytes"
            )
        ref_samples, ref_sample_rate = decode_reference_wav_float32(ref_wav_bytes)

    return text, voice, speed, ref_samples, ref_sample_rate, ref_text


class LocalHttpServer(ThreadingHTTPServer):
    """Hardened loopback-only ThreadingHTTPServer with serialized inference lock."""

    daemon_threads = True
    allow_reuse_address = False

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        mode: str = "all",
        tts_engine: Any = None,
        asr_engine: Any = None,
        request_timeout: float = REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        if host != "127.0.0.1":
            raise ValueError(f"Server must bind to 127.0.0.1 only, got {host!r}")
        if mode not in VALID_MODES:
            raise ValueError(f"Unsupported server mode {mode!r}; expected one of {sorted(VALID_MODES)}")
        self.mode = mode
        self.tts_engine = tts_engine if mode in ("all", "tts") else None
        self.asr_engine = asr_engine if mode in ("all", "asr") else None
        self.request_timeout = request_timeout
        self.inference_lock = threading.Lock()
        super().__init__((host, port), _LocalRequestHandler)

    def server_bind(self) -> None:
        if sys.platform == "win32":
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None:
                self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        else:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name = "127.0.0.1"
        self.server_port = int(self.server_address[1])


class _LocalRequestHandler(BaseHTTPRequestHandler):
    def setup(self) -> None:
        self.request.settimeout(cast(LocalHttpServer, self.server).request_timeout)
        super().setup()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        try:
            default_msg = HTTPStatus(code).phrase
        except ValueError:
            default_msg = "HTTP error"
        self._send_json_error(code, message or default_msg, "http_error")

    def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        self._send_bytes(status, "application/json; charset=utf-8", _json_bytes(payload))

    def _send_json_error(self, status: int, message: str, error_type: str = "invalid_request_error") -> None:
        self._send_json(status, {"error": {"message": message, "type": error_type}})

    def _check_perimeter(self) -> bool:
        if len(self.path.encode("utf-8", errors="replace")) > MAX_URI_BYTES:
            self._send_json_error(414, "Request URI too long", "uri_too_long")
            return False
        if self.headers.get_all("Origin"):
            self._send_json_error(403, "Cross-origin requests are forbidden", "forbidden")
            return False
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or not is_allowed_host(hosts[0], cast(LocalHttpServer, self.server).server_port):
            self._send_json_error(403, "Forbidden Host header", "forbidden")
            return False
        return True

    def _read_post_body(self, max_bytes: int) -> bytes | None:
        if self.headers.get_all("Transfer-Encoding"):
            self._send_json_error(400, "Transfer-Encoding is not supported")
            return None
        cl_headers = self.headers.get_all("Content-Length") or []
        if not cl_headers:
            self._send_json_error(411, "Missing Content-Length header")
            return None
        cl_raw = cl_headers[0].strip()
        if len(cl_headers) != 1 or not cl_raw or not cl_raw.isascii() or not cl_raw.isdigit():
            self._send_json_error(400, "Invalid or duplicate Content-Length header")
            return None
        content_length = int(cl_raw)
        if content_length > max_bytes:
            self._send_json_error(413, f"Request body exceeds {max_bytes} bytes", "payload_too_large")
            return None
        chunks: list[bytes] = []
        remaining = content_length
        while remaining > 0:
            chunk = self.rfile.read(remaining)
            if not chunk:
                self._send_json_error(400, "Incomplete request body")
                return None
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _handle_models(self) -> None:
        srv = cast(LocalHttpServer, self.server)
        entries: list[dict[str, Any]] = []
        if srv.tts_engine is not None:
            m = srv.tts_engine.model
            entries.append({
                "id": m.id, "object": "model", "kind": "tts",
                "speakers": list(m.speakers), "default_speaker": m.default_speaker,
                "model_type": m.model_type, "language": m.language,
                "sample_rate": m.sample_rate, "supports_instructions": False,
                "supports_cloning": bool(getattr(m, "supports_cloning", False)),
                "requires_espeak": bool(getattr(m, "requires_espeak", True)),
            })
        if srv.asr_engine is not None:
            entries.append({"id": "base.en", "object": "model", "kind": "asr"})
        self._send_json(200, {"object": "list", "data": entries})

    def _handle_speech(self) -> None:
        srv = cast(LocalHttpServer, self.server)
        if srv.tts_engine is None:
            return self._send_json_error(404, "TTS endpoint is disabled in this mode", "not_found")
        supports_cloning = bool(getattr(srv.tts_engine.model, "supports_cloning", False))
        max_body = MAX_CLONING_TTS_BODY_BYTES if supports_cloning else MAX_TTS_BODY_BYTES
        if (raw_body := self._read_post_body(max_body)) is None:
            return
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            return self._send_json_error(400, "Malformed JSON request body")
        if not isinstance(payload, dict):
            return self._send_json_error(400, "JSON request body must be an object")
        try:
            text, voice, speed, ref_samples, ref_sr, ref_text = _validate_speech_request(
                payload, srv.tts_engine.model
            )
            with srv.inference_lock:
                if supports_cloning:
                    wav_bytes = srv.tts_engine.synthesize(
                        text,
                        voice=voice,
                        speed=speed,
                        reference_audio=ref_samples,
                        reference_sample_rate=ref_sr,
                        reference_text=ref_text,
                    )
                else:
                    wav_bytes = srv.tts_engine.synthesize(text, voice=voice, speed=speed)
        except _PayloadTooLargeError as exc:
            return self._send_json_error(413, str(exc), "payload_too_large")
        except ClientInputError as exc:
            return self._send_json_error(400, str(exc))
        except Exception:
            return self._send_json_error(500, "Internal TTS synthesis error", "server_error")
        self._send_bytes(200, "audio/wav", wav_bytes)

    def _handle_transcriptions(self) -> None:
        srv = cast(LocalHttpServer, self.server)
        if srv.asr_engine is None:
            return self._send_json_error(404, "ASR endpoint is disabled in this mode", "not_found")
        if (raw_body := self._read_post_body(MAX_ASR_BODY_BYTES)) is None:
            return
        try:
            form = parse_multipart_form(
                self.headers.get("Content-Type"), raw_body, max_file_bytes=MAX_ASR_WAV_BYTES
            )
        except MultipartTooLargeError as exc:
            return self._send_json_error(413, str(exc), "payload_too_large")
        except MultipartError as exc:
            return self._send_json_error(400, str(exc))

        wav_bytes = form.files.get("file")
        if not wav_bytes:
            return self._send_json_error(400, "Missing or empty 'file' upload")
        req_models = form.fields.get("model")
        if req_models and req_models[-1] not in ASR_MODEL_ALIASES:
            return self._send_json_error(400, f"Unknown ASR model {req_models[-1]!r}")
        req_formats = form.fields.get("response_format")
        if req_formats and req_formats[-1] not in ASR_RESPONSE_FORMATS:
            return self._send_json_error(400, f"Unsupported response_format {req_formats[-1]!r}")

        try:
            with srv.inference_lock:
                result = srv.asr_engine.transcribe(wav_bytes)
        except ClientInputError as exc:
            return self._send_json_error(400, str(exc))
        except Exception:
            return self._send_json_error(500, "Internal ASR transcription error", "server_error")
        self._send_json(200, result)

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_perimeter():
            return
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send_json(200, {"ok": True, "mode": cast(LocalHttpServer, self.server).mode})
        elif path == "/v1/models":
            self._handle_models()
        else:
            self._send_json_error(404, "Not found", "not_found")

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_perimeter():
            return
        path = self.path.split("?", 1)[0]
        if path == "/v1/audio/speech":
            self._handle_speech()
        elif path == "/v1/audio/transcriptions":
            self._handle_transcriptions()
        else:
            self._send_json_error(404, "Not found", "not_found")

    def _method_not_allowed(self) -> None:
        if self._check_perimeter():
            self._send_json_error(405, "Method not allowed", "method_not_allowed")

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _method_not_allowed


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    mode: str = "all",
    tts_engine: Any = None,
    asr_engine: Any = None,
) -> LocalHttpServer:
    """Create and bind a hardened loopback-only LocalHttpServer."""
    return LocalHttpServer(host=host, port=port, mode=mode, tts_engine=tts_engine, asr_engine=asr_engine)
