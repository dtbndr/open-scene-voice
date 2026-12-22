"""Tests for SceneVoice portable markup per-model dialect compiler.

Every test and parametrize row pins a P0/P1 markup contract rule.
"""

from __future__ import annotations

import pytest

from scenevoice.markup import (
    CompiledMarkup,
    MarkupError,
    compile_markup,
    parse_markup,
)

# ---------------------------------------------------------------------------
# Gemini 3.8 dialects (P0)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "tag", "expected_token"),
    [
        pytest.param("google/gemini-3.8-flash-tts", "{{pause:700ms}}", "<short pause>", id="P0-gemini-flash-700ms-short"),
        pytest.param("google/gemini-3.8-flash-tts", "{{pause:701ms}}", "<long pause>", id="P0-gemini-flash-701ms-long"),
        pytest.param("google/gemini-3.8-flash-lite-tts", "{{pause:700ms}}", "<short pause>", id="P0-gemini-lite-700ms-short"),
        pytest.param("google/gemini-3.8-flash-lite-tts", "{{pause:701ms}}", "<long pause>", id="P0-gemini-lite-701ms-long"),
    ],
)
def test_p0_gemini_coarse_pause_threshold(model: str, tag: str, expected_token: str):
    """P0: Gemini 3.8 flash and flash-lite map <=700ms to <short pause> and >700ms to <long pause> with no warning."""
    result = compile_markup(f"Wait {tag} now.", model)
    assert result == CompiledMarkup(f"Wait {expected_token} now.", ())


@pytest.mark.parametrize(
    ("cue", "expected_token"),
    [
        pytest.param("breath", "<breath>", id="P0-gemini-cue-breath"),
        pytest.param("sigh", "<sigh>", id="P0-gemini-cue-sigh"),
        pytest.param("gasp", "<gasp>", id="P0-gemini-cue-gasp"),
        pytest.param("laugh", "<laugh>", id="P0-gemini-cue-laugh"),
        pytest.param("chuckle", "<chuckle>", id="P0-gemini-cue-chuckle"),
        pytest.param("cough", "<cough>", id="P0-gemini-cue-cough"),
        pytest.param("clear-throat", "<throat-clearing>", id="P0-gemini-cue-clear-throat"),
    ],
)
def test_p0_gemini_all_seven_vocal_cues(cue: str, expected_token: str):
    """P0: Gemini 3.8 compiles all 7 vocal cues in place verbatim."""
    result = compile_markup(f"{{{{{cue}}}}} Hello.", "google/gemini-3.8-flash-tts")
    assert result == CompiledMarkup(f"{expected_token} Hello.", ())


def test_p0_gemini_strips_tier2_spans_keeping_inner_text_and_tier1_cues():
    """P0: Gemini 3.8 strips unsupported Tier 2 spans cleanly while preserving inner text and supported Tier 1 cues."""
    result = compile_markup(
        "{{whisper}}Wait {{sigh}} {{pause:1s}} here{{/whisper}}.",
        "google/gemini-3.8-flash-tts",
    )
    assert result == CompiledMarkup("Wait <sigh> <long pause> here.", ("whisper",))


# ---------------------------------------------------------------------------
# eleven_flash_v2_5 dialect (P0)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "expected_break"),
    [
        pytest.param("{{pause:100ms}}", '<break time="0.1s" />', id="P0-eleven-flash-100ms"),
        pytest.param("{{pause:125ms}}", '<break time="0.125s" />', id="P0-eleven-flash-125ms"),
        pytest.param("{{pause:150ms}}", '<break time="0.15s" />', id="P0-eleven-flash-150ms"),
        pytest.param("{{pause:short}}", '<break time="0.3s" />', id="P0-eleven-flash-300ms"),
        pytest.param("{{pause}}", '<break time="0.5s" />', id="P0-eleven-flash-500ms"),
        pytest.param("{{pause:long}}", '<break time="1s" />', id="P0-eleven-flash-1000ms"),
        pytest.param("{{pause:1500ms}}", '<break time="1.5s" />', id="P0-eleven-flash-1500ms"),
        pytest.param("{{pause:3000ms}}", '<break time="3s" />', id="P0-eleven-flash-3000ms"),
    ],
)
def test_p0_eleven_flash_exact_concise_decimal_breaks(tag: str, expected_break: str):
    """P0: eleven_flash_v2_5 compiles pauses to concise non-scientific decimal SSML breaks."""
    result = compile_markup(f"Hi {tag} there.", "eleven_flash_v2_5")
    assert result == CompiledMarkup(f"Hi {expected_break} there.", ())


