"""OpenRouter TTS provider: HTTPS POST to /api/v1/audio/speech, hardened transport, PCM -> 24 kHz mono WAV."""

from __future__ import annotations

import base64
import json
import math
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from scenevoice.progress import failure_kind
from scenevoice.synth.hosted_post import (
    HOSTED_MAX_RESPONSE_BYTES,
    HostedPost,
    _default_open,
    hosted_post_with,
)
from scenevoice.synth.hosted_post import _NoRedirectHandler as _NoRedirectHandler
from scenevoice.synth.one_line import one_line
from scenevoice.synth.openrouter_alignment import (
    is_json_content_type,
    parse_openrouter_json_audio,
)
from scenevoice.synth.pcm_to_wav import pcm_to_wav
from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.synth.redact_secret import redact_secret
from scenevoice.synth.resolved_custom_voice import ResolvedCustomVoice
from scenevoice.synth.validate_audio import validate_audio
from scenevoice.validation import Violation

OPENROUTER_SPEECH_URL = "https://openrouter.ai/api/v1/audio/speech"
OPENROUTER_MAX_RESPONSE_BYTES = HOSTED_MAX_RESPONSE_BYTES
OPENROUTER_MIN_SAMPLE_RATE = 8000
OPENROUTER_MAX_SAMPLE_RATE = 192000
OPENROUTER_MAX_OUTPUT_FRAMES = 43_200_000
OPENROUTER_MAX_REF_WAV_BYTES = 15 * 1024 * 1024
OPENROUTER_MAX_REF_DATA_URI_CHARS = 20 * 1024 * 1024
OPENROUTER_MAX_REF_TEXT_CHARS = 10_000

_WAV_DATA_URI_PREFIX = "data:audio/wav;base64,"
_TARGET_RATE = 24000
_TIMEOUT_SECONDS = 180.0
_TIMESTAMP_FALLBACK_STATUSES = frozenset({400, 404, 422})
_DIGITS_RE = re.compile(r"[0-9]+")

OpenRouterPost = HostedPost


