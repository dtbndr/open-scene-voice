"""Once-per-invocation custom voice resolution with live SHA-256 hashing."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass

from scenevoice.validation import Violation
from scenevoice.voices import (
    InvalidVoiceSlugError,
    VoiceCorruptError,
    VoiceLibraryError,
    get_voice,
    read_wav_file_bytes,
    validate_slug,
    voice_wav_path,
)

CUSTOM_VOICE_PREFIX = "custom:"
STATIC_CLONING_MODELS: frozenset[str] = frozenset({"local-pocket"})
DYNAMIC_CLONING_MODELS: frozenset[str] = frozenset({"local-custom"})
OPTIONAL_CLONING_MODELS: frozenset[str] = frozenset({"local-http"})


@dataclass(frozen=True)
class ResolvedCustomVoice:
    """Custom voice reference resolved once per synth/speak invocation with a live SHA-256."""

    slug: str
    wav_bytes: bytes
    sha256: str
    transcript: str | None


def check_custom_voice_syntax(
    model: str,
    voice: str,
    *,
    supports_cloning: bool | None = None,
) -> Violation | None:
    """Validate `custom:<slug>` syntax and model compatibility offline (or with known `supports_cloning`)."""
    is_custom = voice.startswith(CUSTOM_VOICE_PREFIX)
    if supports_cloning is not None:
        cloning: bool | None = supports_cloning
    elif model in STATIC_CLONING_MODELS:
        cloning = True
    elif model in DYNAMIC_CLONING_MODELS or model in OPTIONAL_CLONING_MODELS:
        cloning = None
    else:
        cloning = False

    if cloning is True and not is_custom:
        return Violation("synth-option", f"voice must be a custom voice (custom:<slug>) for {model}")
    if cloning is False and is_custom:
        return Violation("synth-option", f"custom voices (custom:<slug>) are not supported with {model}")
    if is_custom:
        slug = voice.removeprefix(CUSTOM_VOICE_PREFIX)
        try:
            validate_slug(slug)
        except InvalidVoiceSlugError as exc:
            return Violation("synth-option", str(exc))
    return None


def resolve_custom_voice(
    voice: str,
    env: Mapping[str, str] | None = None,
) -> ResolvedCustomVoice:
    """Resolve `custom:<slug>` from the Voice Library and compute a live SHA-256 of `reference.wav`."""
    if not voice.startswith(CUSTOM_VOICE_PREFIX):
        raise VoiceLibraryError(f"expected custom voice starting with {CUSTOM_VOICE_PREFIX!r}, got {voice!r}")
    slug = voice.removeprefix(CUSTOM_VOICE_PREFIX)
    validate_slug(slug)
    record = get_voice(slug, env=env)
    wav_path = voice_wav_path(slug, env=env)
    wav_bytes = read_wav_file_bytes(
        wav_path,
        label=f"reference.wav for voice {slug!r}",
        error_cls=VoiceCorruptError,
    )
    live_sha256 = hashlib.sha256(wav_bytes).hexdigest()
    return ResolvedCustomVoice(
        slug=slug,
        wav_bytes=wav_bytes,
        sha256=live_sha256,
        transcript=record.transcript,
    )