def test_p0_eleven_flash_strips_cues_and_spans_keeping_breaks():
    """P0: eleven_flash_v2_5 strips vocal cues and Tier 2 spans while preserving breaks and reporting first-seen names."""
    result = compile_markup(
        "Wait {{sigh}} {{pause:500ms}} {{whisper}}quiet {{sigh}}{{/whisper}}.",
        "eleven_flash_v2_5",
    )
    assert result == CompiledMarkup('Wait <break time="0.5s" /> quiet.', ("sigh", "whisper"))


# ---------------------------------------------------------------------------
# eleven_v4 dialect (P0)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "expected_token"),
    [
        pytest.param("{{pause:700ms}}", "[pause]", id="P0-eleven-v4-700ms-short"),
        pytest.param("{{pause:701ms}}", "[long pause]", id="P0-eleven-v4-701ms-long"),
    ],
)
def test_p0_eleven_v4_coarse_pause_threshold(tag: str, expected_token: str):
    """P0: eleven_v4 maps <=700ms to [pause] and >700ms to [long pause]."""
    result = compile_markup(f"Wait {tag} now.", "eleven_v4")
    assert result == CompiledMarkup(f"Wait {expected_token} now.", ())


@pytest.mark.parametrize(
    ("cue", "expected_token"),
    [
        pytest.param("breath", "[breath]", id="P0-eleven-v4-cue-breath"),
        pytest.param("sigh", "[sighs]", id="P0-eleven-v4-cue-sigh"),
        pytest.param("gasp", "[gasp]", id="P0-eleven-v4-cue-gasp"),
        pytest.param("laugh", "[laughs]", id="P0-eleven-v4-cue-laugh"),
        pytest.param("chuckle", "[chuckles]", id="P0-eleven-v4-cue-chuckle"),
        pytest.param("cough", "[coughs]", id="P0-eleven-v4-cue-cough"),
        pytest.param("clear-throat", "[clears throat]", id="P0-eleven-v4-cue-clear-throat"),
    ],
)
def test_p0_eleven_v4_all_seven_vocal_cues(cue: str, expected_token: str):
    """P0: eleven_v4 compiles all 7 vocal cues in place verbatim."""
    result = compile_markup(f"{{{{{cue}}}}} Hello.", "eleven_v4")
    assert result == CompiledMarkup(f"{expected_token} Hello.", ())


