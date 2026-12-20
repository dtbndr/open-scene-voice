"""Shared hardened HTTPS transport for hosted TTS and voice APIs (OpenRouter, Deepgram, ElevenLabs)."""

from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any

from scenevoice.progress import failure_kind
from scenevoice.synth.one_line import one_line
from scenevoice.synth.provider import ProviderError
from scenevoice.synth.redact_secret import redact_secret
from scenevoice.synth.secret_header_values import secret_header_values

HOSTED_MAX_RESPONSE_BYTES = 64 * 1024 * 1024  # 64 MiB

_READ_CHUNK_BYTES = 64 * 1024
_EXCERPT_CHARS = 500
_DETAIL_CHARS = 200
_ERROR_BODY_MAX_BYTES = 16 * 1024  # 16 KiB bounded error-body read for structured error_code extraction
_ERROR_CODE_RE = re.compile(r"^[a-z0-9_.-]{1,100}$")
_ALLOWED_METHODS = frozenset({"POST", "DELETE"})

HostedPost = Callable[[str, dict[str, str], bytes, float], tuple[str, bytes]]


class _RedirectError(Exception):
    """Raised by `_NoRedirectHandler` on any 3xx redirect response."""

    def __init__(self, status: int) -> None:
        super().__init__(f"redirect HTTP {status}")
        self.status = status


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject 3xx redirects immediately so Authorization headers are never forwarded."""

    def redirect_request(  # type: ignore[override]
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise _RedirectError(code)


def _redact_all(text: str, secrets: Sequence[str]) -> str:
    for secret in secrets:
        text = redact_secret(text, secret)
    return text


def _extract_error_code(redacted_body: str) -> str | None:
    """Extract a bounded structured error identifier (`detail.status` or `error.code`) from redacted JSON."""
    if not redacted_body:
        return None
    try:
        doc = json.loads(redacted_body)
    except ValueError:
        return None
    if not isinstance(doc, dict):
        return None
    candidates: list[object] = []
    detail = doc.get("detail")
    if isinstance(detail, dict):
        candidates.append(detail.get("status"))
    error = doc.get("error")
    if isinstance(error, dict):
        candidates.append(error.get("code"))
    for candidate in candidates:
        if isinstance(candidate, str) and _ERROR_CODE_RE.fullmatch(candidate) is not None:
            return candidate
    return None


def _map_hosted_error(
    exc: Exception,
    *,
    secrets: tuple[str, ...],
    label: str,
    provider_kind: str,
) -> ProviderError:
    """Map transport/HTTP/redirect exceptions to ProviderError with straddler-safe redaction."""
    if isinstance(exc, _RedirectError):
        return ProviderError(
            f"{label} request failed: redirect HTTP {exc.status} rejected",
            status=exc.status,
            kind=failure_kind(provider_kind, exc.status),
        )
    if isinstance(exc, urllib.error.HTTPError):
        kb = max((len(s.encode("utf-8", errors="replace")) for s in secrets), default=0)
        window = max(_ERROR_BODY_MAX_BYTES + kb, _EXCERPT_CHARS * max(4, kb) + kb)
        try:
            body = exc.read(window).decode("utf-8", errors="replace")
        except Exception:
            body = ""
        body = _redact_all(body, secrets)
        error_code = _extract_error_code(body)
        body = one_line(body)[:_EXCERPT_CHARS]
        message = f"HTTP {exc.code} {body}" if body else f"HTTP {exc.code}"
        return ProviderError(
            message,
            status=exc.code,
            kind=failure_kind(provider_kind, exc.code),
            error_code=error_code,
        )
    name = type(exc).__name__
    if isinstance(exc, urllib.error.URLError):
        reason = _redact_all(one_line(str(exc.reason)), secrets)[:_DETAIL_CHARS]
        return ProviderError(
            f"{label} request failed: {name}: {reason}",
            transport=True,
            kind=failure_kind(provider_kind, None, transport=True),
        )
    if isinstance(exc, OSError):
        detail = _redact_all(one_line(str(exc)), secrets)[:_DETAIL_CHARS]
        return ProviderError(
            f"{label} request failed: {name}: {detail}",
            transport=True,
            kind=failure_kind(provider_kind, None, transport=True),
        )
    is_transport = isinstance(exc, http.client.HTTPException) and not isinstance(
        exc, http.client.InvalidURL
    )
    return ProviderError(
        f"{label} request failed: {name}",
        transport=is_transport,
        kind=failure_kind(provider_kind, None, transport=is_transport),
    )


def _read_bounded(
    response: Any,
    max_bytes: int,
    *,
    label: str,
    provider_kind: str,
) -> bytes:
    """Read response in chunks, failing fast as soon as total exceeds `max_bytes`."""
    chunks: list[bytes] = []
    total = 0
    while True:
        remaining = max_bytes + 1 - total
        chunk = response.read(min(_READ_CHUNK_BYTES, remaining))
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ProviderError(
                f"{label} response exceeded {max_bytes} byte limit",
                kind=failure_kind(provider_kind, None, transport=False),
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _default_open(request: urllib.request.Request, timeout: float) -> Any:
    opener = urllib.request.build_opener(_NoRedirectHandler())
    return opener.open(request, timeout=timeout)


def hosted_request_with(
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout: float,
    *,
    method: str = "POST",
    label: str,
    provider_kind: str,
    opener: Callable[..., Any] = _default_open,
    max_bytes: int = HOSTED_MAX_RESPONSE_BYTES,
    extra_secrets: tuple[str, ...] = (),
) -> tuple[str, bytes]:
    """Send a hardened POST or DELETE to a hosted endpoint; rejects 3xx, enforces bounded read, returns (Content-Type, bytes)."""
    if method not in _ALLOWED_METHODS:
        raise ValueError(f"unsupported hosted HTTP method: {method!r}")
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    secrets = tuple(dict.fromkeys([*extra_secrets, *secret_header_values(headers)]))
    try:
        with opener(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
            if status != 200:
                raise ProviderError(
                    f"HTTP {status}",
                    status=status,
                    kind=failure_kind(provider_kind, status),
                )
            resp_headers = getattr(response, "headers", None)
            content_type = resp_headers.get("Content-Type", "") if resp_headers is not None else ""
            data = _read_bounded(response, max_bytes, label=label, provider_kind=provider_kind)
            return content_type or "", data
    except ProviderError:
        raise
    except (_RedirectError, OSError, http.client.HTTPException, ValueError) as exc:
        raise _map_hosted_error(exc, secrets=secrets, label=label, provider_kind=provider_kind) from exc


def hosted_post_with(
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
    *,
    label: str,
    provider_kind: str,
    opener: Callable[..., Any] = _default_open,
    max_bytes: int = HOSTED_MAX_RESPONSE_BYTES,
    extra_secrets: tuple[str, ...] = (),
) -> tuple[str, bytes]:
    """POST to a hosted endpoint; rejects 3xx, enforces bounded read, returns (Content-Type, bytes)."""
    return hosted_request_with(
        url,
        headers,
        body,
        timeout,
        method="POST",
        label=label,
        provider_kind=provider_kind,
        opener=opener,
        max_bytes=max_bytes,
        extra_secrets=extra_secrets,
    )
