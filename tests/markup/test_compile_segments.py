"""Tests for SceneVoice pause-segment compiler (src/scenevoice/markup/segments.py).

Every test and parametrize row pins a P0/P1 markup contract rule.
"""

from __future__ import annotations

import pytest

from scenevoice.markup import (
    CompiledSegments,
    CueNode,
    MarkupError,
    MarkupSummary,
    PauseNode,
    PauseSegment,
    SpokenSegment,
    compile_markup,
    compile_segments,
    parse_markup,
    summarize_markup,
    supports_native_pauses,
)

# ---------------------------------------------------------------------------
# supports_native_pauses (P0)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model",
    [
        pytest.param("google/gemini-3.8-flash-tts", id="P0-native-gemini-flash"),
        pytest.param("google/gemini-3.8-flash-lite-tts", id="P0-native-gemini-lite"),
        pytest.param("eleven_flash_v2_5", id="P0-native-eleven-flash"),
        pytest.param("eleven_v4", id="P0-native-eleven-v4"),
        pytest.param("fish-audio/s3-pro", id="P0-native-fish-s3-pro"),
    ],
)
def test_p0_supports_native_pauses_returns_true_for_curated_models(model: str):
    """P0: supports_native_pauses returns True for all 5 curated native-pause models."""
    assert supports_native_pauses(model) is True


@pytest.mark.parametrize(
    "model",
    [
        pytest.param("local-kokoro", id="P0-non-native-local-kokoro"),
        pytest.param("local-http", id="P0-non-native-local-http"),
        pytest.param("deepgram-aura-2", id="P0-non-native-deepgram-aura-2"),
        pytest.param("deepgram-flux", id="P0-non-native-deepgram-flux"),
        pytest.param("acme/unmapped-tts", id="P0-non-native-unmapped-openrouter"),
    ],
)
def test_p0_supports_native_pauses_returns_false_for_non_native_models(model: str):
    """P0: supports_native_pauses returns False for models without native pause tags."""
    assert supports_native_pauses(model) is False


# ---------------------------------------------------------------------------
# Delegation paths: native-pause models & zero-pause non-native models (P0)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model",
    [
        pytest.param("google/gemini-3.8-flash-tts", id="P0-delegate-gemini-flash"),
        pytest.param("eleven_flash_v2_5", id="P0-delegate-eleven-flash"),
        pytest.param("eleven_v4", id="P0-delegate-eleven-v4"),
        pytest.param("fish-audio/s3-pro", id="P0-delegate-fish-s3-pro"),
    ],
)
def test_p0_native_pause_models_delegate_to_compile_markup(model: str):
    """P0: Native-pause models delegate to compile_markup and emit a single SpokenSegment."""
    text = "{{whisper}}Wait {{sigh}} {{pause:1s}} here{{/whisper}}."
    expected = compile_markup(text, model)
    result = compile_segments(text, model)
    assert result == CompiledSegments(
        segments=(SpokenSegment(expected.text),),
        unsupported_tags=expected.unsupported_tags,
    )


def test_p0_non_native_without_pauses_delegates_to_compile_markup_preserving_ws1_whitespace():
    """P0: Non-native models with zero PauseNodes (including inside spans) delegate to compile_markup verbatim."""
    text = "  {{whisper}}Hello {{sigh}} world{{/whisper}}.\n"
    expected = compile_markup(text, "deepgram-aura-2")
    result = compile_segments(text, "deepgram-aura-2")
    assert result == CompiledSegments(
        segments=(SpokenSegment(expected.text),),
        unsupported_tags=expected.unsupported_tags,
    )


# ---------------------------------------------------------------------------
# Non-native pause splitting, coalescing, and span/tag handling (P0)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_segments", "expected_unsupported"),
    [
        pytest.param(
            "Hello {{pause:500ms}} world.",
            (SpokenSegment("Hello"), PauseSegment(500), SpokenSegment("world.")),
            (),
            id="P0-split-interior",
        ),
        pytest.param(
            "{{pause:300ms}} Hello.",
            (PauseSegment(300), SpokenSegment("Hello.")),
            (),
            id="P0-split-leading-pause",
        ),
        pytest.param(
            "Hello. {{pause:750ms}}",
            (SpokenSegment("Hello."), PauseSegment(750)),
            (),
            id="P0-split-trailing-pause",
        ),
        pytest.param(
            "A {{pause:300ms}}{{pause:700ms}} B",
            (SpokenSegment("A"), PauseSegment(1000), SpokenSegment("B")),
            (),
            id="P0-coalesce-consecutive-pauses",
        ),
        pytest.param(
            "{{pause:500ms}} {{sigh}} {{pause:1s}} Hello.",
            (PauseSegment(1500), SpokenSegment("Hello.")),
            ("sigh",),
            id="P0-drop-cue-only-gap-and-coalesce",
        ),
        pytest.param(
            "Hello{{pause:500ms}}.",
            (SpokenSegment("Hello"), PauseSegment(500), SpokenSegment(".")),
            (),
            id="P0-punctuation-only-tail-boundary",
        ),
    ],
)
def test_p0_non_native_splits_and_coalesces_pauses(
    text: str,
    expected_segments: tuple[SpokenSegment | PauseSegment, ...],
    expected_unsupported: tuple[str, ...],
):
    """P0: Non-native models split spoken text on pauses, drop empty gaps, and coalesce adjacent pauses."""
    result = compile_segments(text, "local-kokoro")
    assert result == CompiledSegments(expected_segments, expected_unsupported)


