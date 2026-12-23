"""Tests for 24 kHz silence stitching and WordAlignment offset merging (P0/P1)."""

from __future__ import annotations

import pytest
from wav_helper import make_wav

from scenevoice.markup import PauseSegment, SpokenSegment
from scenevoice.synth import (
    Alignment,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
    RecordEntry,
    WordAlignment,
    WordTiming,
    parse_record,
    pcm_to_wav,
    serialize_record,
)
from scenevoice.synth import pause_stitch
from scenevoice.synth.pause_stitch import (
    MAX_STITCHED_FRAMES,
    STITCH_FRAMES_PER_MS,
    STITCH_SAMPLE_RATE,
    STITCH_SAMPLE_WIDTH,
    check_stitched_silence_budget,
    extract_wav_pcm,
    spoken_segment_count,
    synthesize_segments,
    total_pause_frames,
)
from scenevoice.validation import Violation


def _pcm_wav(pattern: bytes, frames: int) -> tuple[bytes, bytes]:
    """Return (raw_pcm, wav_bytes) for a 24 kHz mono 16-bit WAV with distinct PCM."""
    assert len(pattern) == STITCH_SAMPLE_WIDTH
    pcm = pattern * frames
    return pcm, pcm_to_wav(pcm, sample_rate=STITCH_SAMPLE_RATE)


# P1: segment accounting counts SpokenSegments and computes 24 frames/ms for pauses.
def test_spoken_segment_count_and_total_pause_frames():
    segments = (
        PauseSegment(250),
        SpokenSegment("One"),
        PauseSegment(500),
        SpokenSegment("two"),
    )
    assert spoken_segment_count(segments) == 2
    assert total_pause_frames(segments) == 750 * STITCH_FRAMES_PER_MS


# P0: single-SpokenSegment fast path calls provider once and returns ProviderAudio untouched without re-encoding.
def test_single_spoken_segment_fast_path_returns_provider_audio_untouched():
    calls: list[ProviderRequest] = []
    # Append an extra RIFF chunk after standard WAV so re-encoding would alter bytes.
    raw_wav = make_wav(frames=120)
    alignment = WordAlignment("Hello", (WordTiming("Hello", 0.0, 0.005),))
    expected = ProviderAudio("Audio/Wav; codec=pcm", raw_wav, alignment=alignment)

    def provider(req: ProviderRequest) -> ProviderAudio:
        calls.append(req)
        return expected

    result = synthesize_segments(
        (SpokenSegment("Hello"),),
        voice="Leda",
        instruction="warm",
        provider=provider,
        previous_text="Prev",
        next_text="Next",
        want_timestamps=True,
        stripped_text="Hello",
    )

    assert len(calls) == 1
    assert calls[0] == ProviderRequest(
        body="Hello",
        previous_text="Prev",
        next_text="Next",
        voice="Leda",
        instruction="warm",
        want_timestamps=True,
    )
    assert result is expected
    assert result.wav == raw_wav
    assert result.alignment == alignment


# P0: single-SpokenSegment fast path validates provider audio and fails closed with Violation("synth-response", ...).
def test_single_spoken_segment_fast_path_validates_audio():
    def provider(_req: ProviderRequest) -> ProviderAudio:
        return ProviderAudio("audio/mpeg", make_wav(frames=120))

    result = synthesize_segments(
        (SpokenSegment("Hello"),),
        voice="Leda",
        instruction=None,
        provider=provider,
    )

    assert isinstance(result, Violation)
    assert result.rule == "synth-response"


