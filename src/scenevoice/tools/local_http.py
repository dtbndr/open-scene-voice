"""Loopback-only OpenAI-compatible HTTP TTS and ASR client (stdlib only, no keys or proxies)."""

from __future__ import annotations

import base64
import http.client
import io
import ipaddress
import json
import math
import os
import secrets
import socket
import struct
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from scenevoice.tools.audio import wav_to_24k_mono_ceiling
from scenevoice.tools.settings import (
    LOCAL_HTTP_ASR_MODEL,
    LOCAL_HTTP_ASR_URL,
    LOCAL_HTTP_DESIGN_MODEL,
    LOCAL_HTTP_DESIGN_URL,
    LOCAL_HTTP_MODEL,
    LOCAL_HTTP_URL,
    resolve_setting,
)

LOCAL_HTTP_TOOL = "local-http"
LOCAL_HTTP_ASR_TOOL = "local-http-asr"
LOCAL_HTTP_DEFAULT_MODEL = "tts-1"
LOCAL_HTTP_DEFAULT_ASR_MODEL = "whisper-1"
LOCAL_HTTP_TIMEOUT = 300.0
LOCAL_HTTP_PROBE_TIMEOUT = 5.0
LOCAL_HTTP_MAX_BYTES = 100 * 1024 * 1024
LOCAL_HTTP_DESIGN_MAX_BYTES = 25 * 1024 * 1024
LOCAL_HTTP_ASR_MAX_UPLOAD_BYTES = 100 * 1024 * 1024
LOCAL_HTTP_ASR_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
LOCAL_HTTP_MIN_SAMPLE_RATE = 8000
LOCAL_HTTP_MAX_SAMPLE_RATE = 192000
LOCAL_HTTP_MAX_OUTPUT_FRAMES = 43_200_000

_PROBE_MAX_BYTES = 64 * 1024
_READ_CHUNK_BYTES = 64 * 1024
_ERROR_EXCERPT_CHARS = 300
_TARGET_RATE = 24000
_ALLOWED_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_ALLOWED_PATHS = frozenset({"", "/", "/v1", "/v1/"})

ErrorKind = Literal["provider_down", "invalid_input", "other"]


@dataclass(frozen=True)
class LocalHttp:
    """Normalized loopback base URL and model name."""

    base_url: str
    model: str
    model_explicit: bool = False


@dataclass(frozen=True)
class LocalHttpAsr:
    """Normalized loopback base URL and ASR model name."""

    base_url: str
    model: str
    model_explicit: bool = False


@dataclass(frozen=True)
class LocalHttpDesign:
    """Normalized loopback base URL and VoiceDesign model name."""

    base_url: str
    model: str
    model_explicit: bool = False


@dataclass(frozen=True)
class LocalHttpError:
    """Structured failure from `synthesize_local_http` or `transcribe_local_http`."""

    message: str
    status: int | None = None
    kind: ErrorKind = "other"


@dataclass(frozen=True)
class _ParsedUrl:
    base_url: str
    host: str
    port: int
    host_header: str


class _ConnectError(Exception):
    """Wraps a connect-phase OSError so IP failover retries ONLY before bytes are sent."""

    def __init__(self, cause: OSError) -> None:
        super().__init__(str(cause))
        self.cause = cause


class _RedirectError(Exception):
    """Raised by `_NoRedirectHandler` on any 3xx redirect response."""

    def __init__(self, status: int) -> None:
        super().__init__(f"redirect HTTP {status}")
        self.status = status


def _one_line_printable(text: str, *, limit: int = _ERROR_EXCERPT_CHARS) -> str:
    cleaned = "".join(ch if ch.isprintable() and not ch.isspace() else " " for ch in text)
    return " ".join(cleaned.split())[:limit]


