"""ElevenLabs hosted Voice Design and Instant Voice Cloning API client.

Uses `hosted_request_with` for hardened HTTPS POST/DELETE with 3xx rejection,
64 MiB response cap, structured error-code extraction, and raw/stripped key redaction.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from scenevoice.progress import failure_kind
from scenevoice.synth.hosted_post import hosted_request_with
from scenevoice.synth.pcm_to_wav import pcm_to_wav
from scenevoice.synth.provider import ProviderError
from scenevoice.synth.redact_secret import redact_secret
from scenevoice.voices.normalize import normalize_wav_bytes
from scenevoice.voices.schema import VoiceAudioError

ELEVENLABS_API_BASE = "https://api.elevenlabs.io"
ELEVENLABS_DESIGN_URL = f"{ELEVENLABS_API_BASE}/v1/text-to-voice/design?output_format=pcm_24000"
ELEVENLABS_CREATE_DESIGNED_URL = f"{ELEVENLABS_API_BASE}/v1/text-to-voice"
ELEVENLABS_IVC_ADD_URL = f"{ELEVENLABS_API_BASE}/v1/voices/add"
ELEVENLABS_VOICES_URL = f"{ELEVENLABS_API_BASE}/v1/voices"

DEFAULT_DESIGN_MODEL_ID = "eleven_multilingual_ttv_v2"
VOICE_DESCRIPTION_MIN_CHARS = 20
VOICE_DESCRIPTION_MAX_CHARS = 1000
DESIGN_TEXT_MIN_CHARS = 100
DESIGN_TEXT_MAX_CHARS = 1000
ELEVENLABS_DESIGN_SAMPLE_RATE = 24000
ELEVENLABS_VOICES_TIMEOUT_SECONDS = 180.0

IVC_FREE_TIER_ERROR_CODE = "can_not_use_instant_voice_cloning"
_IVC_FREE_TIER_STATUSES = frozenset({400, 402, 403, 422})
DESIGN_FREE_TIER_ERROR_CODES = ("feature_unavailable", "feature_not_available")

HostedRequestFn = Callable[..., tuple[str, bytes]]


@dataclass(frozen=True)
class DesignedVoicePreview:
    """One normalized preview returned by ElevenLabs Voice Design."""

    generated_voice_id: str
    wav_bytes: bytes
    duration_s: float
    sha256: str


@dataclass(frozen=True)
class DesignVoiceResult:
    """Parsed previews and resolved sample transcript from ElevenLabs Voice Design."""

    previews: tuple[DesignedVoicePreview, ...]
    transcript: str


@dataclass(frozen=True)
class CreatedDesignedVoice:
    """Saved ElevenLabs voice created from a Voice Design preview."""

    voice_id: str


@dataclass(frozen=True)
class UploadedIvcVoice:
    """Uploaded ElevenLabs Instant Voice Clone response."""

    voice_id: str
    requires_verification: bool


def _require_api_key(api_key: str) -> tuple[str, str]:
    if not isinstance(api_key, str) or not api_key.strip():
        raise ProviderError("ELEVENLABS_API_KEY must not be blank", kind="bad_key")
    return api_key, api_key.strip()


def _require_printable_str(
    value: object,
    *,
    field: str,
    min_len: int = 1,
    max_len: int | None = None,
    kind: str = "invalid_input",
) -> str:
    if not isinstance(value, str) or not value.isprintable():
        raise ProviderError(f"ElevenLabs {field} must be a printable string", kind=kind)
    stripped = value.strip()
    if len(stripped) < min_len:
        if min_len == 1:
            raise ProviderError(f"ElevenLabs {field} must not be blank", kind=kind)
        raise ProviderError(
            f"ElevenLabs {field} must be at least {min_len} characters (got {len(stripped)})",
            kind=kind,
        )
    if max_len is not None and len(stripped) > max_len:
        raise ProviderError(
            f"ElevenLabs {field} must be at most {max_len} characters (got {len(stripped)})",
            kind=kind,
        )
    return stripped


def _parse_json_object(raw: bytes, *, context: str) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProviderError(
            f"ElevenLabs {context} response is not valid UTF-8",
            kind=failure_kind("tts", None, transport=False),
        ) from exc
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise ProviderError(
            f"ElevenLabs {context} response is not valid JSON",
            kind=failure_kind("tts", None, transport=False),
        ) from exc
    if not isinstance(doc, dict):
        raise ProviderError(
            f"ElevenLabs {context} response must be a JSON object",
            kind=failure_kind("tts", None, transport=False),
        )
    return doc


def _maybe_design_free_tier_error(exc: ProviderError, raw_key: str) -> ProviderError | None:
    """Map ElevenLabs Voice Design HTTP 403 paid-plan refusal to invalid_input (never bad_key)."""
    if exc.status != 403:
        return None
    matched_code: str | None = None
    if exc.error_code in DESIGN_FREE_TIER_ERROR_CODES:
        matched_code = exc.error_code
    else:
        text = str(exc)
        for code in DESIGN_FREE_TIER_ERROR_CODES:
            if code in text:
                matched_code = code
                break
    if matched_code is None:
        return None
    return ProviderError(
        redact_secret(
            "ElevenLabs Voice Design requires a paid ElevenLabs plan "
            f"({matched_code}): Creating a voice through the API is only available on a paid plan.",
            raw_key,
        ),
        status=403,
        transport=False,
        kind="invalid_input",
        error_code=matched_code,
    )


def _call_elevenlabs_voices(
    *,
    raw_key: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout: float,
    method: str,
    request_fn: HostedRequestFn,
) -> tuple[str, bytes]:
    try:
        return request_fn(
            url,
            headers,
            body,
            timeout,
            method=method,
            label="ElevenLabs",
            provider_kind="tts",
            extra_secrets=(raw_key,),
        )
    except ProviderError as exc:
        kind = exc.kind or failure_kind("tts", exc.status, transport=exc.transport)
        raise ProviderError(
            redact_secret(str(exc), raw_key),
            status=exc.status,
            transport=exc.transport,
            kind=kind,
            error_code=exc.error_code,
        ) from exc
    except Exception as exc:
        message = f"ElevenLabs request failed: {type(exc).__name__}"
        raise ProviderError(
            redact_secret(message, raw_key),
            kind=failure_kind("tts", None, transport=False),
        ) from exc


def _build_ivc_multipart(
    *,
    name: str,
    wav_bytes: bytes,
    description: str | None,
    remove_background_noise: bool,
) -> tuple[str, bytes]:
    boundary = f"----SceneVoiceBoundary{uuid.uuid4().hex}"
    crlf = b"\r\n"
    b_boundary = boundary.encode("ascii")
    parts: list[bytes] = []

    def add_field(field_name: str, field_value: str) -> None:
        parts.append(
            b"--"
            + b_boundary
            + crlf
            + f'Content-Disposition: form-data; name="{field_name}"'.encode()
            + crlf
            + crlf
            + field_value.encode("utf-8")
            + crlf
        )

    add_field("name", name)
    add_field("remove_background_noise", "true" if remove_background_noise else "false")
    if description is not None:
        add_field("description", description)

    parts.append(
        b"--"
        + b_boundary
        + crlf
        + b'Content-Disposition: form-data; name="files"; filename="reference.wav"'
        + crlf
        + b"Content-Type: audio/wav"
        + crlf
        + crlf
        + wav_bytes
        + crlf
    )
    parts.append(b"--" + b_boundary + b"--" + crlf)
    return f"multipart/form-data; boundary={boundary}", b"".join(parts)


def design_elevenlabs_voice(
    api_key: str,
    voice_description: str,
    *,
    text: str | None = None,
    model_id: str = DEFAULT_DESIGN_MODEL_ID,
    timeout: float = ELEVENLABS_VOICES_TIMEOUT_SECONDS,
    request_fn: HostedRequestFn = hosted_request_with,
) -> DesignVoiceResult:
    """Design voice previews via ElevenLabs POST /v1/text-to-voice/design?output_format=pcm_24000."""
    raw_key, key = _require_api_key(api_key)
    clean_desc = _require_printable_str(
        voice_description,
        field="voice_description",
        min_len=VOICE_DESCRIPTION_MIN_CHARS,
        max_len=VOICE_DESCRIPTION_MAX_CHARS,
    )
    clean_model = _require_printable_str(model_id, field="model_id")
    clean_text = (
        None
        if text is None
        else _require_printable_str(
            text,
            field="text",
            min_len=DESIGN_TEXT_MIN_CHARS,
            max_len=DESIGN_TEXT_MAX_CHARS,
        )
    )

    payload: dict[str, Any] = {
        "voice_description": clean_desc,
        "model_id": clean_model,
    }
    if clean_text is None:
        payload["auto_generate_text"] = True
    else:
        payload["text"] = clean_text

    headers = {"xi-api-key": key, "Content-Type": "application/json"}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        _, raw = _call_elevenlabs_voices(
            raw_key=raw_key,
            url=ELEVENLABS_DESIGN_URL,
            headers=headers,
            body=body,
            timeout=timeout,
            method="POST",
            request_fn=request_fn,
        )
    except ProviderError as exc:
        mapped = _maybe_design_free_tier_error(exc, raw_key)
        if mapped is not None:
            raise mapped from exc
        raise

    doc = _parse_json_object(raw, context="Voice Design")
    raw_previews = doc.get("previews")
    if not isinstance(raw_previews, list) or not raw_previews:
        raise ProviderError(
            "ElevenLabs Voice Design response must contain a non-empty previews list",
            kind=failure_kind("tts", None, transport=False),
        )

    previews: list[DesignedVoicePreview] = []
    for idx, item in enumerate(raw_previews):
        if not isinstance(item, dict):
            raise ProviderError(
                f"ElevenLabs Voice Design preview[{idx}] must be a JSON object",
                kind=failure_kind("tts", None, transport=False),
            )
        gen_id = _require_printable_str(
            item.get("generated_voice_id"),
            field=f"preview[{idx}].generated_voice_id",
            kind=failure_kind("tts", None, transport=False),
        )
        audio_b64 = item.get("audio_base_64")
        if not isinstance(audio_b64, str) or not audio_b64.strip():
            raise ProviderError(
                f"ElevenLabs Voice Design preview[{idx}] missing audio_base_64",
                kind=failure_kind("tts", None, transport=False),
            )
        try:
            pcm = base64.b64decode(audio_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ProviderError(
                f"ElevenLabs Voice Design preview[{idx}] has invalid base64 audio_base_64",
                kind=failure_kind("tts", None, transport=False),
            ) from exc
        if not pcm or len(pcm) % 2 != 0:
            raise ProviderError(
                f"ElevenLabs Voice Design preview[{idx}] PCM16 audio must be non-empty and even-length",
                kind=failure_kind("tts", None, transport=False),
            )
        wav = pcm_to_wav(pcm, sample_rate=ELEVENLABS_DESIGN_SAMPLE_RATE)
        try:
            normalized = normalize_wav_bytes(wav)
        except VoiceAudioError as exc:
            raise ProviderError(
                f"ElevenLabs Voice Design preview[{idx}] audio normalization failed: {exc}",
                kind=failure_kind("tts", None, transport=False),
            ) from exc
        previews.append(
            DesignedVoicePreview(
                generated_voice_id=gen_id,
                wav_bytes=normalized.wav_bytes,
                duration_s=normalized.duration_s,
                sha256=normalized.sha256,
            )
        )

    resp_text = doc.get("text")
    has_resp_text = isinstance(resp_text, str) and bool(resp_text.strip())
    if clean_text is None:
        if not has_resp_text:
            raise ProviderError(
                "ElevenLabs Voice Design response missing auto-generated text",
                kind=failure_kind("tts", None, transport=False),
            )
        assert isinstance(resp_text, str)
        resolved_transcript = resp_text.strip()
    else:
        resolved_transcript = resp_text.strip() if has_resp_text and isinstance(resp_text, str) else clean_text

    return DesignVoiceResult(previews=tuple(previews), transcript=resolved_transcript)


def create_elevenlabs_designed_voice(
    api_key: str,
    *,
    voice_name: str,
    voice_description: str,
    generated_voice_id: str,
    timeout: float = ELEVENLABS_VOICES_TIMEOUT_SECONDS,
    request_fn: HostedRequestFn = hosted_request_with,
) -> CreatedDesignedVoice:
    """Save a designed voice preview via ElevenLabs POST /v1/text-to-voice."""
    raw_key, key = _require_api_key(api_key)
    clean_name = _require_printable_str(voice_name, field="voice_name")
    clean_desc = _require_printable_str(
        voice_description,
        field="voice_description",
        min_len=VOICE_DESCRIPTION_MIN_CHARS,
        max_len=VOICE_DESCRIPTION_MAX_CHARS,
    )
    clean_gen_id = _require_printable_str(generated_voice_id, field="generated_voice_id")

    headers = {"xi-api-key": key, "Content-Type": "application/json"}
    body = json.dumps(
        {
            "voice_name": clean_name,
            "voice_description": clean_desc,
            "generated_voice_id": clean_gen_id,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    try:
        _, raw = _call_elevenlabs_voices(
            raw_key=raw_key,
            url=ELEVENLABS_CREATE_DESIGNED_URL,
            headers=headers,
            body=body,
            timeout=timeout,
            method="POST",
            request_fn=request_fn,
        )
    except ProviderError as exc:
        mapped = _maybe_design_free_tier_error(exc, raw_key)
        if mapped is not None:
            raise mapped from exc
        raise
    doc = _parse_json_object(raw, context="create designed voice")
    voice_id = _require_printable_str(
        doc.get("voice_id"),
        field="voice_id",
        kind=failure_kind("tts", None, transport=False),
    )
    return CreatedDesignedVoice(voice_id=voice_id)


def upload_elevenlabs_ivc(
    api_key: str,
    *,
    name: str,
    wav_bytes: bytes,
    description: str | None = None,
    remove_background_noise: bool = False,
    timeout: float = ELEVENLABS_VOICES_TIMEOUT_SECONDS,
    request_fn: HostedRequestFn = hosted_request_with,
) -> UploadedIvcVoice:
    """Upload a reference WAV for Instant Voice Cloning via ElevenLabs POST /v1/voices/add."""
    raw_key, key = _require_api_key(api_key)
    clean_name = _require_printable_str(name, field="name")
    if not isinstance(wav_bytes, bytes) or not wav_bytes:
        raise ProviderError("ElevenLabs IVC wav_bytes must be non-empty bytes", kind="invalid_input")
    clean_desc: str | None = None
    if description is not None:
        if not isinstance(description, str) or not description.isprintable():
            raise ProviderError("ElevenLabs description must be a printable string", kind="invalid_input")
        stripped_desc = description.strip()
        if stripped_desc:
            clean_desc = stripped_desc

    content_type, body = _build_ivc_multipart(
        name=clean_name,
        wav_bytes=wav_bytes,
        description=clean_desc,
        remove_background_noise=bool(remove_background_noise),
    )
    headers = {"xi-api-key": key, "Content-Type": content_type}
    try:
        _, raw = _call_elevenlabs_voices(
            raw_key=raw_key,
            url=ELEVENLABS_IVC_ADD_URL,
            headers=headers,
            body=body,
            timeout=timeout,
            method="POST",
            request_fn=request_fn,
        )
    except ProviderError as exc:
        if exc.status in _IVC_FREE_TIER_STATUSES and (
            exc.error_code == IVC_FREE_TIER_ERROR_CODE
            or IVC_FREE_TIER_ERROR_CODE in str(exc)
        ):
            raise ProviderError(
                redact_secret(
                    "ElevenLabs Instant Voice Cloning requires a paid ElevenLabs Starter+ plan "
                    f"({IVC_FREE_TIER_ERROR_CODE})",
                    raw_key,
                ),
                status=exc.status,
                transport=False,
                kind="invalid_input",
                error_code=IVC_FREE_TIER_ERROR_CODE,
            ) from exc
        raise

    doc = _parse_json_object(raw, context="IVC upload")
    voice_id = _require_printable_str(
        doc.get("voice_id"),
        field="voice_id",
        kind=failure_kind("tts", None, transport=False),
    )
    raw_verify = doc.get("requires_verification", False)
    if not isinstance(raw_verify, bool):
        raise ProviderError(
            "ElevenLabs IVC response requires_verification must be a boolean",
            kind=failure_kind("tts", None, transport=False),
        )
    return UploadedIvcVoice(voice_id=voice_id, requires_verification=raw_verify)


def delete_elevenlabs_voice(
    api_key: str,
    voice_id: str,
    *,
    timeout: float = ELEVENLABS_VOICES_TIMEOUT_SECONDS,
    request_fn: HostedRequestFn = hosted_request_with,
) -> None:
    """Delete a remote ElevenLabs voice via DELETE /v1/voices/{voice_id}."""
    raw_key, key = _require_api_key(api_key)
    clean_id = _require_printable_str(voice_id, field="voice_id")
    url = f"{ELEVENLABS_VOICES_URL}/{quote(clean_id, safe='')}"
    headers = {"xi-api-key": key}
    _call_elevenlabs_voices(
        raw_key=raw_key,
        url=url,
        headers=headers,
        body=None,
        timeout=timeout,
        method="DELETE",
        request_fn=request_fn,
    )