# P0: multi-segment stitching inserts exact ms*24 zero-sample frames and preserves chunk PCM intact.
@pytest.mark.parametrize(
    ("segments", "chunk_specs", "expected_pause_ms"),
    [
        (
            (SpokenSegment("One"), PauseSegment(500), SpokenSegment("two")),
            [(b"\x11\x22", 100), (b"\x33\x44", 150)],
            500,
        ),
        (
            (PauseSegment(250), SpokenSegment("Hello")),
            [(b"\x55\x66", 120)],
            250,
        ),
        (
            (SpokenSegment("Hello"), PauseSegment(1000)),
            [(b"\x77\x88", 80)],
            1000,
        ),
    ],
    ids=["interior-pause", "leading-pause", "trailing-pause"],
)
def test_multi_segment_stitching_preserves_chunk_pcm_and_exact_silence(
    segments, chunk_specs, expected_pause_ms
):
    chunk_pcms: list[bytes] = []
    chunk_wavs: list[bytes] = []
    for pattern, frames in chunk_specs:
        pcm, wav = _pcm_wav(pattern, frames)
        chunk_pcms.append(pcm)
        chunk_wavs.append(wav)

    idx = 0

    def provider(_req: ProviderRequest) -> ProviderAudio:
        nonlocal idx
        wav = chunk_wavs[idx]
        idx += 1
        return ProviderAudio("audio/wav", wav)

    result = synthesize_segments(
        segments,
        voice="Leda",
        instruction=None,
        provider=provider,
    )

    assert isinstance(result, ProviderAudio)
    assert result.mime_type == "audio/wav"
    assert result.alignment is None

    extracted = extract_wav_pcm(result.wav)
    assert isinstance(extracted, tuple)
    stitched_pcm, total_frames = extracted

    expected_parts: list[bytes] = []
    spoken_i = 0
    for seg in segments:
        if isinstance(seg, PauseSegment):
            expected_parts.append(b"\x00" * (seg.ms * STITCH_FRAMES_PER_MS * STITCH_SAMPLE_WIDTH))
        else:
            expected_parts.append(chunk_pcms[spoken_i])
            spoken_i += 1
    expected_pcm = b"".join(expected_parts)
    expected_frames = sum(f for _, f in chunk_specs) + expected_pause_ms * STITCH_FRAMES_PER_MS

    assert total_frames == expected_frames
    assert stitched_pcm == expected_pcm


# P1: chunk previous_text/next_text chains adjacent spoken chunks with scene edges at ends.
def test_chunk_neighbour_text_chaining():
    requests: list[ProviderRequest] = []

    def provider(req: ProviderRequest) -> ProviderAudio:
        requests.append(req)
        return ProviderAudio("audio/wav", make_wav(frames=48))

    result = synthesize_segments(
        (
            SpokenSegment("One"),
            PauseSegment(200),
            SpokenSegment("Two"),
            PauseSegment(300),
            SpokenSegment("Three"),
        ),
        voice="Leda",
        instruction="calm",
        provider=provider,
        previous_text="Before",
        next_text="After",
    )

    assert isinstance(result, ProviderAudio)
    assert [(r.body, r.previous_text, r.next_text) for r in requests] == [
        ("One", "Before", "Two"),
        ("Two", "One", "Three"),
        ("Three", "Two", "After"),
    ]


# P0: extract_wav_pcm enforces read_wav_frames invariants (24 kHz, mono, 16-bit, non-empty, complete frames).
@pytest.mark.parametrize(
    ("wav", "reason"),
    [
        (make_wav(rate=16000), "rate must be exactly 24000"),
        (make_wav(channels=2), "audio must be mono"),
        (make_wav(width=1), "audio must be 16-bit"),
        (make_wav(frames=0), "audio is empty"),
        (make_wav(frames=10)[:-6], "audio is truncated"),
        (b"not-a-wav", "audio is not a readable WAV file"),
    ],
    ids=["16k", "stereo", "8bit", "zero-frames", "truncated", "garbage"],
)
def test_extract_wav_pcm_rejects_invalid_wav(wav, reason):
    assert extract_wav_pcm(wav) == reason


