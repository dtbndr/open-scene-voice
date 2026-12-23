"""24 kHz silence-stitching and WordAlignment offset-merging engine."""

from __future__ import annotations

import io
import wave
from collections.abc import Sequence

from scenevoice.markup import PauseSegment, SpokenSegment, SynthSegment
from scenevoice.synth.alignment import WordAlignment, WordTiming
from scenevoice.synth.is_text_blank import is_text_blank
from scenevoice.synth.openrouter_alignment import clamp_word_alignment
from scenevoice.synth.pcm_to_wav import pcm_to_wav
from scenevoice.synth.provider import Provider, ProviderAudio, ProviderRequest
from scenevoice.synth.validate_audio import validate_audio
from scenevoice.validation import Violation

STITCH_SAMPLE_RATE = 24000
STITCH_FRAMES_PER_MS = 24
STITCH_SAMPLE_WIDTH = 2
MAX_STITCHED_FRAMES = 43_200_000  # 30 minutes at 24 kHz mono 16-bit

_CHANNELS = 1


def spoken_segment_count(segments: Sequence[SynthSegment]) -> int:
    """Count SpokenSegment entries in a compiled segment sequence."""
    return sum(1 for seg in segments if isinstance(seg, SpokenSegment))


def total_pause_frames(segments: Sequence[SynthSegment]) -> int:
    """Return total silence frames across all PauseSegment entries at 24 kHz."""
    return sum(
        seg.ms * STITCH_FRAMES_PER_MS
        for seg in segments
        if isinstance(seg, PauseSegment)
    )


def check_stitched_silence_budget(
    segments: Sequence[SynthSegment],
    *,
    max_frames: int | None = None,
) -> Violation | None:
    """Reject scenes whose total pause silence is >= max_frames (dynamic MAX_STITCHED_FRAMES)."""
    limit = MAX_STITCHED_FRAMES if max_frames is None else max_frames
    pause_frames = total_pause_frames(segments)
    if pause_frames >= limit:
        return Violation(
            "synth-limit",
            f"stitched pause silence ({pause_frames} frames) must be less than {limit} frames",
        )
    return None


def extract_wav_pcm(wav: bytes | bytearray) -> tuple[bytes, int] | str:
    """Validate 24 kHz mono 16-bit non-empty complete WAV bytes and return (pcm, frames) or reason."""
    try:
        with wave.open(io.BytesIO(wav), "rb") as reader:
            rate = reader.getframerate()
            channels = reader.getnchannels()
            width = reader.getsampwidth()
            frames = reader.getnframes()
            pcm = reader.readframes(frames)
    except Exception:  # wave raises assorted types (RuntimeError, struct.error) on hostile bytes
        return "audio is not a readable WAV file"
    if rate != STITCH_SAMPLE_RATE:
        return f"rate must be exactly {STITCH_SAMPLE_RATE}"
    if channels != _CHANNELS:
        return "audio must be mono"
    if width != STITCH_SAMPLE_WIDTH:
        return "audio must be 16-bit"
    if frames <= 0:
        return "audio is empty"
    if len(pcm) != frames * _CHANNELS * STITCH_SAMPLE_WIDTH:
        return "audio is truncated"
    return pcm, frames


def _exceeds_cap(limit: int) -> Violation:
    return Violation(
        "synth-response",
        f"stitched audio exceeds maximum of {limit} frames",
    )


def synthesize_segments(
    segments: Sequence[SynthSegment],
    *,
    voice: str,
    instruction: str | None,
    provider: Provider,
    previous_text: str | None = None,
    next_text: str | None = None,
    want_timestamps: bool = False,
    stripped_text: str = "",
    max_frames: int | None = None,
) -> ProviderAudio | Violation:
    """Synthesize compiled segments, stitching exact 24 kHz zero-sample silence PCM.

    Pure in-memory engine (no disk I/O). Single SpokenSegment takes the fast path
    and returns the validated ProviderAudio untouched without WAV re-encoding.
    """
    limit = MAX_STITCHED_FRAMES if max_frames is None else max_frames
    spoken_texts = [seg.text for seg in segments if isinstance(seg, SpokenSegment)]
    if not spoken_texts:
        return Violation(
            "synth-response",
            "cannot synthesize scene with no spoken segments",
        )

    if len(segments) == 1 and isinstance(segments[0], SpokenSegment):
        request = ProviderRequest(
            body=segments[0].text,
            previous_text=previous_text,
            next_text=next_text,
            voice=voice,
            instruction=instruction,
            want_timestamps=want_timestamps,
        )
        audio = provider(request)
        violation = validate_audio(audio)
        if violation is not None:
            return violation
        return audio

    if total_pause_frames(segments) >= limit:
        return _exceeds_cap(limit)

    pcm_parts: list[bytes] = []
    cursor_frames = 0
    spoken_idx = 0
    all_word_alignments = True
    merged_words: list[WordTiming] = []
    prev_start = 0.0

    for seg in segments:
        if isinstance(seg, PauseSegment):
            pause_frames = seg.ms * STITCH_FRAMES_PER_MS
            if cursor_frames + pause_frames > limit:
                return _exceeds_cap(limit)
            if pause_frames > 0:
                pcm_parts.append(bytes(pause_frames * STITCH_SAMPLE_WIDTH))
                cursor_frames += pause_frames
            continue

        chunk_prev = previous_text if spoken_idx == 0 else spoken_texts[spoken_idx - 1]
        chunk_next = (
            next_text
            if spoken_idx == len(spoken_texts) - 1
            else spoken_texts[spoken_idx + 1]
        )
        spoken_idx += 1

        request = ProviderRequest(
            body=seg.text,
            previous_text=chunk_prev,
            next_text=chunk_next,
            voice=voice,
            instruction=instruction,
            want_timestamps=want_timestamps,
        )
        chunk_audio = provider(request)
        violation = validate_audio(chunk_audio)
        if violation is not None:
            return violation
        extracted = extract_wav_pcm(chunk_audio.wav)
        if isinstance(extracted, str):
            return Violation("synth-response", f"provider response rejected: {extracted}")
        chunk_pcm, chunk_frames = extracted

        if cursor_frames + chunk_frames > limit:
            return _exceeds_cap(limit)

        if all_word_alignments:
            alignment = chunk_audio.alignment
            if isinstance(alignment, WordAlignment) and alignment.words:
                offset_s = cursor_frames / STITCH_SAMPLE_RATE
                for word in alignment.words:
                    start = max(prev_start, offset_s + word.start)
                    end = max(start, offset_s + word.end)
                    merged_words.append(WordTiming(word.text, start, end))
                    prev_start = start
            else:
                all_word_alignments = False
                merged_words.clear()

        pcm_parts.append(chunk_pcm)
        cursor_frames += chunk_frames

    stitched_wav = pcm_to_wav(b"".join(pcm_parts), sample_rate=STITCH_SAMPLE_RATE)

    merged_alignment: WordAlignment | None = None
    if all_word_alignments and merged_words:
        aligned_text = (
            stripped_text if not is_text_blank(stripped_text) else " ".join(spoken_texts)
        )
        total_duration = cursor_frames / STITCH_SAMPLE_RATE
        merged_alignment = clamp_word_alignment(
            WordAlignment(aligned_text, tuple(merged_words)),
            total_duration,
        )

    return ProviderAudio("audio/wav", stitched_wav, alignment=merged_alignment)
