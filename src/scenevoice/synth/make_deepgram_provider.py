"""Deepgram TTS provider: HTTPS POST to /v1/speak (Aura-2) and /v2/speak (Flux), PCM -> 24 kHz mono WAV."""

from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Callable
from typing import Any

from scenevoice.progress import failure_kind
from scenevoice.synth.hosted_post import (
    HOSTED_MAX_RESPONSE_BYTES,
    HostedPost,
    _default_open,
    hosted_post_with,
)
from scenevoice.synth.one_line import one_line
from scenevoice.synth.pcm_to_wav import pcm_to_wav
from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.synth.redact_secret import redact_secret
from scenevoice.synth.validate_audio import validate_audio
from scenevoice.validation import Violation

DEEPGRAM_ENDPOINTS: dict[str, str] = {
    "deepgram-aura-2": "https://api.deepgram.com/v1/speak",
    "deepgram-flux": "https://api.deepgram.com/v2/speak",
}
DEEPGRAM_MODELS: tuple[str, ...] = tuple(DEEPGRAM_ENDPOINTS)
DEEPGRAM_MAX_RESPONSE_BYTES = HOSTED_MAX_RESPONSE_BYTES

_TARGET_RATE = 24000
_TIMEOUT_SECONDS = 180.0
_PCM_MEDIA_TYPES = frozenset({"audio/l16", "audio/pcm"})
_DIGITS_RE = re.compile(r"[0-9]+")
_VOICE_PATTERNS: dict[str, tuple[re.Pattern[str], str]] = {
    "deepgram-aura-2": (re.compile(r"aura-2-[A-Za-z0-9][A-Za-z0-9._-]*"), "aura-2-"),
    "deepgram-flux": (re.compile(r"flux-[A-Za-z0-9][A-Za-z0-9._-]*"), "flux-"),
}

DeepgramPost = HostedPost


def check_deepgram_voice(model: str, voice: str) -> Violation | None:
    """Validate that `voice` matches the required Deepgram family prefix and safe slug charset."""
    entry = _VOICE_PATTERNS.get(model)
    if entry is None:
        return Violation("synth-option", f"voice is not valid for unknown Deepgram model {model!r}")
    pattern, prefix = entry
    if pattern.fullmatch(voice) is None:
        return Violation(
            "synth-option",
            f"voice must start with '{prefix}' and use only letters, digits, '.', '_' or '-' (for {model})",
        )
    return None


def build_deepgram_request(
    api_key: str, model: str, request: ProviderRequest
) -> tuple[str, dict[str, str], bytes]:
    """Build URL, headers, and UTF-8 JSON body for Deepgram /v1/speak or /v2/speak."""
    endpoint = DEEPGRAM_ENDPOINTS.get(model)
    if endpoint is None:
        raise ProviderError(
            f"Deepgram unsupported model: {model}",
            kind=failure_kind("deepgram", None, transport=False),
        )
    query = urllib.parse.urlencode(
        {
            "model": request.voice,
            "encoding": "linear16",
            "container": "none",
            "sample_rate": str(_TARGET_RATE),
        }
    )
    headers = {
        "Authorization": f"Token {api_key}",
        "Content-Type": "application/json",
    }
    payload = json.dumps({"text": request.body}).encode("utf-8")
    return f"{endpoint}?{query}", headers, payload


def _deepgram_post_with(
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
    *,
    opener: Callable[..., Any] = _default_open,
    max_bytes: int = DEEPGRAM_MAX_RESPONSE_BYTES,
    extra_secrets: tuple[str, ...] = (),
) -> tuple[str, bytes]:
    return hosted_post_with(
        url,
        headers,
        body,
        timeout,
        label="Deepgram",
        provider_kind="deepgram",
        opener=opener,
        max_bytes=max_bytes,
        extra_secrets=extra_secrets,
    )


def deepgram_post(
    url: str, headers: dict[str, str], body: bytes, timeout: float
) -> tuple[str, bytes]:
    """POST JSON to Deepgram speak endpoint; rejects 3xx, enforces 64 MiB cap, returns (Content-Type, bytes)."""
    return _deepgram_post_with(url, headers, body, timeout)


