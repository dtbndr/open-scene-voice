"""Tests for SceneVoice portable markup parser, validator, and clean stripper.

Every test and parametrize row pins a P0/P1 markup contract rule.
"""

from __future__ import annotations

import pytest

from scenevoice.markup import (
    DELIVERY_SPANS,
    VOCAL_CUES,
    CueNode,
    LiteralSegment,
    MarkupError,
    PauseNode,
    RemovedPointCue,
    RemovedSpanDelimiter,
    SpanNode,
    TextNode,
    normalize_segments,
    parse_markup,
    strip_markup,
    strip_nodes,
)

# ---------------------------------------------------------------------------
# Valid parsing (P0/P1)
# ---------------------------------------------------------------------------


def test_p0_plain_text_and_provider_tokens_pass_through_verbatim():
    """P0: Non-{{...}} prose including provider-native [...] and <...> passes through untouched."""
    text = "Hello [sigh] <break time='1s'/> world!"
    assert parse_markup(text) == (TextNode(text),)


def test_p0_literal_brace_escapes_and_non_brace_backslashes():
    """P0: \\{{ -> {{ and \\}} -> }}; backslash before other chars stays literal (Windows paths)."""
    text = r"Use \{{pause\}} in C:\Users\name\script.md and \n literally."
    assert parse_markup(text) == (
        TextNode(r"Use {{pause}} in C:\Users\name\script.md and \n literally."),
    )


@pytest.mark.parametrize(
    ("tag", "expected_ms"),
    [
        pytest.param("{{pause}}", 500, id="P0-pause-default-500ms"),
        pytest.param("{{pause:short}}", 300, id="P0-pause-preset-short"),
        pytest.param("{{pause:medium}}", 500, id="P0-pause-preset-medium"),
        pytest.param("{{pause:long}}", 1000, id="P0-pause-preset-long"),
        pytest.param("{{pause:100ms}}", 100, id="P0-pause-ms-lower-bound"),
        pytest.param("{{pause:3000ms}}", 3000, id="P0-pause-ms-upper-bound"),
        pytest.param("{{pause:0.1s}}", 100, id="P0-pause-s-lower-bound"),
        pytest.param("{{pause:1s}}", 1000, id="P0-pause-s-integer"),
        pytest.param("{{pause:1.5s}}", 1500, id="P0-pause-s-one-decimal"),
        pytest.param("{{pause:0.125s}}", 125, id="P0-pause-s-three-decimals-exact"),
        pytest.param("{{pause:3.0s}}", 3000, id="P0-pause-s-upper-bound"),
    ],
)
def test_p0_valid_pause_syntax_and_boundaries(tag: str, expected_ms: int):
    """P0: Canonical pause presets and exact ms/s forms convert to exact integer ms."""
    assert parse_markup(f"Hi {tag} there.") == (
        TextNode("Hi "),
        PauseNode(expected_ms),
        TextNode(" there."),
    )


@pytest.mark.parametrize(
    "cue",
    [pytest.param(c, id=f"P0-vocal-cue-{c}") for c in sorted(VOCAL_CUES)],
)
def test_p0_all_seven_vocal_cues_parse(cue: str):
    """P0: All 7 canonical Tier 1 vocal cues parse into CueNode."""
    assert len(VOCAL_CUES) == 7
    assert parse_markup(f"{{{{{cue}}}}} Hello.") == (
        CueNode(cue),
        TextNode(" Hello."),
    )


@pytest.mark.parametrize(
    "span",
    [pytest.param(s, id=f"P0-delivery-span-{s}") for s in sorted(DELIVERY_SPANS)],
)
def test_p0_all_five_delivery_spans_parse(span: str):
    """P0: All 5 canonical Tier 2 delivery spans parse into SpanNode."""
    assert len(DELIVERY_SPANS) == 5
    assert parse_markup(f"{{{{{span}}}}}Hello.{{{{/{span}}}}}") == (
        SpanNode(span, (TextNode("Hello."),)),
    )


def test_p0_multiline_delivery_span_parses():
    """P0: Multiline Tier 2 delivery spans are valid."""
    assert parse_markup("{{whisper}}Line 1.\nLine 2.{{/whisper}}") == (
        SpanNode("whisper", (TextNode("Line 1.\nLine 2."),)),
    )


def test_p0_tier1_point_cues_nested_inside_tier2_span():
    """P0: Tier 1 point cues and pauses are valid inside Tier 2 delivery spans."""
    assert parse_markup("{{whisper}}{{sigh}} Run{{pause:short}}!{{/whisper}}") == (
        SpanNode(
            "whisper",
            (CueNode("sigh"), TextNode(" Run"), PauseNode(300), TextNode("!")),
        ),
    )


