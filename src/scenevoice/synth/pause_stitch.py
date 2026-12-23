"""24 kHz silence-stitching and WordAlignment offset-merging engine."""

from __future__ import annotations

from collections.abc import Sequence

from scenevoice.markup import SynthSegment
from scenevoice.synth.provider import Provider, ProviderAudio
from scenevoice.validation import Violation

STITCH_SAMPLE_RATE = 24000
STITCH_FRAMES_PER_MS = 24
STITCH_SAMPLE_WIDTH = 2
MAX_STITCHED_FRAMES = 43_200_000


def spoken_segment_count(segments: Sequence[SynthSegment]) -> int:
    return -1


def total_pause_frames(segments: Sequence[SynthSegment]) -> int:
    return -1


def check_stitched_silence_budget(
    segments: Sequence[SynthSegment],
    *,
    max_frames: int | None = None,
) -> Violation | None:
    return Violation("unimplemented", "stub")


def extract_wav_pcm(wav: bytes | bytearray) -> tuple[bytes, int] | str:
    return "unimplemented"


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
    return Violation("unimplemented", "stub")