@pytest.mark.parametrize(
    ("span", "expected_open"),
    [
        pytest.param("whisper", "[whispers]", id="P0-eleven-v4-span-whisper"),
        pytest.param("soft", "[softly]", id="P0-eleven-v4-span-soft"),
        pytest.param("slow", "[slowly]", id="P0-eleven-v4-span-slow"),
        pytest.param("fast", "[rushed]", id="P0-eleven-v4-span-fast"),
        pytest.param("emphasis", "[emphasized]", id="P0-eleven-v4-span-emphasis"),
    ],
)
def test_p0_eleven_v4_all_five_delivery_spans(span: str, expected_open: str):
    """P0: eleven_v4 compiles all 5 Tier 2 spans with open tag and [normal] reset before following speech."""
    result = compile_markup(f"{{{{{span}}}}}Watch this.{{{{/{span}}}}} Next.", "eleven_v4")
    assert result == CompiledMarkup(f"{expected_open} Watch this. [normal] Next.", ())


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "{{whisper}}Quiet.{{/whisper}} Now loud.",
            "[whispers] Quiet. [normal] Now loud.",
            id="P0-eleven-v4-mid-scene-reset",
        ),
        pytest.param(
            "{{whisper}}Quiet{{/whisper}}, then loud.",
            "[whispers] Quiet [normal], then loud.",
            id="P0-eleven-v4-punctuation-after-close",
        ),
        pytest.param(
            "{{whisper}}Quiet.{{/whisper}}\nNext line.",
            "[whispers] Quiet. [normal]\nNext line.",
            id="P0-eleven-v4-newline-before-spoken-text",
        ),
        pytest.param(
            "{{whisper}} Quiet {{/whisper}}Now loud.",
            "[whispers] Quiet [normal]Now loud.",
            id="P0-eleven-v4-no-double-ascii-space",
        ),
        pytest.param(
            "{{whisper}}\tQuiet\t{{/whisper}} Now loud.",
            "[whispers]\tQuiet\t[normal] Now loud.",
            id="P0-eleven-v4-no-double-ascii-tab",
        ),
        pytest.param(
            "Now {{whisper}}quiet.{{/whisper}}",
            "Now [whispers] quiet.",
            id="P0-eleven-v4-eof-omits-normal",
        ),
        pytest.param(
            "{{whisper}}Quiet.{{/whisper}} {{pause:long}} {{sigh}}\n",
            "[whispers] Quiet. [long pause] [sighs]\n",
            id="P0-eleven-v4-trailing-cues-only-omits-normal",
        ),
        pytest.param(
            "{{whisper}}{{sigh}} Run{{/whisper}} now.",
            "[whispers] [sighs] Run [normal] now.",
            id="P0-eleven-v4-tier1-cue-inside-span",
        ),
    ],
)
def test_p0_eleven_v4_span_spacing_and_conditional_normal_boundaries(text: str, expected: str):
    """P0: eleven_v4 emits [normal] only when spoken text follows and never doubles ASCII horizontal space."""
    result = compile_markup(text, "eleven_v4")
    assert result == CompiledMarkup(expected, ())


# ---------------------------------------------------------------------------
# fish-audio/s3-pro dialect (P0)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tag", "expected_token"),
    [
        pytest.param("{{pause:700ms}}", "[pause]", id="P0-fish-700ms-short"),
        pytest.param("{{pause:701ms}}", "[long pause]", id="P0-fish-701ms-long"),
    ],
)
def test_p0_fish_s3_pro_coarse_pause_threshold(tag: str, expected_token: str):
    """P0: fish-audio/s3-pro maps <=700ms to [pause] and >700ms to [long pause]."""
    result = compile_markup(f"Wait {tag} now.", "fish-audio/s3-pro")
    assert result == CompiledMarkup(f"Wait {expected_token} now.", ())


@pytest.mark.parametrize(
    ("cue", "expected_token"),
    [
        pytest.param("breath", "[breath]", id="P0-fish-cue-breath"),
        pytest.param("sigh", "[sigh]", id="P0-fish-cue-sigh"),
        pytest.param("gasp", "[gasping]", id="P0-fish-cue-gasp"),
        pytest.param("laugh", "[laughing]", id="P0-fish-cue-laugh"),
        pytest.param("chuckle", "[chuckling]", id="P0-fish-cue-chuckle"),
        pytest.param("cough", "[cough]", id="P0-fish-cue-cough"),
        pytest.param("clear-throat", "[clear throat]", id="P0-fish-cue-clear-throat"),
    ],
)
def test_p0_fish_s3_pro_all_seven_vocal_cues(cue: str, expected_token: str):
    """P0: fish-audio/s3-pro compiles all 7 vocal cues in place verbatim."""
    result = compile_markup(f"{{{{{cue}}}}} Hello.", "fish-audio/s3-pro")
    assert result == CompiledMarkup(f"{expected_token} Hello.", ())