def _parse_url(value: str, *, setting_name: str = LOCAL_HTTP_URL) -> _ParsedUrl | str:
    """Validate and normalize a loopback `http://` base URL before any network call."""
    if not value or any(ch.isspace() for ch in value) or not value.isprintable():
        return f"{setting_name} must be a loopback http:// URL with no whitespace or control characters"
    if any(ch in value for ch in ("\\", "?", "#")):
        return f"{setting_name} must not contain backslashes, query strings, or fragments"
    if not value[:7].lower() == "http://":
        return f"{setting_name} must use the http:// scheme on loopback (127.0.0.1, localhost, or [::1])"

    rest = value[7:]
    authority = rest.split("/", 1)[0]
    if not authority or "@" in authority:
        return f"{setting_name} must not include userinfo and must name a loopback host"

    if authority.startswith("["):
        end = authority.find("]")
        if end == -1:
            return f"{setting_name} has an unclosed IPv6 bracket"
        bracketed_host = authority[1:end]
        tail = authority[end + 1 :]
        if bracketed_host != "::1":
            return f"{setting_name} host must be 127.0.0.1, localhost, or [::1]"
        if tail and (not tail.startswith(":") or not tail[1:].isascii() or not tail[1:].isdigit()):
            return f"{setting_name} has an invalid port"
    else:
        if "[" in authority or "]" in authority:
            return f"{setting_name} has malformed brackets"
        if ":" in authority:
            parts = authority.split(":")
            if len(parts) != 2 or not parts[1] or not parts[1].isascii() or not parts[1].isdigit():
                return f"{setting_name} has an invalid port"

    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme.lower() != "http":
        return f"{setting_name} must use the http:// scheme"
    if parsed.username is not None or parsed.password is not None:
        return f"{setting_name} must not include userinfo"
    if parsed.query or parsed.fragment:
        return f"{setting_name} must not include a query string or fragment"

    hostname = parsed.hostname
    if hostname not in _ALLOWED_HOSTS:
        return f"{setting_name} host must be 127.0.0.1, localhost, or [::1]"

    try:
        port = parsed.port
    except ValueError:
        return f"{setting_name} has an invalid port"
    if port is None:
        port = 80
    if not (1 <= port <= 65535):
        return f"{setting_name} port must be between 1 and 65535"

    if parsed.path not in _ALLOWED_PATHS:
        return f"{setting_name} path must be empty, '/', '/v1', or '/v1/'"

    host_display = f"[{hostname}]" if ":" in hostname else hostname
    host_header = host_display if port == 80 else f"{host_display}:{port}"
    return _ParsedUrl(base_url=f"http://{host_header}", host=hostname, port=port, host_header=host_header)


def local_http_url_problem(value: str, *, setting_name: str = LOCAL_HTTP_URL) -> str | None:
    """Why `value` is not a valid loopback local-HTTP base URL, else None."""
    parsed = _parse_url(value, setting_name=setting_name)
    return parsed if isinstance(parsed, str) else None


def normalize_local_http_url(value: str) -> str | None:
    """Normalized loopback base URL (trailing `/` and `/v1` stripped, IPv6 bracketed), else None."""
    parsed = _parse_url(value)
    return None if isinstance(parsed, str) else parsed.base_url


def find_local_http(environ: Mapping[str, str]) -> LocalHttp | str:
    """Presence only (zero network I/O): resolve URL and model from env or `tools.env`."""
    url_setting = resolve_setting(LOCAL_HTTP_URL, environ)
    if url_setting.value is None:
        return url_setting.problem or (
            f"{LOCAL_HTTP_URL} is not set. Run: scenevoice tools set {LOCAL_HTTP_URL} http://127.0.0.1:8000"
        )
    parsed = _parse_url(url_setting.value)
    if isinstance(parsed, str):
        return parsed

    model_setting = resolve_setting(LOCAL_HTTP_MODEL, environ)
    if model_setting.problem is not None:
        return model_setting.problem
    model_explicit = model_setting.value is not None
    model = model_setting.value.strip() if model_setting.value is not None else LOCAL_HTTP_DEFAULT_MODEL
    return LocalHttp(base_url=parsed.base_url, model=model, model_explicit=model_explicit)


class _DeadlineSocket(socket.socket):
    """Socket subclass enforcing a total monotonic deadline across every kernel send/recv."""

    def __init__(self, family: int, socktype: int, proto: int, *, deadline: float) -> None:
        super().__init__(family, socktype, proto)
        self._deadline = deadline

    def _apply_deadline(self) -> None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Local HTTP request timed out")
        super().settimeout(remaining)

    def recv(self, bufsize: int, flags: int = 0) -> bytes:
        self._apply_deadline()
        return super().recv(bufsize, flags)

    def recv_into(self, buffer: Any, nbytes: int = 0, flags: int = 0) -> int:
        self._apply_deadline()
        return super().recv_into(buffer, nbytes, flags)

    def sendall(self, data: Any, flags: int = 0) -> None:
        view = memoryview(data).cast("B")
        total = len(view)
        sent = 0
        while sent < total:
            self._apply_deadline()
            n = super().send(view[sent:], flags)
            if n <= 0:
                raise OSError("socket connection broken")
            sent += n


