import unicodedata

from scenevoice.synth.is_text_blank import is_text_blank
from scenevoice.synth.voices import VOICES
from scenevoice.validation import Violation

_RULE = "synth-option"


_VOICE_ERROR = "voice must be one of the 30 prebuilt Gemini voices (see docs/cli.md)"


def _has_control_char(text: str) -> bool:
    return any(
        ord(c) < 0x20 or ord(c) == 0x7F or unicodedata.category(c).startswith("C")
        for c in text
    )


def check_voice(
    voice: str, voices: tuple[str, ...] | None = VOICES, error: str = _VOICE_ERROR
) -> Violation | None:
    """Accept a listed voice name (case-sensitive), or with `voices=None` any non-blank encodable ID without control chars."""
    if voices is not None:
        if voice in voices:
            return None
        return Violation(_RULE, error)
    if is_text_blank(voice):
        return Violation(_RULE, "voice must not be blank")
    try:
        voice.encode("utf-8")
    except UnicodeEncodeError:
        return Violation(_RULE, "voice cannot be encoded as UTF-8")
    if _has_control_char(voice):
        return Violation(_RULE, "voice must not contain control characters")
    return None
