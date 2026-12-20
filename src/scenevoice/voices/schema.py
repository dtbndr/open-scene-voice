"""Schema, record model, and domain errors for the per-user Voice Library."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast

VoiceSource = Literal["upload", "record", "design"]
VALID_SOURCES: frozenset[str] = frozenset({"upload", "record", "design"})

_SHA256_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
_ELEVENLABS_KEYS = frozenset({"voice_id", "ref_sha256"})
_REQUIRED_KEYS = frozenset(
    {
        "slug",
        "name",
        "source",
        "created_at",
        "duration_s",
        "sha256",
        "transcript",
        "design_prompt",
        "elevenlabs",
    }
)


class VoiceLibraryError(Exception):
    """Base domain error for Voice Library operations."""


class InvalidVoiceSlugError(VoiceLibraryError):
    """Raised when a voice slug violates the slug grammar."""


class VoiceNotFoundError(VoiceLibraryError):
    """Raised when a requested voice slug does not exist."""


class VoiceAlreadyExistsError(VoiceLibraryError):
    """Raised when adding a duplicate slug without force=True."""


class VoiceAudioError(VoiceLibraryError):
    """Raised when reference WAV input or normalized output fails validation."""


class VoiceCorruptError(VoiceLibraryError):
    """Raised when a stored voice entry is corrupt, incomplete, or unsafe."""


@dataclass(frozen=True)
class ElevenLabsVoiceLink:
    """Link metadata tying a local voice library entry to an ElevenLabs voice ID."""

    voice_id: str
    ref_sha256: str


@dataclass(frozen=True)
class VoiceRecord:
    """Metadata for a stored voice reference."""

    slug: str
    name: str
    source: VoiceSource
    created_at: str
    duration_s: float
    sha256: str
    transcript: str | None = None
    design_prompt: str | None = None
    elevenlabs: ElevenLabsVoiceLink | None = None


def _validate_elevenlabs_fields(
    voice_id: object,
    ref_sha256: object,
    *,
    error_cls: type[VoiceLibraryError],
    context: str,
) -> ElevenLabsVoiceLink:
    if not isinstance(voice_id, str) or not voice_id.strip() or not voice_id.isprintable():
        raise error_cls(f"{context} has invalid elevenlabs.voice_id")
    if not isinstance(ref_sha256, str) or _SHA256_RE.fullmatch(ref_sha256) is None:
        raise error_cls(f"{context} has invalid elevenlabs.ref_sha256")
    return ElevenLabsVoiceLink(voice_id=voice_id, ref_sha256=ref_sha256)


def validate_elevenlabs_link(
    link: object,
    *,
    error_cls: type[VoiceLibraryError] = VoiceLibraryError,
) -> ElevenLabsVoiceLink:
    """Validate an ElevenLabsVoiceLink instance before persisting to voice.json."""
    if not isinstance(link, ElevenLabsVoiceLink):
        raise error_cls("elevenlabs link must be an ElevenLabsVoiceLink")
    return _validate_elevenlabs_fields(
        link.voice_id,
        link.ref_sha256,
        error_cls=error_cls,
        context="elevenlabs link",
    )


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def record_to_dict(record: VoiceRecord) -> dict[str, object]:
    """Serialize a VoiceRecord to a JSON-compatible dictionary."""
    elevenlabs_dict: dict[str, str] | None = (
        None
        if record.elevenlabs is None
        else {
            "voice_id": record.elevenlabs.voice_id,
            "ref_sha256": record.elevenlabs.ref_sha256,
        }
    )
    return {
        "slug": record.slug,
        "name": record.name,
        "source": record.source,
        "created_at": record.created_at,
        "duration_s": record.duration_s,
        "sha256": record.sha256,
        "transcript": record.transcript,
        "design_prompt": record.design_prompt,
        "elevenlabs": elevenlabs_dict,
    }


def record_from_dict(data: object, *, expected_slug: str) -> VoiceRecord:
    """Validate and deserialize a voice.json object into a VoiceRecord."""
    if not isinstance(data, dict):
        raise VoiceCorruptError(f"voice.json for {expected_slug!r} must be a JSON object")
    missing = _REQUIRED_KEYS - set(data.keys())
    if missing:
        raise VoiceCorruptError(
            f"voice.json for {expected_slug!r} missing required fields: {sorted(missing)}"
        )

    slug = data["slug"]
    if not isinstance(slug, str) or slug != expected_slug:
        raise VoiceCorruptError(
            f"voice.json slug {slug!r} does not match directory {expected_slug!r}"
        )

    name = data["name"]
    if not isinstance(name, str) or not name.strip():
        raise VoiceCorruptError(f"voice.json for {expected_slug!r} has invalid name")

    source = data["source"]
    if not isinstance(source, str) or source not in VALID_SOURCES:
        raise VoiceCorruptError(f"voice.json for {expected_slug!r} has invalid source: {source!r}")

    created_at = data["created_at"]
    if not isinstance(created_at, str) or not created_at.strip():
        raise VoiceCorruptError(f"voice.json for {expected_slug!r} has invalid created_at")
    try:
        parsed_dt = datetime.fromisoformat(created_at)
    except ValueError as exc:
        raise VoiceCorruptError(
            f"voice.json for {expected_slug!r} has non-ISO created_at: {created_at!r}"
        ) from exc
    if parsed_dt.tzinfo is None:
        raise VoiceCorruptError(
            f"voice.json for {expected_slug!r} created_at must include UTC timezone"
        )

    duration_raw = data["duration_s"]
    if isinstance(duration_raw, bool) or not isinstance(duration_raw, (int, float)):
        raise VoiceCorruptError(f"voice.json for {expected_slug!r} has invalid duration_s")
    duration_s = float(duration_raw)
    if not math.isfinite(duration_s) or duration_s < 1.5 or duration_s > 30.0:
        raise VoiceCorruptError(
            f"voice.json for {expected_slug!r} duration_s out of range: {duration_s}"
        )

    sha256 = data["sha256"]
    if not isinstance(sha256, str) or _SHA256_RE.fullmatch(sha256) is None:
        raise VoiceCorruptError(f"voice.json for {expected_slug!r} has invalid sha256")

    transcript = data["transcript"]
    if transcript is not None and not isinstance(transcript, str):
        raise VoiceCorruptError(f"voice.json for {expected_slug!r} has invalid transcript")

    design_prompt = data["design_prompt"]
    if design_prompt is not None and not isinstance(design_prompt, str):
        raise VoiceCorruptError(f"voice.json for {expected_slug!r} has invalid design_prompt")

    el_raw = data["elevenlabs"]
    elevenlabs: ElevenLabsVoiceLink | None
    if el_raw is None:
        elevenlabs = None
    else:
        if not isinstance(el_raw, dict):
            raise VoiceCorruptError(f"voice.json for {expected_slug!r} elevenlabs must be an object or null")
        if set(el_raw.keys()) != _ELEVENLABS_KEYS:
            raise VoiceCorruptError(
                f"voice.json for {expected_slug!r} elevenlabs must have exact keys {sorted(_ELEVENLABS_KEYS)}"
            )
        elevenlabs = _validate_elevenlabs_fields(
            el_raw["voice_id"],
            el_raw["ref_sha256"],
            error_cls=VoiceCorruptError,
            context=f"voice.json for {expected_slug!r}",
        )

    return VoiceRecord(
        slug=slug,
        name=name,
        source=cast(VoiceSource, source),
        created_at=created_at,
        duration_s=duration_s,
        sha256=sha256,
        transcript=transcript,
        design_prompt=design_prompt,
        elevenlabs=elevenlabs,
    )