# P0: invalid chunk audio in a multi-segment scene fails closed with Violation("synth-response", ...).
@pytest.mark.parametrize(
    "bad_audio",
    [
        ProviderAudio("audio/mpeg", make_wav(frames=48)),
        ProviderAudio("audio/wav", make_wav(frames=48, rate=16000)),
        ProviderAudio("audio/wav", make_wav(frames=48)[:-6]),
    ],
    ids=["non-wav-mime", "wrong-rate", "truncated-wav"],
)
def test_invalid_chunk_audio_fails_closed(bad_audio):
    responses = [ProviderAudio("audio/wav", make_wav(frames=48)), bad_audio]

    def provider(_req: ProviderRequest) -> ProviderAudio:
        return responses.pop(0)

    result = synthesize_segments(
        (SpokenSegment("One"), PauseSegment(200), SpokenSegment("two")),
        voice="Leda",
        instruction=None,
        provider=provider,
    )

    assert isinstance(result, Violation)
    assert result.rule == "synth-response"


# P0: ProviderError from any chunk propagates unchanged preserving kind and status.
def test_provider_error_propagates_unchanged():
    calls = 0

    def provider(_req: ProviderRequest) -> ProviderAudio:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ProviderAudio("audio/wav", make_wav(frames=48))
        raise ProviderError(
            "rate limited",
            status=429,
            kind="rate_limit",
            error_code="too_many_requests",
        )

    with pytest.raises(ProviderError) as exc_info:
        synthesize_segments(
            (SpokenSegment("One"), PauseSegment(200), SpokenSegment("two")),
            voice="Leda",
            instruction=None,
            provider=provider,
        )

    assert exc_info.value.status == 429
    assert exc_info.value.kind == "rate_limit"
    assert exc_info.value.error_code == "too_many_requests"


# P0: check_stitched_silence_budget rejects >= MAX_STITCHED_FRAMES, allows < MAX_STITCHED_FRAMES, and reads cap dynamically.
def test_check_stitched_silence_budget_boundaries_and_dynamic_cap(monkeypatch):
    at_limit_ms = MAX_STITCHED_FRAMES // STITCH_FRAMES_PER_MS
    at_limit = check_stitched_silence_budget((PauseSegment(at_limit_ms), SpokenSegment("Hi")))
    assert isinstance(at_limit, Violation)
    assert at_limit.rule == "synth-limit"

    below_limit = check_stitched_silence_budget(
        (PauseSegment(at_limit_ms - 1), SpokenSegment("Hi"))
    )
    assert below_limit is None

    monkeypatch.setattr(pause_stitch, "MAX_STITCHED_FRAMES", 2400)
    monkey_rejected = check_stitched_silence_budget((PauseSegment(100), SpokenSegment("Hi")))
    assert isinstance(monkey_rejected, Violation)
    assert monkey_rejected.rule == "synth-limit"
    assert check_stitched_silence_budget((PauseSegment(99), SpokenSegment("Hi"))) is None


# P0: runtime synthesize_segments enforces dynamic MAX_STITCHED_FRAMES before allocating or appending over-cap frames.
def test_synthesize_segments_runtime_max_frames_cap_dynamic_and_pre_allocation(monkeypatch):
    # Case 1: huge pause fails closed before provider call or zero-byte allocation.
    calls = 0

    def counting_provider(_req: ProviderRequest) -> ProviderAudio:
        nonlocal calls
        calls += 1
        return ProviderAudio("audio/wav", make_wav(frames=48))

    huge_result = synthesize_segments(
        (SpokenSegment("Hi"), PauseSegment(10_000_000)),
        voice="Leda",
        instruction=None,
        provider=counting_provider,
    )
    assert isinstance(huge_result, Violation)
    assert huge_result.rule == "synth-response"
    assert calls == 0

    # Case 2: pause fits, but pause + chunk PCM exceeds monkeypatched MAX_STITCHED_FRAMES.
    monkeypatch.setattr(pause_stitch, "MAX_STITCHED_FRAMES", 500)

    def chunk_provider(_req: ProviderRequest) -> ProviderAudio:
        return ProviderAudio("audio/wav", make_wav(frames=300))

    over_cap = synthesize_segments(
        (PauseSegment(10), SpokenSegment("Hi")),  # 240 + 300 = 540 > 500
        voice="Leda",
        instruction=None,
        provider=chunk_provider,
    )
    assert isinstance(over_cap, Violation)
    assert over_cap.rule == "synth-response"


