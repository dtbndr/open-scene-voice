"""Directory resolution, slug validation, and path safety for the Voice Library."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path

from scenevoice.keys.key_file_path import key_file_path
from scenevoice.voices.schema import (
    InvalidVoiceSlugError,
    VoiceCorruptError,
    VoiceLibraryError,
    VoiceNotFoundError,
)

_VOICES_DIR_ENV = "SCENEVOICE_VOICES_DIR"
_KEYS_FILE_ENV = "SCENEVOICE_KEYS_FILE"
_SLUG_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?", re.ASCII)

REFERENCE_WAV_NAME = "reference.wav"
VOICE_JSON_NAME = "voice.json"


def voices_dir(
    env: Mapping[str, str] | None = None,
    *,
    home: Path | None = None,
) -> Path:
    """Resolve `SCENEVOICE_VOICES_DIR`, else sibling `voices` beside default `keys.env`."""
    environ = os.environ if env is None else env
    override = environ.get(_VOICES_DIR_ENV, "")
    if override.strip():
        return Path(override)
    without_keys = {k: v for k, v in environ.items() if k != _KEYS_FILE_ENV}
    return key_file_path(without_keys, home=home).with_name("voices")


def validate_slug(slug: str) -> str:
    """Validate slug against `^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?$` (ASCII fullmatch)."""
    if not isinstance(slug, str) or _SLUG_RE.fullmatch(slug) is None:
        raise InvalidVoiceSlugError(
            f"invalid voice slug {slug!r}: must be 1-64 lowercase ASCII letters, digits, or internal hyphens"
        )
    return slug


def check_root_dir(root: Path, *, must_exist: bool) -> bool:
    """Verify `root` is a real directory (not a symlink). Returns False if absent and not must_exist."""
    try:
        st = os.lstat(root)
    except FileNotFoundError as exc:
        if must_exist:
            raise VoiceNotFoundError(f"voice library directory does not exist: {root}") from exc
        return False
    except OSError as exc:
        raise VoiceCorruptError(f"cannot inspect voice library directory {root}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise VoiceCorruptError(f"voice library directory must not be a symlink: {root}")
    if not stat.S_ISDIR(st.st_mode):
        raise VoiceCorruptError(f"voice library path is not a directory: {root}")
    return True


def require_regular_file(
    path: Path,
    *,
    label: str,
    error_cls: type[VoiceLibraryError] = VoiceCorruptError,
) -> os.stat_result:
    """Verify `path` exists and is a regular non-symlink file via lstat."""
    try:
        st = os.lstat(path)
    except FileNotFoundError as exc:
        raise error_cls(f"{label} is missing: {path}") from exc
    except OSError as exc:
        raise error_cls(f"cannot inspect {label} {path}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise error_cls(f"{label} must not be a symlink: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise error_cls(f"{label} must be a regular file: {path}")
    return st


def require_safe_voice_dir(root: Path, slug: str) -> Path:
    """Verify `<root>/<slug>` exists, is a real non-symlink directory, and stays inside `root`."""
    validate_slug(slug)
    check_root_dir(root, must_exist=True)
    entry = root / slug
    try:
        st = os.lstat(entry)
    except FileNotFoundError as exc:
        raise VoiceNotFoundError(f"voice {slug!r} not found") from exc
    except OSError as exc:
        raise VoiceCorruptError(f"cannot inspect voice directory {entry}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise VoiceCorruptError(f"voice directory must not be a symlink: {entry}")
    if not stat.S_ISDIR(st.st_mode):
        raise VoiceCorruptError(f"voice entry is not a directory: {entry}")
    root_resolved = root.resolve()
    entry_resolved = entry.resolve()
    if entry_resolved.parent != root_resolved or entry_resolved == root_resolved:
        raise VoiceCorruptError(f"voice directory escapes library root: {entry}")
    return entry


def voice_wav_path(
    slug: str,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Return the validated path to a stored voice's normalized reference.wav."""
    validate_slug(slug)
    entry = require_safe_voice_dir(voices_dir(env), slug)
    wav = entry / REFERENCE_WAV_NAME
    require_regular_file(wav, label=REFERENCE_WAV_NAME)
    if wav.resolve().parent != entry.resolve():
        raise VoiceCorruptError(f"reference.wav escapes voice directory: {wav}")
    return wav