# ---------------------------------------------------------------------------
# Strict validation & exact 0-based rel_line anchors (P0/P1)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_rel_line"),
    [
        pytest.param("Line 0.\nHello {{sigh", 1, id="P0-unclosed-open-delimiter"),
        pytest.param("Line 0.\nHello {{sigh\n}}", 1, id="P0-newline-inside-tag"),
        pytest.param("Line 0.\nLine 1.\nStray }} here.", 2, id="P0-stray-close-delimiter"),
        pytest.param("Line 0.\n{{unknown}} Hi.", 1, id="P0-unknown-tag"),
        pytest.param("Line 0.\n{{SIGH}} Hi.", 1, id="P0-uppercase-tag"),
        pytest.param("Line 0.\n{{ sigh }} Hi.", 1, id="P0-spaced-tag"),
        pytest.param("Line 0.\n{{}} Hi.", 1, id="P0-empty-tag"),
        pytest.param("Line 0.\n{{/whisper}} Hi.", 1, id="P0-stray-closing-tag"),
        pytest.param("Line 0.\n{{whisper}}Hi\n{{/soft}}", 2, id="P0-mismatched-closing-tag"),
        pytest.param("Line 0.\n{{whisper}}Hi\n{{slow}}now{{/slow}}{{/whisper}}", 2, id="P0-nested-tier2-span"),
        pytest.param("Line 0.\n{{whisper}}Hi\nstill open", 1, id="P0-unclosed-tier2-span"),
        pytest.param("Line 0.\n{{whisper}}\n   {{/whisper}}Hi", 1, id="P0-whitespace-only-tier2-span"),
        pytest.param("Line 0.\n{{whisper}}{{pause}}\n{{/whisper}}Hi", 1, id="P0-cue-only-tier2-span"),
        pytest.param("\n{{pause}}\n{{sigh}}", 1, id="P0-zero-speakable-text-anchored-at-first-tag"),
        pytest.param("   \n\t  ", 0, id="P1-blank-input-without-tags-anchored-at-0"),
    ],
)
def test_p0_strict_validation_rejects_with_exact_rel_line(text: str, expected_rel_line: int):
    """P0: Lexical and structural markup errors return MarkupError with exact 0-based rel_line."""
    result = parse_markup(text)
    assert isinstance(result, MarkupError)
    assert result.rel_line == expected_rel_line
    assert result.message


@pytest.mark.parametrize(
    "bad_tag",
    [
        pytest.param("{{pause:99ms}}", id="P0-pause-below-min-ms"),
        pytest.param("{{pause:3001ms}}", id="P0-pause-above-max-ms"),
        pytest.param("{{pause:0100ms}}", id="P0-pause-leading-zero-ms"),
        pytest.param("{{pause:0.05s}}", id="P0-pause-below-min-s"),
        pytest.param("{{pause:3.1s}}", id="P0-pause-above-max-s"),
        pytest.param("{{pause:00.5s}}", id="P0-pause-leading-zero-s"),
        pytest.param("{{pause:.5s}}", id="P0-pause-bare-leading-dot"),
        pytest.param("{{pause:1.s}}", id="P0-pause-bare-trailing-dot"),
        pytest.param("{{pause:0.1234s}}", id="P0-pause-over-three-decimals"),
        pytest.param("{{pause:+500ms}}", id="P0-pause-signed"),
        pytest.param("{{pause:1e3ms}}", id="P0-pause-scientific"),
        pytest.param("{{pause:500 ms}}", id="P0-pause-internal-space"),
    ],
)
def test_p0_invalid_pause_values_rejected_at_tag_line(bad_tag: str):
    """P0: Out-of-range and malformed pause tags are rejected at the offending tag line."""
    result = parse_markup(f"Line 0.\nLine 1.\nHi {bad_tag} there.")
    assert isinstance(result, MarkupError)
    assert result.rel_line == 2


def test_p1_unicode_line_separators_do_not_shift_rel_line():
    """P1: Lines split strictly on '\\n'; U+2028/U+2029 must not shift rel_line."""
    text = "Line 0\u2028still line 0\u2029still line 0\nLine 1 {{BAD}}"
    result = parse_markup(text)
    assert isinstance(result, MarkupError)
    assert result.rel_line == 1


# ---------------------------------------------------------------------------
# Clean stripping (P0/P1)
# ---------------------------------------------------------------------------