def _parse_deepgram_content_type(content_type: str | None) -> None:
    """Validate audio/l16 or audio/pcm Content-Type and optional rate=24000 / channels=1 parameters."""
    if not isinstance(content_type, str) or not content_type.strip():
        raise ProviderError(
            "Deepgram response missing Content-Type header",
            kind=failure_kind("deepgram", None, transport=False),
        )
    parts = [part.strip() for part in content_type.split(";")]
    media_type = parts[0].lower()
    if media_type not in _PCM_MEDIA_TYPES:
        raise ProviderError(
            f"Deepgram response media type must be audio/l16 or audio/pcm (got {one_line(media_type)[:40]})",
            kind=failure_kind("deepgram", None, transport=False),
        )
    for param in parts[1:]:
        if not param:
            continue
        key, sep, raw_val = param.partition("=")
        if not sep:
            continue
        name = key.strip().lower()
        val = raw_val.strip().strip('"')
        if name == "rate":
            if _DIGITS_RE.fullmatch(val) is None or int(val) != _TARGET_RATE:
                raise ProviderError(
                    f"Deepgram response PCM rate must be {_TARGET_RATE} (got {one_line(val)[:20]})",
                    kind=failure_kind("deepgram", None, transport=False),
                )
        elif name == "channels":
            if _DIGITS_RE.fullmatch(val) is None or int(val) != 1:
                raise ProviderError(
                    f"Deepgram response PCM channels must be 1 (got {one_line(val)[:20]})",
                    kind=failure_kind("deepgram", None, transport=False),
                )


def parse_deepgram_response(content_type: str | None, pcm: bytes) -> ProviderAudio:
    """Validate Deepgram raw 24 kHz mono 16-bit LE PCM response and wrap into WAV."""
    _parse_deepgram_content_type(content_type)
    if not pcm:
        raise ProviderError(
            "Deepgram response audio is empty",
            kind=failure_kind("deepgram", None, transport=False),
        )
    if len(pcm) % 2 != 0:
        raise ProviderError(
            "Deepgram response PCM byte length is not aligned to 16-bit mono samples",
            kind=failure_kind("deepgram", None, transport=False),
        )
    wav = pcm_to_wav(pcm, sample_rate=_TARGET_RATE)
    audio = ProviderAudio("audio/wav", wav)
    bad = validate_audio(audio)
    if bad is not None:
        raise ProviderError(
            bad.message,
            kind=failure_kind("deepgram", None, transport=False),
        )
    return audio


def make_deepgram_provider(
    env: dict[str, str], model: str, post: DeepgramPost = deepgram_post
) -> Provider:
    """Create a Deepgram TTS provider for `model` using `DEEPGRAM_API_KEY`."""
    raw_key = env["DEEPGRAM_API_KEY"]
    key = raw_key.strip()

    def provider(request: ProviderRequest) -> ProviderAudio:
        try:
            url, headers, payload = build_deepgram_request(key, model, request)
            if post is deepgram_post:
                content_type, raw_pcm = _deepgram_post_with(
                    url, headers, payload, _TIMEOUT_SECONDS, extra_secrets=(raw_key,)
                )
            else:
                content_type, raw_pcm = post(url, headers, payload, _TIMEOUT_SECONDS)
            return parse_deepgram_response(content_type, raw_pcm)
        except ProviderError as exc:
            kind = exc.kind or failure_kind(
                "deepgram", exc.status, transport=exc.transport
            )
            raise ProviderError(
                redact_secret(str(exc), raw_key),
                status=exc.status,
                transport=exc.transport,
                kind=kind,
            ) from exc
        except Exception as exc:
            message = f"Deepgram request failed: {type(exc).__name__}"
            raise ProviderError(
                redact_secret(message, raw_key),
                kind=failure_kind("deepgram", None, transport=False),
            ) from exc

    return provider