# P0: defensive guard rejects segments with zero SpokenSegments with Violation("synth-response", ...).
@pytest.mark.parametrize(
    "segments",
    [(), (PauseSegment(500),)],
    ids=["empty", "pause-only"],
)
def test_zero_spoken_segments_fails_closed(segments):
    calls = 0

    def provider(_req: ProviderRequest) -> ProviderAudio:
        nonlocal calls
        calls += 1
        return ProviderAudio("audio/wav", make_wav(frames=48))

    result = synthesize_segments(
        segments,
        voice="Leda",
        instruction=None,
        provider=provider,
    )
    assert isinstance(result, Violation)
    assert result.rule == "synth-response"
    assert calls == 0


# P0: OpenRouter WordAlignment offset stitching shifts by cursor_frames/24000, clamps to duration, and round-trips parse_record.
def test_word_alignment_offset_merge_clamp_and_parse_record_round_trip():
    responses = [
        ProviderAudio(
            "audio/wav",
            make_wav(frames=24000),  # 1.0s
            alignment=WordAlignment("One", (WordTiming("One", 0.1, 0.9),)),
        ),
        ProviderAudio(
            "audio/wav",
            make_wav(frames=24000),  # 1.0s
            alignment=WordAlignment("two", (WordTiming("two", 0.05, 1.2),)),
        ),
    ]

    def provider(_req: ProviderRequest) -> ProviderAudio:
        return responses.pop(0)

    segments = (
        PauseSegment(500),  # 0.5s -> chunk 1 offset 0.5s
        SpokenSegment("One"),  # +1.0s -> 1.5s
        PauseSegment(250),  # +0.25s -> chunk 2 offset 1.75s
        SpokenSegment("two"),  # +1.0s -> total 2.75s
    )

    result = synthesize_segments(
        segments,
        voice="alloy",
        instruction=None,
        provider=provider,
        want_timestamps=True,
        stripped_text="One two",
    )

    assert isinstance(result, ProviderAudio)
    assert result.alignment == WordAlignment(
        text="One two",
        words=(
            WordTiming("One", pytest.approx(0.6), pytest.approx(1.4)),
            WordTiming("two", pytest.approx(1.8), pytest.approx(2.75)),
        ),
    )

    entry = RecordEntry(
        ordinal=1,
        sha256="a" * 64,
        voice="alloy",
        model="acme/custom-tts",
        instruction=None,
        alignment=result.alignment,
    )
    parsed = parse_record(serialize_record([entry]))
    assert parsed == (entry,)


# P1: blank stripped_text falls back to " ".join(spoken_texts) on merged WordAlignment.
def test_word_alignment_blank_stripped_text_falls_back_to_joined_spoken():
    responses = [
        ProviderAudio(
            "audio/wav",
            make_wav(frames=12000),
            alignment=WordAlignment("Alpha", (WordTiming("Alpha", 0.0, 0.4),)),
        ),
        ProviderAudio(
            "audio/wav",
            make_wav(frames=12000),
            alignment=WordAlignment("Beta", (WordTiming("Beta", 0.0, 0.4),)),
        ),
    ]

    def provider(_req: ProviderRequest) -> ProviderAudio:
        return responses.pop(0)

    result = synthesize_segments(
        (SpokenSegment("Alpha"), PauseSegment(500), SpokenSegment("Beta")),
        voice="alloy",
        instruction=None,
        provider=provider,
        want_timestamps=True,
        stripped_text="   ",
    )

    assert isinstance(result, ProviderAudio)
    assert isinstance(result.alignment, WordAlignment)
    assert result.alignment.text == "Alpha Beta"