class _LoopbackHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection pinned to one verified loopback sockaddr with connect-phase error wrapping."""

    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float | None = None,
        *,
        target: tuple[int, int, int, Any],
        deadline: float,
    ) -> None:
        super().__init__(host, port=port, timeout=timeout)
        self._target = target
        self._deadline = deadline

    def connect(self) -> None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Local HTTP request timed out")
        family, socktype, proto, sockaddr = self._target
        sock = _DeadlineSocket(family, socktype, proto, deadline=self._deadline)
        try:
            sock.settimeout(remaining)
            sock.connect(sockaddr)
        except OSError as exc:
            sock.close()
            raise _ConnectError(exc) from exc
        self.sock = sock


class _LoopbackHTTPHandler(urllib.request.HTTPHandler):
    """HTTPHandler that opens `_LoopbackHTTPConnection` for a single verified loopback target."""

    def __init__(self, target: tuple[int, int, int, Any], deadline: float) -> None:
        super().__init__()
        self._target = target
        self._deadline = deadline

    def _make_connection(
        self, host: str, port: int | None = None, timeout: float | None = None, **kwargs: Any
    ) -> _LoopbackHTTPConnection:
        return _LoopbackHTTPConnection(host, port=port, timeout=timeout, target=self._target, deadline=self._deadline)

    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(self._make_connection, req)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Rejects all 3xx redirects without following them and closes the response stream."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        if fp is not None:
            try:
                fp.close()
            except Exception:
                pass
        raise _RedirectError(code)


def _resolve_loopback_targets(
    host: str, port: int, *, deadline: float
) -> list[tuple[int, int, int, Any]] | LocalHttpError:
    """Resolve `(host, port)` within `deadline` and verify EVERY returned IP is loopback before connecting."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return LocalHttpError("Local HTTP request timed out", status=None, kind="provider_down")

    result_box: list[Any] = []
    error_box: list[BaseException] = []

    def _resolve() -> None:
        try:
            result_box.append(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except BaseException as exc:
            error_box.append(exc)

    thread = threading.Thread(target=_resolve, daemon=True)
    thread.start()
    thread.join(remaining)
    if thread.is_alive():
        return LocalHttpError("Local HTTP request timed out", status=None, kind="provider_down")
    if error_box:
        exc = error_box[0]
        if isinstance(exc, OSError):
            return LocalHttpError(
                f"Could not resolve {host}: {_one_line_printable(str(exc))}",
                status=None,
                kind="provider_down",
            )
        raise exc
    infos = result_box[0]
    if not infos:
        return LocalHttpError(f"Could not resolve {host}: no addresses returned", status=None, kind="provider_down")

    for _family, _socktype, _proto, _canon, sockaddr in infos:
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return LocalHttpError(f"Refusing invalid address {ip_str} for {host}", status=None, kind="other")
        if not addr.is_loopback:
            return LocalHttpError(
                f"Refusing non-loopback address {ip_str} resolved for {host}",
                status=None,
                kind="other",
            )

    targets: list[tuple[int, int, int, Any]] = []
    seen: set[tuple[int, Any]] = set()
    for family, socktype, proto, _canon, sockaddr in infos:
        key = (int(family), sockaddr)
        if key not in seen:
            seen.add(key)
            targets.append((int(family), int(socktype), int(proto), sockaddr))
    return targets


def _extract_error_detail(decoded: str) -> str:
    try:
        parsed = json.loads(decoded)
    except ValueError:
        return decoded
    if not isinstance(parsed, dict):
        return decoded
    detail = parsed.get("detail")
    if isinstance(detail, str) and detail.strip():
        return detail
    if isinstance(detail, list):
        msgs = [
            item["msg"].strip()
            for item in detail
            if isinstance(item, dict) and isinstance(item.get("msg"), str) and item["msg"].strip()
        ]
        if msgs:
            return "; ".join(msgs)
    err_obj = parsed.get("error")
    if isinstance(err_obj, str) and err_obj.strip():
        return err_obj
    if isinstance(err_obj, dict):
        err_msg = err_obj.get("message")
        if isinstance(err_msg, str) and err_msg.strip():
            return err_msg
    msg = parsed.get("message")
    if isinstance(msg, str) and msg.strip():
        return msg
    return decoded


def _read_error_excerpt(exc: urllib.error.HTTPError, deadline: float) -> str:
    try:
        if deadline - time.monotonic() <= 0:
            return ""
        raw = exc.read(_PROBE_MAX_BYTES)
    except Exception:
        return ""
    if not raw:
        return ""
    decoded = raw.decode("utf-8", errors="replace")
    return _one_line_printable(_extract_error_detail(decoded), limit=_ERROR_EXCERPT_CHARS)


def _read_bounded(response: Any, max_bytes: int, deadline: float, *, fail_on_overflow: bool) -> bytes | None:
    chunks: list[bytes] = []
    total = 0
    while True:
        if deadline - time.monotonic() <= 0:
            raise TimeoutError("Local HTTP request timed out")
        to_read = min(_READ_CHUNK_BYTES, max_bytes - total + (1 if fail_on_overflow else 0))
        if to_read <= 0:
            break
        chunk = response.read(to_read)
        if not chunk:
            if not getattr(response, "chunked", False):
                remaining_length = getattr(response, "length", None)
                if isinstance(remaining_length, int) and remaining_length > 0:
                    raise http.client.IncompleteRead(b"".join(chunks), remaining_length)
            break
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
        if deadline - time.monotonic() <= 0:
            raise TimeoutError("Local HTTP request timed out")
    return b"".join(chunks)


def _request_loopback(
    parsed: _ParsedUrl,
    method: str,
    path: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    timeout: float,
    max_bytes: int,
    fail_on_overflow: bool,
) -> tuple[int, bytes] | LocalHttpError:
    deadline = time.monotonic() + timeout
    targets = _resolve_loopback_targets(parsed.host, parsed.port, deadline=deadline)
    if isinstance(targets, LocalHttpError):
        return targets

    last_connect_err: OSError | None = None

    for target in targets:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return LocalHttpError("Local HTTP request timed out", status=None, kind="provider_down")

        ip_str = str(target[3][0]).split("%", 1)[0]
        ip_host = f"[{ip_str}]" if ":" in ip_str else ip_str
        url = f"http://{ip_host}:{parsed.port}{path}"
        req_headers = {"Host": parsed.host_header, **(dict(headers) if headers else {})}
        request = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _LoopbackHTTPHandler(target, deadline),
            _NoRedirectHandler(),
        )
        try:
            with opener.open(request, timeout=remaining) as response:
                status = getattr(response, "status", None)
                if status != 200:
                    return LocalHttpError(
                        f"Local HTTP server returned unexpected HTTP {status}",
                        status=status if isinstance(status, int) else None,
                        kind="other",
                    )
                data = _read_bounded(response, max_bytes, deadline, fail_on_overflow=fail_on_overflow)
                if data is None:
                    return LocalHttpError(
                        f"Local HTTP response exceeded {max_bytes} bytes",
                        status=200,
                        kind="other",
                    )
                return 200, data
        except _ConnectError as exc:
            last_connect_err = exc.cause
            continue
        except _RedirectError as exc:
            return LocalHttpError(
                f"Local HTTP server returned redirect HTTP {exc.status}",
                status=exc.status,
                kind="other",
            )
        except urllib.error.HTTPError as exc:
            try:
                excerpt = _read_error_excerpt(exc, deadline)
            finally:
                exc.close()
            message = f"HTTP {exc.code}: {excerpt}" if excerpt else f"HTTP {exc.code}"
            if 500 <= exc.code <= 599:
                kind: ErrorKind = "provider_down"
            elif exc.code in (400, 422):
                kind = "invalid_input"
            else:
                kind = "other"
            return LocalHttpError(message, status=exc.code, kind=kind)
        except (OSError, http.client.HTTPException) as exc:
            detail = _one_line_printable(str(exc) or type(exc).__name__)
            return LocalHttpError(f"Local HTTP request failed: {detail}", status=None, kind="provider_down")
        except ValueError as exc:
            detail = _one_line_printable(str(exc) or type(exc).__name__)
            return LocalHttpError(f"Local HTTP request failed: {detail}", status=None, kind="other")

    detail = _one_line_printable(str(last_connect_err)) if last_connect_err is not None else "connection failed"
    return LocalHttpError(f"Could not connect to {parsed.base_url}: {detail}", status=None, kind="provider_down")


