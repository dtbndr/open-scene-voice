"""Hardened HTTPS POST transport for ElevenLabs TTS."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from scenevoice.synth.hosted_post import (
    HOSTED_MAX_RESPONSE_BYTES,
    _default_open,
    hosted_post_with,
)


def _elevenlabs_post_with(
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
    *,
    opener: Callable[..., Any] = _default_open,
    max_bytes: int = HOSTED_MAX_RESPONSE_BYTES,
    extra_secrets: tuple[str, ...] = (),
) -> bytes:
    _, data = hosted_post_with(
        url,
        headers,
        body,
        timeout,
        label="ElevenLabs",
        provider_kind="tts",
        opener=opener,
        max_bytes=max_bytes,
        extra_secrets=extra_secrets,
    )
    return data


def elevenlabs_post(
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
    *,
    extra_secrets: tuple[str, ...] = (),
) -> bytes:
    """POST body to url for ElevenLabs; rejects 3xx, enforces 64 MiB cap, accepts HTTP 200."""
    return _elevenlabs_post_with(
        url, headers, body, timeout, extra_secrets=extra_secrets
    )