def test_p0_non_native_pause_inside_unsupported_span_splits_and_reports_span():
    """P0: PauseNode inside an unsupported SpanNode splits text and records the span name."""
    result = compile_segments("{{whisper}}Hello {{pause:500ms}} world{{/whisper}}", "deepgram-aura-2")
    assert result == CompiledSegments(
        segments=(SpokenSegment("Hello"), PauseSegment(500), SpokenSegment("world")),
        unsupported_tags=("whisper",),
    )


def test_p0_non_native_omits_pause_from_unsupported_tags_preserving_first_seen_order():
    """P0: Non-native models omit 'pause' from unsupported_tags while keeping unsupported cues/spans in first-seen order."""
    text = "{{pause:300ms}} Wait {{sigh}} {{pause:1s}} {{whisper}}now {{sigh}}{{/whisper}}."
    result = compile_segments(text, "local-http")
    assert result == CompiledSegments(
        segments=(
            PauseSegment(300),
            SpokenSegment("Wait"),
            PauseSegment(1000),
            SpokenSegment("now."),
        ),
        unsupported_tags=("sigh", "whisper"),
    )


# ---------------------------------------------------------------------------
# Pre-parsed nodes and invalid markup error handling (P1)
# ---------------------------------------------------------------------------


def test_p1_compile_segments_accepts_preparsed_nodes():
    """P1: compile_segments accepts pre-parsed MarkupNode sequences directly."""
    nodes = parse_markup("Hi {{pause:400ms}} there.")
    assert not isinstance(nodes, MarkupError)
    assert compile_segments(nodes, "local-kokoro") == CompiledSegments(
        segments=(SpokenSegment("Hi"), PauseSegment(400), SpokenSegment("there.")),
        unsupported_tags=(),
    )


def test_p1_compile_segments_rejects_invalid_markup_str_with_line_prefix():
    """P1: compile_segments raises ValueError formatted as 'line <rel_line>: <message>' on MarkupError."""
    with pytest.raises(ValueError, match=r"^line 1: Unknown or malformed markup tag '\{\{unknown\}\}'$"):
        compile_segments("First line\nSecond {{unknown}}", "local-kokoro")


# ---------------------------------------------------------------------------
# summarize_markup (P0/P1)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text_or_nodes", "expected"),
    [
        pytest.param(
            "Plain spoken text.",
            MarkupSummary(tags=(), pause_requests=1),
            id="P0-summary-plain-str",
        ),
        pytest.param(
            "{{pause:500ms}} Hello. {{pause:1s}}",
            MarkupSummary(tags=(), pause_requests=1),
            id="P0-summary-leading-trailing-pause-single-span",
        ),
        pytest.param(
            "{{pause:300ms}} Wait {{sigh}} {{pause:1s}} {{whisper}}now {{sigh}}{{/whisper}}.",
            MarkupSummary(tags=("sigh", "whisper"), pause_requests=2),
            id="P0-summary-split-first-seen-dedup-excludes-pause",
        ),
        pytest.param(
            (CueNode("sigh"),),
            MarkupSummary(tags=("sigh",), pause_requests=0),
            id="P0-summary-zero-spoken-nodes-without-pause",
        ),
        pytest.param(
            (PauseNode(500),),
            MarkupSummary(tags=(), pause_requests=0),
            id="P0-summary-zero-spoken-nodes-with-pause",
        ),
    ],
)
def test_p0_summarize_markup_tags_and_pause_requests(text_or_nodes, expected: MarkupSummary):
    """P0: summarize_markup lists unique non-pause tags in first-seen order and counts non-blank SpokenSegments."""
    assert summarize_markup(text_or_nodes) == expected


def test_p1_summarize_markup_rejects_invalid_str():
    """P1: summarize_markup raises ValueError with line prefix on invalid markup string."""
    with pytest.raises(ValueError, match=r"^line 1: Unknown or malformed markup tag '\{\{unknown\}\}'$"):
        summarize_markup("First line\nSecond {{unknown}}")