def probe_local_http(base_url: str, *, timeout: float = LOCAL_HTTP_PROBE_TIMEOUT) -> str | None:
    """Probe `GET <base>/v1/models` (with one fallback to `GET <base>/health` on 404/405). Never synthesizes audio."""
    parsed = _parse_url(base_url)
    if isinstance(parsed, str):
        return parsed

    res = _request_loopback(
        parsed,
        "GET",
        "/v1/models",
        timeout=timeout,
        max_bytes=_PROBE_MAX_BYTES,
        fail_on_overflow=False,
    )
    if not isinstance(res, LocalHttpError):
        return None
    if res.status in (404, 405):
        fallback = _request_loopback(
            parsed,
            "GET",
            "/health",
            timeout=timeout,
            max_bytes=_PROBE_MAX_BYTES,
            fail_on_overflow=False,
        )
        if not isinstance(fallback, LocalHttpError):
            return None
        return _one_line_printable(fallback.message)
    return _one_line_printable(res.message)


def _check_wav_bounds(raw: bytes) -> str | None:
    """Verify WAV readability, sample-rate bounds, and projected 24 kHz frame count before resampling."""
    if not raw:
        return "Local HTTP server returned empty audio"
    from scipy.io import wavfile

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", wavfile.WavFileWarning)
            rate, data = wavfile.read(io.BytesIO(raw))
    except (ValueError, EOFError, OSError, struct.error, MemoryError) as exc:
        return f"Local HTTP server returned unreadable audio: {_one_line_printable(str(exc))}"
    if data.size == 0:
        return "Local HTTP server returned audio with no samples"
    if not (LOCAL_HTTP_MIN_SAMPLE_RATE <= rate <= LOCAL_HTTP_MAX_SAMPLE_RATE):
        return (
            f"Local HTTP audio sample rate {rate} Hz is outside "
            f"{LOCAL_HTTP_MIN_SAMPLE_RATE}..{LOCAL_HTTP_MAX_SAMPLE_RATE} Hz"
        )
    projected_frames = math.ceil(data.shape[0] * _TARGET_RATE / rate)
    if projected_frames > LOCAL_HTTP_MAX_OUTPUT_FRAMES:
        return f"Local HTTP audio exceeds maximum length ({LOCAL_HTTP_MAX_OUTPUT_FRAMES} frames at 24 kHz)"
    return None


