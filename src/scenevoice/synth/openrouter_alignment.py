"""OpenRouter JSON response envelope decoding and WordAlignment validation/clamping."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable

from scenevoice.progress import failure_kind
from scenevoice.synth.accept_alignment import _as_time
from scenevoice.synth.alignment import WordAlignment, WordTiming
from scenevoice.synth.is_text_blank import is_text_blank
from scenevoice.synth.provider import ProviderAudio, ProviderError
from scenevoice.synth.read_wav_frames import read_wav_frames
from scenevoice.word_tokens import word_tokens

WORD_ALIGNMENT_KEYS = frozenset({"text", "words"})
WORD_TIMING_KEYS = frozenset({"text", "start", "end"})


def _is_utf8_encodable(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def accept_word_alignment(
    text: object,
    words: object,
    *,
    strict_word_keys: bool = False,
) -> WordAlignment | str:
    """Validate word-level timings against the WordAlignment contract; never raises."""
    if not isinstance(text, str) or is_text_blank(text) or not _is_utf8_encodable(text):
        return "word alignment text must be a non-blank UTF-8 string"
    if not isinstance(words, list) or not words:
        return "word alignment words must be a non-empty array"
    parsed: list[WordTiming] = []
    prev_start = 0.0
    has_token = False
    for item in words:
        if not isinstance(item, dict):
            return "word alignment entry must be an object"
        if strict_word_keys and set(item) != WORD_TIMING_KEYS:
            return "word alignment entry must have exact keys text, start, end"
        word_text = item.get("text")
        if not isinstance(word_text, str) or not _is_utf8_encodable(word_text):
            return "word alignment text must be a UTF-8 string"
        start = _as_time(item.get("start"))
        end = _as_time(item.get("end"))
        if start is None or end is None:
            return "word alignment times must be finite non-negative numbers"
        if end < start:
            return "word alignment end precedes start"
        if parsed and start < prev_start:
            return "word alignment starts must be non-decreasing"
        prev_start = start
        if not has_token and word_tokens(word_text):
            has_token = True
        parsed.append(WordTiming(word_text, start, end))
    if not has_token:
        return "word alignment has no matchable word tokens"
    return WordAlignment(text, tuple(parsed))


def clamp_word_alignment(alignment: WordAlignment, duration: float) -> WordAlignment:
    """Clamp both start and end times of every word to [0.0, duration]."""
    cap = max(0.0, duration)
    return WordAlignment(
        alignment.text,
        tuple(
            WordTiming(
                word.text,
                min(max(0.0, word.start), cap),
                min(max(0.0, word.end), cap),
            )
            for word in alignment.words
        ),
    )


def decode_openrouter_json_envelope(raw: bytes) -> tuple[str, bytes, object]:
    """Decode OpenRouter 200 application/json audio envelope into (media_type, pcm_bytes, raw_words)."""
    kind = failure_kind("openrouter", None, transport=False)
    try:
        decoded_text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ProviderError("OpenRouter JSON response is not valid UTF-8", kind=kind) from None
    try:
        doc = json.loads(decoded_text)
    except ValueError:
        raise ProviderError("OpenRouter JSON response is not valid JSON", kind=kind) from None
    if not isinstance(doc, dict):
        raise ProviderError("OpenRouter JSON response must be an object", kind=kind)
    audio_b64 = doc.get("audio")
    if not isinstance(audio_b64, str):
        raise ProviderError("OpenRouter JSON response audio must be a base64 string", kind=kind)
    try:
        pcm = base64.b64decode(audio_b64, validate=True)
    except ValueError:
        raise ProviderError("OpenRouter JSON response audio is not valid base64", kind=kind) from None
    media_type = doc.get("media_type")
    if not isinstance(media_type, str):
        raise ProviderError("OpenRouter JSON response media_type must be a string", kind=kind)
    return media_type, pcm, doc.get("words")


def is_json_content_type(content_type: str | None) -> bool:
    """True when Content-Type has media type application/json (ignoring parameters/case)."""
    return (
        isinstance(content_type, str)
        and content_type.split(";", 1)[0].strip().lower() == "application/json"
    )


def parse_openrouter_json_audio(
    raw: bytes,
    text: str | None,
    pcm_to_validated_wav: Callable[[str | None, bytes], bytes],
    *,
    target_rate: int,
) -> ProviderAudio:
    """Decode OpenRouter 200 application/json response into validated WAV + clamped WordAlignment."""
    media_type, pcm, raw_words = decode_openrouter_json_envelope(raw)
    wav = pcm_to_validated_wav(media_type, pcm)
    frames = read_wav_frames(wav)
    if isinstance(frames, str):
        raise ProviderError(
            f"OpenRouter response audio rejected: {frames}",
            kind=failure_kind("openrouter", None, transport=False),
        )
    accepted = accept_word_alignment(text, raw_words, strict_word_keys=False)
    alignment = (
        None
        if isinstance(accepted, str)
        else clamp_word_alignment(accepted, frames / target_rate)
    )
    return ProviderAudio("audio/wav", wav, alignment=alignment)
