"""Tests for SceneVoice portable markup per-model dialect compiler.

Every test and parametrize row pins a P0/P1 markup contract rule.
"""

from __future__ import annotations

import base64
import json

import pytest
from paths_helper import FIXTURES

from scenevoice.markup import (
    CompiledMarkup,
    CompiledSpokenMap,
    LiteralSegment,
    MarkupCapabilities,
    MarkupError,
    compile_markup,
    compile_with_spoken_map,
    model_markup_capabilities,
    normalize_segments,
    parse_markup,
    strip_markup,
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


# ---------------------------------------------------------------------------
# Spoken-offset projection & 2026-12-23 observed fixtures (P0)
# ---------------------------------------------------------------------------

_SAMPLE_2026_12_23 = "{{sigh}} Hello. {{pause:800ms}} {{whisper}}Watch closely.{{/whisper}} Done."
_SAMPLE_STRIPPED = "Hello. Watch closely. Done."


def _assert_exact_non_ws_bijection(result: CompiledSpokenMap) -> None:
    expected_keys = [i for i, ch in enumerate(result.stripped_text) if ch not in " \t\n"]
    assert list(result.spoken_offset_map.keys()) == expected_keys
    mapped_indices = [result.spoken_offset_map[i] for i in expected_keys]
    assert mapped_indices == sorted(mapped_indices)
    assert len(set(mapped_indices)) == len(mapped_indices)
    for stripped_idx, compiled_idx in result.spoken_offset_map.items():
        assert result.compiled_text[compiled_idx] == result.stripped_text[stripped_idx]


@pytest.mark.parametrize(
    ("model", "expected_compiled", "expected_unsupported", "expected_sentence_starts"),
    [
        pytest.param(
            "eleven_flash_v2_5",
            'Hello. <break time="0.8s" /> Watch closely. Done.',
            ("sigh", "whisper"),
            {0: 0, 7: 29, 22: 44},
            id="P0-spoken-map-eleven-flash",
        ),
        pytest.param(
            "eleven_v4",
            "[sighs] Hello. [long pause] [whispers] Watch closely. [normal] Done.",
            (),
            {0: 8, 7: 39, 22: 63},
            id="P0-spoken-map-eleven-v4",
        ),
        pytest.param(
            "fish-audio/s3-pro",
            "[sigh] Hello. [long pause] <whisper>Watch closely.</whisper> Done.",
            (),
            {0: 7, 7: 36, 22: 61},
            id="P0-spoken-map-fish-s3-pro",
        ),
        pytest.param(
            "google/gemini-3.8-flash-tts",
            "<sigh> Hello. <long pause> Watch closely. Done.",
            ("whisper",),
            {0: 7, 7: 27, 22: 42},
            id="P0-spoken-map-gemini-flash",
        ),
        pytest.param(
            "deepgram-aura-2",
            "Hello. Watch closely. Done.",
            ("sigh", "pause", "whisper"),
            {0: 0, 7: 7, 22: 22},
            id="P0-spoken-map-strip-all-fallback",
        ),
    ],
)
def test_p0_compile_with_spoken_map_multi_tag_sample_across_dialects(
    model: str,
    expected_compiled: str,
    expected_unsupported: tuple[str, ...],
    expected_sentence_starts: dict[int, int],
):
    """P0: compile_with_spoken_map preserves compiled_text, stripped_text, unsupported_tags, and exact bijection."""
    result = compile_with_spoken_map(_SAMPLE_2026_12_23, model)
    assert isinstance(result, CompiledSpokenMap)
    assert result.compiled_text == expected_compiled
    assert result.stripped_text == _SAMPLE_STRIPPED
    assert result.unsupported_tags == expected_unsupported
    _assert_exact_non_ws_bijection(result)
    for stripped_start, compiled_start in expected_sentence_starts.items():
        assert result.spoken_offset_map[stripped_start] == compiled_start


@pytest.mark.parametrize(
    ("text", "model", "expected_anchors"),
    [
        pytest.param(
            "{{whisper}}Hello. {{pause:500ms}} {{sigh}} World.{{/whisper}} Done.",
            "eleven_v4",
            {0: 11, 7: 34, 14: 50},
            id="P0-spoken-map-nested-cue-pause-in-bracket-span",
        ),
        pytest.param(
            "{{whisper}}Hello. {{pause:500ms}} {{sigh}} World.{{/whisper}} Done.",
            "fish-audio/s3-pro",
            {0: 9, 7: 31, 14: 48},
            id="P0-spoken-map-nested-cue-pause-in-xml-span",
        ),
        pytest.param(
            "{{whisper}}Line one.\nLine two.{{/whisper}}\nLine three.",
            "eleven_v4",
            {0: 11, 10: 21, 20: 40},
            id="P0-spoken-map-multiline-span",
        ),
        pytest.param(
            "{{sigh}} Hello. {{pause:800ms}} Hello.",
            "eleven_v4",
            {0: 8, 7: 28},
            id="P0-spoken-map-repeated-identical-sentences",
        ),
        pytest.param(
            r"Say [sighs] and \{{pause\}} now.",
            "eleven_v4",
            {0: 0, 4: 4, 16: 16, 28: 28},
            id="P0-spoken-map-escaped-braces-and-prose-brackets",
        ),
        pytest.param(
            "{{sigh}} Café — 東京. {{pause:800ms}} Naïve.",
            "eleven_v4",
            {0: 8, 11: 32},
            id="P0-spoken-map-non-ascii-unicode",
        ),
        pytest.param(
            "{{pause:500ms}} {{sigh}} Go! {{pause:800ms}}",
            "eleven_v4",
            {0: 16},
            id="P0-spoken-map-leading-and-trailing-cues-pauses",
        ),
    ],
)
def test_p0_compile_with_spoken_map_equivalence_classes(
    text: str,
    model: str,
    expected_anchors: dict[int, int],
):
    """P0: Exact bijection holds for nested spans, multiline spans, repeats, escapes, Unicode, and empty boundary."""
    result = compile_with_spoken_map(text, model)
    compiled = compile_markup(text, model)
    assert result.compiled_text == compiled.text
    assert result.unsupported_tags == compiled.unsupported_tags
    assert result.stripped_text == strip_markup(text)
    _assert_exact_non_ws_bijection(result)
    for stripped_idx, compiled_idx in expected_anchors.items():
        assert result.spoken_offset_map[stripped_idx] == compiled_idx


def test_p0_compile_with_spoken_map_accepts_preparsed_nodes():
    """P0: compile_with_spoken_map accepts pre-parsed MarkupNode sequences directly."""
    nodes = parse_markup("{{sigh}} Hello.")
    assert not isinstance(nodes, MarkupError)
    result = compile_with_spoken_map(nodes, "eleven_v4")
    assert result.compiled_text == "[sighs] Hello."
    assert result.stripped_text == "Hello."
    assert result.spoken_offset_map[0] == 8


def test_p0_compile_with_spoken_map_rejects_invalid_str():
    """P0: compile_with_spoken_map raises ValueError with line prefix on invalid markup string."""
    with pytest.raises(ValueError, match=r"^line 1: "):
        compile_with_spoken_map("Hello.\n{{unknown}}", "eleven_v4")


def test_p0_normalize_segments_keeps_str_return_with_spoken_flag():
    """P0: Public normalize_segments keeps str return type with LiteralSegment(spoken=False)."""
    rendered = normalize_segments([LiteralSegment("[sigh]", spoken=False), LiteralSegment(" Hello.")])
    assert type(rendered) is str
    assert rendered == "[sigh] Hello."


@pytest.mark.parametrize(
    ("model", "fixture_rel", "expected_len"),
    [
        pytest.param(
            "eleven_flash_v2_5",
            "elevenlabs/markup_flash_observed_2026-12-23.json",
            49,
            id="P0-fixture-2026-12-23-eleven-flash",
        ),
        pytest.param(
            "eleven_v4",
            "elevenlabs/markup_v4_observed_2026-12-23.json",
            68,
            id="P0-fixture-2026-12-23-eleven-v4",
        ),
    ],
)
def test_p0_observed_2026_12_23_elevenlabs_fixtures_align_with_spoken_map(
    model: str,
    fixture_rel: str,
    expected_len: int,
):
    """P0: 2026-12-23 ElevenLabs observed fixtures match compiled_text and spoken_offset_map 1-to-1."""
    doc = json.loads((FIXTURES / fixture_rel).read_text(encoding="utf-8"))
    assert doc["observed"] == "2026-12-23"
    assert doc["status"] == 200
    assert doc["content_type"] == "application/json"
    assert len(base64.b64decode(doc["response"]["audio_base64"], validate=True)) == 48

    alignment = doc["response"]["alignment"]
    chars = alignment["characters"]
    assert len(chars) == expected_len
    assert len(alignment["character_start_times_seconds"]) == expected_len
    assert len(alignment["character_end_times_seconds"]) == expected_len

    result = compile_with_spoken_map(_SAMPLE_2026_12_23, model)
    assert "".join(chars) == result.compiled_text
    assert doc["request"]["text"] == result.compiled_text
    for stripped_idx, compiled_idx in result.spoken_offset_map.items():
        assert chars[compiled_idx] == result.stripped_text[stripped_idx]


def test_p0_observed_2026_12_23_fish_s3_pro_fixture_matches_compiled_and_spoken_words():
    """P0: 2026-12-23 OpenRouter fish-audio/s3-pro observed fixture matches compiled input and spoken-only words."""
    doc = json.loads(
        (FIXTURES / "openrouter/fish_s3_pro_markup_words_observed_2026-12-23.json").read_text(encoding="utf-8")
    )
    assert doc["observed"] == "2026-12-23"
    assert doc["status"] == 200
    assert doc["content_type"] == "application/json"
    assert len(base64.b64decode(doc["response"]["audio"], validate=True)) == 48
    assert doc["response"]["media_type"] == "audio/pcm;rate=44100;channels=1"

    result = compile_with_spoken_map(_SAMPLE_2026_12_23, "fish-audio/s3-pro")
    assert doc["request"]["input"] == result.compiled_text
    assert [w["text"] for w in doc["response"]["words"]] == ["Hello", "Watch", "closely", "Done"]


# ---------------------------------------------------------------------------
# model_markup_capabilities (P0)
# ---------------------------------------------------------------------------

_ALL_CUES = ("breath", "sigh", "gasp", "laugh", "chuckle", "cough", "clear-throat")
_ALL_SPANS = ("whisper", "soft", "slow", "fast", "emphasis")


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        pytest.param(
            "google/gemini-3.8-flash-tts",
            MarkupCapabilities(native_pauses=True, cues=_ALL_CUES, spans=()),
            id="P0-caps-gemini-flash",
        ),
        pytest.param(
            "google/gemini-3.8-flash-lite-tts",
            MarkupCapabilities(native_pauses=True, cues=_ALL_CUES, spans=()),
            id="P0-caps-gemini-lite",
        ),
        pytest.param(
            "eleven_flash_v2_5",
            MarkupCapabilities(native_pauses=True, cues=(), spans=()),
            id="P0-caps-eleven-flash",
        ),
        pytest.param(
            "eleven_v4",
            MarkupCapabilities(native_pauses=True, cues=_ALL_CUES, spans=_ALL_SPANS),
            id="P0-caps-eleven-v4",
        ),
        pytest.param(
            "fish-audio/s3-pro",
            MarkupCapabilities(native_pauses=True, cues=_ALL_CUES, spans=_ALL_SPANS),
            id="P0-caps-fish-s3-pro",
        ),
        pytest.param(
            "deepgram-aura-2",
            MarkupCapabilities(native_pauses=False, cues=(), spans=()),
            id="P0-caps-strip-all-deepgram",
        ),
        pytest.param(
            "local-kokoro",
            MarkupCapabilities(native_pauses=False, cues=(), spans=()),
            id="P0-caps-strip-all-local",
        ),
        pytest.param(
            "acme/unmapped-tts",
            MarkupCapabilities(native_pauses=False, cues=(), spans=()),
            id="P0-caps-strip-all-unmapped",
        ),
    ],
)
def test_p0_model_markup_capabilities_reports_dialect_support(
    model: str,
    expected: MarkupCapabilities,
):
    """P0: model_markup_capabilities exposes native pause, cue, and span support per model."""
    assert model_markup_capabilities(model) == expected