def test_p0_strip_leaves_untouched_lines_verbatim():
    """P0: Lines with no removed tags stay completely untouched (spacing, indentation)."""
    text = "  Keep   double  spaces  \nLine {{pause}} cleaned.\n  Untouched\tend  "
    assert strip_markup(text) == "  Keep   double  spaces  \nLine cleaned.\n  Untouched\tend  "


def test_p0_strip_collapses_hws_only_at_removal_boundary():
    """P0: Collapse ASCII ' '/'\\t' at removal boundary while leaving other spacing untouched."""
    text = "Keep  this  space {{pause}}\t and   that."
    assert strip_markup(text) == "Keep  this  space and   that."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("Wait {{sigh}},", "Wait,", id="P0-punct-comma"),
        pytest.param("Stop {{pause}} .", "Stop.", id="P0-punct-period-both-spaces"),
        pytest.param("(hello {{sigh}})", "(hello)", id="P0-punct-closing-paren"),
        pytest.param("Run {{whisper}}now {{/whisper}}!", "Run now!", id="P0-punct-after-span"),
    ],
)
def test_p0_strip_drops_horizontal_space_before_attaching_punctuation(text: str, expected: str):
    """P0: Drop horizontal space before attaching punctuation .,!?;:)]} at removal boundary."""
    assert strip_markup(text) == expected


def test_p0_strip_point_cue_inserts_space_between_word_chars_only():
    """P0: Removing a point cue inserts ' ' ONLY when it juxtaposes two \\w characters."""
    assert strip_markup("Hello{{pause}}world") == "Hello world"
    assert strip_markup("Hello-{{pause}}world") == "Hello-world"


def test_p0_strip_span_delimiters_never_insert_space():
    """P0: Removing Tier 2 span delimiters never inserts space; author controls spacing."""
    assert strip_markup("{{soft}}ice{{/soft}}{{slow}}cream{{/slow}}") == "icecream"
    assert strip_markup("{{soft}}ice{{/soft}} {{slow}}cream{{/slow}}") == "ice cream"
    assert strip_markup("un{{emphasis}}be{{/emphasis}}lievable") == "unbelievable"


def test_p0_strip_trims_hws_at_line_edges_only_where_tag_sat():
    """P0: Trim leading/trailing hws where a removed tag sat at line start/end."""
    assert strip_markup("  {{pause}}  Hello") == "Hello"
    assert strip_markup("  Hello {{pause}}   ") == "  Hello"


def test_p0_strip_drops_tag_only_lines_and_collapses_redundant_blank_line():
    """P0: Drop tag-only lines; collapse redundant blank line only when dropped sits between blanks."""
    assert strip_markup("Hello.\n\n{{pause}}\n\nWorld.") == "Hello.\n\nWorld."
    assert strip_markup("Hello.\n\n{{pause}}\n{{sigh}}\n\nWorld.") == "Hello.\n\nWorld."
    assert strip_markup("Hello.\n\n\nWorld.") == "Hello.\n\n\nWorld."


def test_p0_strip_preserves_trailing_newline():
    """P0: Preserve trailing '' after final '\\n' as a trailing newline."""
    assert strip_markup("Hello.\n{{pause}}\n") == "Hello.\n"
    assert strip_markup("Hello.\n{{pause}}") == "Hello."


def test_p0_strip_keeps_span_words_and_unescapes_braces():
    """P0: Keep inner spoken words of multiline spans and unescape \\{{ and \\}}."""
    text = "{{whisper}}Say \\{{hi\\}}.\nNext line.{{/whisper}}"
    assert strip_markup(text) == "Say {{hi}}.\nNext line."


def test_p0_strip_nodes_and_normalize_segments_reusable_for_partial_dialect():
    """P0: strip_nodes and normalize_segments support Slice B partial-dialect stripping."""
    parsed = parse_markup("Hi {{sigh}} {{whisper}}there{{/whisper}}.")
    assert not isinstance(parsed, MarkupError)
    assert strip_nodes(parsed) == "Hi there."

    # Partial dialect: keep [sigh] as literal, strip unsupported pause and whisper delimiters.
    segments = [
        LiteralSegment("Hi [sigh] "),
        RemovedPointCue(),
        LiteralSegment(" "),
        RemovedSpanDelimiter(),
        LiteralSegment("there"),
        RemovedSpanDelimiter(),
        LiteralSegment(" ."),
    ]
    assert normalize_segments(segments) == "Hi [sigh] there."


def test_p1_strip_markup_raises_value_error_on_invalid_markup():
    """P1: strip_markup raises ValueError when given invalid markup."""
    with pytest.raises(ValueError):
        strip_markup("Hello {{unknown}}")