def synthesize_local_http(
    base_url: str,
    model: str,
    voice: str | None,
    text: str,
    *,
    instruction: str | None = None,
    reference_audio: str | None = None,
    reference_text: str | None = None,
    timeout: float = LOCAL_HTTP_TIMEOUT,
) -> bytes | LocalHttpError:
    """POST `/v1/audio/speech` on a loopback server and return 24 kHz mono 16-bit WAV bytes or `LocalHttpError`."""
    if not text.strip():
        return LocalHttpError("Local HTTP text must not be blank", status=None, kind="invalid_input")
    parsed = _parse_url(base_url)
    if isinstance(parsed, str):
        return LocalHttpError(parsed, status=None, kind="other")

    payload: dict[str, str] = {
        "model": model,
        "input": text,
        "response_format": "wav",
    }
    if voice is not None:
        payload["voice"] = voice
    if instruction is not None and instruction.strip():
        payload["instructions"] = instruction
    if reference_audio is not None:
        payload["reference_audio"] = reference_audio
    if reference_text is not None:
        payload["reference_text"] = reference_text

    res = _request_loopback(
        parsed,
        "POST",
        "/v1/audio/speech",
        headers={"Content-Type": "application/json"},
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        timeout=timeout,
        max_bytes=LOCAL_HTTP_MAX_BYTES,
        fail_on_overflow=True,
    )
    if isinstance(res, LocalHttpError):
        return res

    _status, raw = res
    bounds_problem = _check_wav_bounds(raw)
    if bounds_problem is not None:
        return LocalHttpError(bounds_problem, status=200, kind="other")
    try:
        return wav_to_24k_mono_ceiling(raw)
    except (ValueError, MemoryError) as exc:
        return LocalHttpError(
            f"Local HTTP server returned unreadable audio: {_one_line_printable(str(exc))}",
            status=200,
            kind="other",
        )