# P1: I1 monotonic non-decreasing start guard and end >= start without forcing non-decreasing end across overlaps.
def test_word_alignment_monotonic_start_and_overlapping_end_allowed():
    responses = [
        ProviderAudio(
            "audio/wav",
            make_wav(frames=2400),  # 0.1s
            alignment=WordAlignment(
                "One two",
                (
                    WordTiming("One", 0.0, 0.09),
                    # Overlapping interval (end < prev_end) and start beyond chunk duration to force next-chunk clamp
                    WordTiming("two", 0.2, 0.25),
                ),
            ),
        ),
        ProviderAudio(
            "audio/wav",
            make_wav(frames=24000),  # 1.0s
            alignment=WordAlignment(
                "three four",
                (
                    # Shifted start 0.1 + 0.0 = 0.1 < prev_start 0.2 -> guarded to 0.2; end max(0.2, 0.15) = 0.2
                    WordTiming("three", 0.0, 0.05),
                    # Overlapping word with end (0.5) < later? No, make previous word end > next word end:
                    WordTiming("four", 0.2, 0.8),
                    WordTiming("five", 0.3, 0.5),
                ),
            ),
        ),
    ]

    def provider(_req: ProviderRequest) -> ProviderAudio:
        return responses.pop(0)

    result = synthesize_segments(
        (SpokenSegment("One two"), PauseSegment(0), SpokenSegment("three four")),
        voice="alloy",
        instruction=None,
        provider=provider,
        want_timestamps=True,
        stripped_text="One two three four five",
    )

    assert isinstance(result, ProviderAudio)
    assert isinstance(result.alignment, WordAlignment)
    words = result.alignment.words
    assert len(words) == 5
    # Monotonic non-decreasing starts and per-word end >= start
    for i, w in enumerate(words):
        assert w.end >= w.start
        if i > 0:
            assert w.start >= words[i - 1].start
    # Overlapping interval end (0.6) is preserved even though previous word end (0.9) is larger
    assert words[3].end == pytest.approx(0.9)
    assert words[4].end == pytest.approx(0.6)

    entry = RecordEntry(
        ordinal=1,
        sha256="b" * 64,
        voice="alloy",
        model="acme/custom-tts",
        instruction=None,
        alignment=result.alignment,
    )
    assert parse_record(serialize_record([entry])) == (entry,)


# P0: D1 per-chunk fail-safe retains stitched WAV and drops alignment to None if ANY spoken chunk lacks non-empty WordAlignment.
@pytest.mark.parametrize(
    "chunk2_alignment",
    [
        WordAlignment("two", ()),
        None,
        Alignment(("t",), (0.0,), (0.1,)),
    ],
    ids=["empty-words", "none-alignment", "char-alignment"],
)
def test_word_alignment_mixed_chunk_fails_safe_to_none(chunk2_alignment):
    responses = [
        ProviderAudio(
            "audio/wav",
            make_wav(frames=1200),
            alignment=WordAlignment("One", (WordTiming("One", 0.0, 0.04),)),
        ),
        ProviderAudio(
            "audio/wav",
            make_wav(frames=1200),
            alignment=chunk2_alignment,
        ),
    ]

    def provider(_req: ProviderRequest) -> ProviderAudio:
        return responses.pop(0)

    result = synthesize_segments(
        (SpokenSegment("One"), PauseSegment(500), SpokenSegment("two")),
        voice="alloy",
        instruction=None,
        provider=provider,
        want_timestamps=True,
        stripped_text="One two",
    )

    assert isinstance(result, ProviderAudio)
    assert result.alignment is None
    extracted = extract_wav_pcm(result.wav)
    assert isinstance(extracted, tuple)
    assert extracted[1] == 1200 + 500 * STITCH_FRAMES_PER_MS + 1200