def validate_openrouter_custom_voice(
    custom_voice: ResolvedCustomVoice,
) -> Violation | None:
    """Validate OpenRouter custom voice reference audio and transcript caps offline."""
    wav_len = len(custom_voice.wav_bytes)
    if wav_len == 0:
        return Violation("synth-option", "OpenRouter custom voice reference audio must not be empty")
    if wav_len > OPENROUTER_MAX_REF_WAV_BYTES:
        return Violation(
            "synth-option",
            f"OpenRouter custom voice reference audio exceeds 15 MiB ({wav_len} bytes)",
        )
    data_uri_len = len(_WAV_DATA_URI_PREFIX) + ((wav_len + 2) // 3) * 4
    if data_uri_len > OPENROUTER_MAX_REF_DATA_URI_CHARS:
        return Violation(
            "synth-option",
            f"OpenRouter custom voice reference audio data URI exceeds 20 MiB ({data_uri_len} chars)",
        )
    if custom_voice.transcript is not None:
        stripped_len = len(custom_voice.transcript.strip())
        if stripped_len > OPENROUTER_MAX_REF_TEXT_CHARS:
            return Violation(
                "synth-option",
                f"OpenRouter custom voice transcript exceeds {OPENROUTER_MAX_REF_TEXT_CHARS} characters ({stripped_len} characters)",
            )
    return None


def _encode_openrouter_input_references(
    custom_voice: ResolvedCustomVoice,
) -> list[dict[str, Any]]:
    """Validate and base64-encode a ResolvedCustomVoice into OpenRouter input_references."""
    violation = validate_openrouter_custom_voice(custom_voice)
    if violation is not None:
        raise ProviderError(violation.message, kind="invalid_input")
    encoded = base64.b64encode(custom_voice.wav_bytes).decode("ascii")
    refs: list[dict[str, Any]] = [
        {
            "type": "input_audio",
            "input_audio": {
                "data": f"{_WAV_DATA_URI_PREFIX}{encoded}",
                "format": "wav",
            },
        }
    ]
    if custom_voice.transcript is not None:
        stripped = custom_voice.transcript.strip()
        if stripped:
            refs.append({"type": "text", "text": stripped})
    return refs


def _validate_input_references(input_references: list[dict[str, Any]]) -> None:
    """Defense-in-depth cap checks on pre-encoded OpenRouter input_references without re-encoding."""
    if not input_references:
        raise ProviderError("OpenRouter input_references must not be empty", kind="invalid_input")
    for entry in input_references:
        if not isinstance(entry, dict):
            raise ProviderError("OpenRouter input_references entries must be objects", kind="invalid_input")
        entry_type = entry.get("type")
        if entry_type == "input_audio":
            audio_obj = entry.get("input_audio")
            data = audio_obj.get("data") if isinstance(audio_obj, dict) else None
            if not isinstance(data, str) or not data or data == _WAV_DATA_URI_PREFIX:
                raise ProviderError(
                    "OpenRouter custom voice reference audio must not be empty",
                    kind="invalid_input",
                )
            if len(data) > OPENROUTER_MAX_REF_DATA_URI_CHARS:
                raise ProviderError(
                    f"OpenRouter custom voice reference audio data URI exceeds 20 MiB ({len(data)} chars)",
                    kind="invalid_input",
                )
        elif entry_type == "text":
            text = entry.get("text")
            if not isinstance(text, str):
                raise ProviderError("OpenRouter input_references text must be a string", kind="invalid_input")
            stripped_len = len(text.strip())
            if stripped_len > OPENROUTER_MAX_REF_TEXT_CHARS:
                raise ProviderError(
                    f"OpenRouter custom voice transcript exceeds {OPENROUTER_MAX_REF_TEXT_CHARS} characters ({stripped_len} characters)",
                    kind="invalid_input",
                )


def build_openrouter_request(
    api_key: str,
    model: str,
    request: ProviderRequest,
    *,
    custom_voice: ResolvedCustomVoice | None = None,
    input_references: list[dict[str, Any]] | None = None,
) -> tuple[str, dict[str, str], bytes]:
    """Build URL, headers, and UTF-8 JSON body for OpenRouter /api/v1/audio/speech."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "input": request.body,
        "response_format": "pcm",
    }
    if input_references is not None:
        _validate_input_references(input_references)
        payload["input_references"] = input_references
    elif custom_voice is not None:
        payload["input_references"] = _encode_openrouter_input_references(custom_voice)
    else:
        payload["voice"] = request.voice
    if request.instruction is not None:
        payload["instructions"] = request.instruction
    if request.want_timestamps:
        payload["timestamp_granularities"] = ["word"]
    return OPENROUTER_SPEECH_URL, headers, json.dumps(payload).encode("utf-8")


def _openrouter_post_with(
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout: float,
    *,
    opener: Callable[..., Any] = _default_open,
    max_bytes: int = OPENROUTER_MAX_RESPONSE_BYTES,
    extra_secrets: tuple[str, ...] = (),
) -> tuple[str, bytes]:
    return hosted_post_with(
        url,
        headers,
        body,
        timeout,
        label="OpenRouter",
        provider_kind="openrouter",
        opener=opener,
        max_bytes=max_bytes,
        extra_secrets=extra_secrets,
    )


def openrouter_post(
    url: str, headers: dict[str, str], body: bytes, timeout: float
) -> tuple[str, bytes]:
    """POST JSON to OpenRouter speech endpoint; rejects 3xx, enforces 64 MiB cap, returns (Content-Type, bytes)."""
    return _openrouter_post_with(url, headers, body, timeout)


def _parse_pcm_content_type(content_type: str | None) -> tuple[int, int]:
    """Validate audio/pcm Content-Type and parse optional rate & channels parameters."""
    if not isinstance(content_type, str) or not content_type.strip():
        raise ProviderError(
            "OpenRouter response missing Content-Type header",
            kind=failure_kind("openrouter", None, transport=False),
        )
    parts = [part.strip() for part in content_type.split(";")]
    media_type = parts[0].lower()
    if media_type != "audio/pcm":
        raise ProviderError(
            f"OpenRouter response media type must be audio/pcm (got {one_line(media_type)[:40]})",
            kind=failure_kind("openrouter", None, transport=False),
        )
    rate = _TARGET_RATE
    channels = 1
    for param in parts[1:]:
        if not param:
            continue
        key, sep, raw_val = param.partition("=")
        if not sep:
            continue
        name = key.strip().lower()
        val = raw_val.strip().strip('"')
        if name == "rate":
            if _DIGITS_RE.fullmatch(val) is None:
                raise ProviderError(
                    f"OpenRouter response has invalid PCM rate: {one_line(val)[:20]}",
                    kind=failure_kind("openrouter", None, transport=False),
                )
            rate = int(val)
            if not (OPENROUTER_MIN_SAMPLE_RATE <= rate <= OPENROUTER_MAX_SAMPLE_RATE):
                raise ProviderError(
                    f"OpenRouter response PCM rate out of range: {rate}",
                    kind=failure_kind("openrouter", None, transport=False),
                )
        elif name == "channels":
            if _DIGITS_RE.fullmatch(val) is None:
                raise ProviderError(
                    f"OpenRouter response has invalid PCM channels: {one_line(val)[:20]}",
                    kind=failure_kind("openrouter", None, transport=False),
                )
            channels = int(val)
            if channels not in (1, 2):
                raise ProviderError(
                    f"OpenRouter response PCM channels must be 1 or 2 (got {channels})",
                    kind=failure_kind("openrouter", None, transport=False),
                )
    return rate, channels


def _pcm_to_validated_wav(content_type: str | None, pcm: bytes) -> bytes:
    """Validate audio/pcm header and PCM bytes, convert to 24 kHz mono 16-bit WAV, and validate WAV."""
    rate, channels = _parse_pcm_content_type(content_type)
    if not pcm:
        raise ProviderError(
            "OpenRouter response audio is empty",
            kind=failure_kind("openrouter", None, transport=False),
        )
    frame_bytes = 2 * channels
    if len(pcm) % frame_bytes != 0:
        raise ProviderError(
            "OpenRouter response PCM byte length is not aligned to sample frame size",
            kind=failure_kind("openrouter", None, transport=False),
        )
    input_frames = len(pcm) // frame_bytes
    projected_frames = math.ceil(input_frames * _TARGET_RATE / rate)
    if projected_frames > OPENROUTER_MAX_OUTPUT_FRAMES:
        raise ProviderError(
            f"OpenRouter response exceeds maximum output frame limit ({OPENROUTER_MAX_OUTPUT_FRAMES})",
            kind=failure_kind("openrouter", None, transport=False),
        )
    if rate == _TARGET_RATE and channels == 1:
        wav = pcm_to_wav(pcm, sample_rate=_TARGET_RATE)
    else:
        import numpy as np
        from scipy.signal import resample_poly

        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / np.float32(32768.0)
        if channels == 2:
            samples = samples.reshape(-1, 2).mean(axis=1, dtype=np.float32)
        if rate != _TARGET_RATE:
            divisor = math.gcd(_TARGET_RATE, rate)
            samples = resample_poly(
                samples, _TARGET_RATE // divisor, rate // divisor
            ).astype(np.float32)
        out_pcm = np.rint(np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        wav = pcm_to_wav(out_pcm, sample_rate=_TARGET_RATE)
    bad = validate_audio(ProviderAudio("audio/wav", wav))
    if bad is not None:
        raise ProviderError(
            bad.message,
            kind=failure_kind("openrouter", None, transport=False),
        )
    return wav


def parse_openrouter_response(
    content_type: str | None,
    raw: bytes,
    *,
    want_timestamps: bool = False,
    text: str | None = None,
) -> ProviderAudio:
    """Validate OpenRouter audio/pcm or JSON-with-words response into 24 kHz mono 16-bit WAV."""
    if want_timestamps and is_json_content_type(content_type):
        return parse_openrouter_json_audio(
            raw, text, _pcm_to_validated_wav, target_rate=_TARGET_RATE
        )
    return ProviderAudio("audio/wav", _pcm_to_validated_wav(content_type, raw))


def make_openrouter_provider(
    env: dict[str, str],
    model: str,
    post: OpenRouterPost = openrouter_post,
    *,
    custom_voice: ResolvedCustomVoice | None = None,
) -> Provider:
    """Create an OpenRouter TTS provider for `model` using `OPENROUTER_API_KEY`."""
    raw_key = env["OPENROUTER_API_KEY"]
    key = raw_key.strip()
    pre_encoded_refs = (
        _encode_openrouter_input_references(custom_voice)
        if custom_voice is not None
        else None
    )
    timestamps_disabled = False

    def _call(req: ProviderRequest) -> tuple[str, bytes]:
        url, headers, payload = build_openrouter_request(
            key, model, req, input_references=pre_encoded_refs
        )
        if post is openrouter_post:
            return _openrouter_post_with(
                url, headers, payload, _TIMEOUT_SECONDS, extra_secrets=(raw_key,)
            )
        return post(url, headers, payload, _TIMEOUT_SECONDS)

    def provider(request: ProviderRequest) -> ProviderAudio:
        nonlocal timestamps_disabled
        effective_want_timestamps = request.want_timestamps and not timestamps_disabled
        effective_request = (
            replace(request, want_timestamps=False)
            if request.want_timestamps and timestamps_disabled
            else request
        )
        try:
            try:
                content_type, raw = _call(effective_request)
            except ProviderError as exc:
                if (
                    effective_want_timestamps
                    and exc.status in _TIMESTAMP_FALLBACK_STATUSES
                    and not exc.transport
                ):
                    retry_request = replace(effective_request, want_timestamps=False)
                    content_type, raw = _call(retry_request)
                    timestamps_disabled = True
                    effective_want_timestamps = False
                else:
                    raise
            return parse_openrouter_response(
                content_type,
                raw,
                want_timestamps=effective_want_timestamps,
                text=request.body,
            )
        except ProviderError as exc:
            kind = exc.kind or failure_kind(
                "openrouter", exc.status, transport=exc.transport
            )
            raise ProviderError(
                redact_secret(str(exc), raw_key),
                status=exc.status,
                transport=exc.transport,
                kind=kind,
            ) from exc
        except Exception as exc:
            message = f"OpenRouter request failed: {type(exc).__name__}"
            raise ProviderError(
                redact_secret(message, raw_key),
                kind=failure_kind("openrouter", None, transport=False),
            ) from exc

    return provider
