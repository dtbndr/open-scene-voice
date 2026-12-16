"""Transport-agnostic per-user Voice Library."""

from scenevoice.voices.normalize import (
    NormalizedWav,
    normalize_wav_bytes,
    normalize_wav_file,
    read_wav_file_bytes,
    verify_normalized_wav_bytes,
)
from scenevoice.voices.paths import validate_slug, voice_wav_path, voices_dir
from scenevoice.voices.schema import (
    VALID_SOURCES,
    InvalidVoiceSlugError,
    VoiceAlreadyExistsError,
    VoiceAudioError,
    VoiceCorruptError,
    VoiceLibraryError,
    VoiceNotFoundError,
    VoiceRecord,
    VoiceSource,
)
from scenevoice.voices.store import (
    add_normalized_voice_bytes,
    add_voice,
    add_voice_bytes,
    check_add_voice_target,
    get_voice,
    list_voices,
    remove_voice,
)

__all__ = [
    "InvalidVoiceSlugError",
    "NormalizedWav",
    "VALID_SOURCES",
    "VoiceAlreadyExistsError",
    "VoiceAudioError",
    "VoiceCorruptError",
    "VoiceLibraryError",
    "VoiceNotFoundError",
    "VoiceRecord",
    "VoiceSource",
    "add_normalized_voice_bytes",
    "add_voice",
    "add_voice_bytes",
    "check_add_voice_target",
    "get_voice",
    "list_voices",
    "normalize_wav_bytes",
    "normalize_wav_file",
    "read_wav_file_bytes",
    "remove_voice",
    "validate_slug",
    "verify_normalized_wav_bytes",
    "voice_wav_path",
    "voices_dir",
]