def _is_missing_data_uri_ref_audio_error(err: LocalHttpError) -> bool:
    if err.status != 400:
        return False
    lowered = err.message.lower()
    return "reference audio file not found" in lowered and "data:audio/wav;base64," in lowered


def _write_temp_ref_wav(ref_audio_wav: bytes) -> str:
    fd, temp_path = tempfile.mkstemp(prefix="scenevoice-ref-", suffix=".wav")
    try:
        if os.name != "nt":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(ref_audio_wav)
            handle.flush()
    except BaseException:
        if fd != -1:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise
    return temp_path


def _post_clone_with_temp_path(
    parsed: _ParsedUrl,
    base_payload: dict[str, Any],
    ref_audio_wav: bytes,
    *,
    timeout: float,
) -> tuple[int, bytes] | LocalHttpError:
    try:
        temp_path = _write_temp_ref_wav(ref_audio_wav)
    except OSError as exc:
        return LocalHttpError(
            f"Could not write temporary reference audio: {_one_line_printable(str(exc))}",
            status=None,
            kind="other",
        )
    try:
        payload = {**base_payload, "ref_audio": temp_path}
        return _request_loopback(
            parsed,
            "POST",
            "/v1/audio/speech",
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            timeout=timeout,
            max_bytes=LOCAL_HTTP_MAX_BYTES,
            fail_on_overflow=True,
        )
    finally:
        try:
            os.unlink(temp_path)
        except OSError:
            pass


def clone_local_http(
    base_url: str,
    model: str,
    text: str,
    ref_audio_wav: bytes,
    *,
    ref_text: str | None = None,
    instruction: str | None = None,
    timeout: float = LOCAL_HTTP_TIMEOUT,
    prefer_temp_path: bool = False,
    on_temp_path_fallback: Callable[[], None] | None = None,
) -> bytes | LocalHttpError:
    """POST `/v1/audio/speech` voice-cloning request on a loopback server and return 24 kHz mono 16-bit WAV bytes."""
    if not text.strip():
        return LocalHttpError("Local HTTP text must not be blank", status=None, kind="invalid_input")
    if not ref_audio_wav:
        return LocalHttpError("Local HTTP reference audio must not be empty", status=None, kind="invalid_input")
    parsed = _parse_url(base_url)
    if isinstance(parsed, str):
        return LocalHttpError(parsed, status=None, kind="other")

    base_payload: dict[str, Any] = {
        "model": model,
        "input": text,
        "response_format": "wav",
        "task_type": "Base",
    }
    stripped_ref_text = ref_text.strip() if ref_text is not None else ""
    if stripped_ref_text:
        base_payload["ref_text"] = stripped_ref_text
    else:
        base_payload["x_vector_only_mode"] = True
    if instruction is not None and instruction.strip():
        base_payload["instructions"] = instruction
        base_payload["instruct"] = instruction

    deadline = time.monotonic() + timeout
    used_fallback = False

    if prefer_temp_path:
        res = _post_clone_with_temp_path(parsed, base_payload, ref_audio_wav, timeout=timeout)
    else:
        ref_data_uri = "data:audio/wav;base64," + base64.b64encode(ref_audio_wav).decode("ascii")
        payload = {**base_payload, "ref_audio": ref_data_uri}
        res = _request_loopback(
            parsed,
            "POST",
            "/v1/audio/speech",
            headers={"Content-Type": "application/json"},
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            timeout=timeout,
            max_bytes=LOCAL_HTTP_MAX_BYTES,
            fail_on_overflow=True,
        )
        if isinstance(res, LocalHttpError) and _is_missing_data_uri_ref_audio_error(res):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return LocalHttpError("Local HTTP request timed out", status=None, kind="provider_down")
            used_fallback = True
            res = _post_clone_with_temp_path(parsed, base_payload, ref_audio_wav, timeout=remaining)

    if isinstance(res, LocalHttpError):
        return res

    _status, raw = res
    bounds_problem = _check_wav_bounds(raw)
    if bounds_problem is not None:
        return LocalHttpError(bounds_problem, status=200, kind="other")
    try:
        normalized = wav_to_24k_mono_ceiling(raw)
    except (ValueError, MemoryError) as exc:
        return LocalHttpError(
            f"Local HTTP server returned unreadable audio: {_one_line_printable(str(exc))}",
            status=200,
            kind="other",
        )
    if used_fallback and on_temp_path_fallback is not None:
        on_temp_path_fallback()
    return normalized