@pytest.mark.parametrize(
    "span",
    [
        pytest.param("whisper", id="P0-fish-span-whisper"),
        pytest.param("soft", id="P0-fish-span-soft"),
        pytest.param("slow", id="P0-fish-span-slow"),
        pytest.param("fast", id="P0-fish-span-fast"),
        pytest.param("emphasis", id="P0-fish-span-emphasis"),
    ],
)
def test_p0_fish_s3_pro_all_five_xml_spans_and_nested_tier1(span: str):
    """P0: fish-audio/s3-pro wraps all 5 Tier 2 spans in verbatim <tag>...</tag> including nested Tier 1 cues."""
    result = compile_markup(
        f"{{{{{span}}}}}{{{{gasp}}}} Run{{{{pause:short}}}}!{{{{/{span}}}}}",
        "fish-audio/s3-pro",
    )
    assert result == CompiledMarkup(f"<{span}>[gasping] Run[pause]!</{span}>", ())


# ---------------------------------------------------------------------------
# Strip-all fallback & shared Decision #13 clean-stripping rules (P0)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model",
    [
        pytest.param("deepgram-aura-2", id="P0-fallback-deepgram-aura-2"),
        pytest.param("deepgram-flux", id="P0-fallback-deepgram-flux"),
        pytest.param("local-kokoro", id="P0-fallback-local-prefix"),
        pytest.param("local-http", id="P0-fallback-local-http"),
        pytest.param("acme/unmapped-tts", id="P0-fallback-unmapped-openrouter"),
    ],
)
def test_p0_strip_all_fallback_and_first_seen_dedup(model: str):
    """P0: Unmapped models strip all markup cleanly and report canonical family names in first-seen order."""
    text = "{{pause:short}} Wait {{sigh}} {{pause:2s}} {{whisper}}now {{sigh}}{{/whisper}}."
    result = compile_markup(text, model)
    assert result == CompiledMarkup("Wait now.", ("pause", "sigh", "whisper"))


def test_p0_partial_and_fallback_stripping_reuses_decision_13_unwrap_rules():
    """P0: Partial-dialect and fallback stripping insert space on point-cue word join but never on span delimiters."""
    assert compile_markup("Hello{{sigh}}world", "eleven_flash_v2_5") == CompiledMarkup(
        "Hello world", ("sigh",)
    )
    assert compile_markup("un{{emphasis}}be{{/emphasis}}lievable", "google/gemini-3.8-flash-tts") == CompiledMarkup(
        "unbelievable", ("emphasis",)
    )
    assert compile_markup(
        "{{soft}}ice{{/soft}}{{slow}}cream{{/slow}}",
        "deepgram-aura-2",
    ) == CompiledMarkup("icecream", ("soft", "slow"))


# ---------------------------------------------------------------------------
# Cross-dialect pass-through, escapes, and API contract (P0/P1)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model",
    [
        pytest.param("google/gemini-3.8-flash-tts", id="P0-passthrough-gemini"),
        pytest.param("eleven_flash_v2_5", id="P0-passthrough-eleven-flash"),
        pytest.param("eleven_v4", id="P0-passthrough-eleven-v4"),
        pytest.param("fish-audio/s3-pro", id="P0-passthrough-fish"),
        pytest.param("deepgram-aura-2", id="P0-passthrough-fallback"),
    ],
)
def test_p0_literal_prose_and_escaped_braces_pass_through_verbatim(model: str):
    """P0: Non-{{...}} prose including [...] and <...> plus escaped \\{{/\\}} pass through verbatim across all dialects."""
    text = r"Say [raw] <tag> and \{{pause\}} verbatim."
    result = compile_markup(text, model)
    assert result == CompiledMarkup("Say [raw] <tag> and {{pause}} verbatim.", ())


def test_p1_compile_markup_accepts_preparsed_nodes():
    """P1: compile_markup accepts pre-parsed MarkupNode sequences directly."""
    nodes = parse_markup("Hi {{sigh}} there.")
    assert not isinstance(nodes, MarkupError)
    assert compile_markup(nodes, "eleven_v4") == CompiledMarkup("Hi [sighs] there.", ())


def test_p1_compile_markup_rejects_invalid_str():
    """P1: compile_markup raises ValueError when given invalid markup text."""
    with pytest.raises(ValueError):
        compile_markup("Hi {{unknown}}", "eleven_v4")