def find_local_http_asr(environ: Mapping[str, str]) -> LocalHttpAsr | str:
    """Presence only (zero network I/O): resolve ASR URL (fallback to TTS URL when unset) and ASR model."""
    asr_url = resolve_setting(LOCAL_HTTP_ASR_URL, environ)
    if asr_url.problem is not None:
        return asr_url.problem
    if asr_url.value is not None:
        raw_url, url_setting_name = asr_url.value, LOCAL_HTTP_ASR_URL
    else:
        shared_url = resolve_setting(LOCAL_HTTP_URL, environ)
        if shared_url.value is None:
            return shared_url.problem or (
                f"{LOCAL_HTTP_ASR_URL} (or {LOCAL_HTTP_URL}) is not set. "
                f"Run: scenevoice tools set {LOCAL_HTTP_ASR_URL} http://127.0.0.1:8000"
            )
        raw_url, url_setting_name = shared_url.value, LOCAL_HTTP_URL

    parsed = _parse_url(raw_url, setting_name=url_setting_name)
    if isinstance(parsed, str):
        return parsed

    model_setting = resolve_setting(LOCAL_HTTP_ASR_MODEL, environ)
    if model_setting.problem is not None:
        return model_setting.problem
    model_explicit = model_setting.value is not None
    model = model_setting.value.strip() if model_setting.value is not None else LOCAL_HTTP_DEFAULT_ASR_MODEL
    return LocalHttpAsr(base_url=parsed.base_url, model=model, model_explicit=model_explicit)


def _build_asr_multipart(model: str, wav: bytes) -> tuple[str, bytes]:
    model_bytes = model.encode("utf-8")
    while True:
        boundary = f"scenevoice-{secrets.token_hex(16)}"
        boundary_bytes = boundary.encode("ascii")
        if boundary_bytes not in wav and boundary_bytes not in model_bytes:
            break

    delimiter = b"--" + boundary_bytes + b"\r\n"
    parts = [
        (
            delimiter
            + b'Content-Disposition: form-data; name="file"; filename="scene.wav"\r\n'
            + b"Content-Type: audio/wav\r\n\r\n"
            + wav
            + b"\r\n"
        ),
        delimiter + b'Content-Disposition: form-data; name="model"\r\n\r\n' + model_bytes + b"\r\n",
        delimiter + b'Content-Disposition: form-data; name="response_format"\r\n\r\nverbose_json\r\n',
        delimiter + b'Content-Disposition: form-data; name="timestamp_granularities[]"\r\n\r\nword\r\n',
        b"--" + boundary_bytes + b"--\r\n",
    ]
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


def transcribe_local_http(
    base_url: str,
    model: str,
    wav: bytes,
    *,
    timeout: float = LOCAL_HTTP_TIMEOUT,
) -> bytes | LocalHttpError:
    """POST `/v1/audio/transcriptions` on a loopback server and return raw 200 response bytes or `LocalHttpError`."""
    if not wav:
        return LocalHttpError("Local HTTP ASR audio must not be empty", status=None, kind="invalid_input")
    if len(wav) > LOCAL_HTTP_ASR_MAX_UPLOAD_BYTES:
        return LocalHttpError(
            f"Local HTTP ASR audio upload exceeded {LOCAL_HTTP_ASR_MAX_UPLOAD_BYTES} bytes",
            status=None,
            kind="other",
        )
    parsed = _parse_url(base_url, setting_name=LOCAL_HTTP_ASR_URL)
    if isinstance(parsed, str):
        return LocalHttpError(parsed, status=None, kind="other")

    content_type, body = _build_asr_multipart(model, wav)
    res = _request_loopback(
        parsed,
        "POST",
        "/v1/audio/transcriptions",
        headers={"Content-Type": content_type},
        body=body,
        timeout=timeout,
        max_bytes=LOCAL_HTTP_ASR_MAX_RESPONSE_BYTES,
        fail_on_overflow=True,
    )
    if isinstance(res, LocalHttpError):
        return res
    _status, raw = res
    return raw


def find_local_http_design(
    environ: Mapping[str, str],
    *,
    model_override: str | None = None,
) -> LocalHttpDesign | str:
    """Presence only (zero network I/O): resolve VoiceDesign URL and model from override, env, or `tools.env`."""
    design_url = resolve_setting(LOCAL_HTTP_DESIGN_URL, environ)
    if design_url.problem is not None:
        return design_url.problem
    if design_url.value is not None:
        raw_url, url_setting_name = design_url.value, LOCAL_HTTP_DESIGN_URL
    else:
        shared_url = resolve_setting(LOCAL_HTTP_URL, environ)
        if shared_url.value is None:
            return shared_url.problem or (
                f"{LOCAL_HTTP_DESIGN_URL} (or {LOCAL_HTTP_URL}) is not set. "
                f"Run: scenevoice tools set {LOCAL_HTTP_DESIGN_URL} http://127.0.0.1:8000"
            )
        raw_url, url_setting_name = shared_url.value, LOCAL_HTTP_URL

    parsed = _parse_url(raw_url, setting_name=url_setting_name)
    if isinstance(parsed, str):
        return parsed

    if model_override is not None:
        if not model_override.strip() or not model_override.isprintable():
            return "--model must be a non-blank line of text"
        return LocalHttpDesign(base_url=parsed.base_url, model=model_override.strip(), model_explicit=True)

    design_model = resolve_setting(LOCAL_HTTP_DESIGN_MODEL, environ)
    if design_model.problem is not None:
        return design_model.problem
    if design_model.value is not None:
        return LocalHttpDesign(base_url=parsed.base_url, model=design_model.value.strip(), model_explicit=True)

    shared_model = resolve_setting(LOCAL_HTTP_MODEL, environ)
    if shared_model.problem is not None:
        return shared_model.problem
    if shared_model.value is not None:
        return LocalHttpDesign(base_url=parsed.base_url, model=shared_model.value.strip(), model_explicit=True)

    return LocalHttpDesign(base_url=parsed.base_url, model=LOCAL_HTTP_DEFAULT_MODEL, model_explicit=False)


def design_local_http(
    base_url: str,
    model: str,
    text: str,
    prompt: str,
    *,
    timeout: float = LOCAL_HTTP_TIMEOUT,
) -> bytes | LocalHttpError:
    """POST `/v1/audio/speech` VoiceDesign request on a loopback server and return raw validated WAV bytes."""
    if not prompt.strip():
        return LocalHttpError("Local HTTP design prompt must not be blank", status=None, kind="invalid_input")
    if not text.strip():
        return LocalHttpError("Local HTTP sample text must not be blank", status=None, kind="invalid_input")
    parsed = _parse_url(base_url, setting_name=LOCAL_HTTP_DESIGN_URL)
    if isinstance(parsed, str):
        return LocalHttpError(parsed, status=None, kind="other")

    stripped_prompt = prompt.strip()
    payload: dict[str, str] = {
        "model": model,
        "input": text.strip(),
        "response_format": "wav",
        "instructions": stripped_prompt,
        "instruct": stripped_prompt,
        "task_type": "VoiceDesign",
    }

    res = _request_loopback(
        parsed,
        "POST",
        "/v1/audio/speech",
        headers={"Content-Type": "application/json"},
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        timeout=timeout,
        max_bytes=LOCAL_HTTP_DESIGN_MAX_BYTES,
        fail_on_overflow=True,
    )
    if isinstance(res, LocalHttpError):
        return res

    _status, raw = res
    bounds_problem = _check_wav_bounds(raw)
    if bounds_problem is not None:
        return LocalHttpError(bounds_problem, status=200, kind="other")
    return raw
