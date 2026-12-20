"""parse_record reads ElevenLabs entries (D14): one validator, exact three keys, no clamp."""

import copy
import json

import paths_helper
import pytest

from scenevoice.synth import (
    RECORD_NAME,
    RecordEntry,
    load_record,
    parse_record,
    serialize_record,
)
from scenevoice.synth.alignment import Alignment, WordAlignment, WordTiming
from scenevoice.validation import Violation

MALFORMED = (
    "synth_record.json is not a valid synth record "
    "(delete it to regenerate without a settings check)"
)


LOCAL = "local-http"


def _entry(ordinal=1, **overrides):
    fields = dict(
        ordinal=ordinal,
        sha256="a" * 64,
        voice="alloy",
        model=LOCAL,
        instruction=None,
        alignment=None,
    )
    fields.update(overrides)
    return RecordEntry(**fields)


def _valid_doc():
    return json.loads(serialize_record((_entry(1), _entry(2, sha256="b" * 64))))


def _dump(doc):
    return json.dumps(doc).encode("utf-8")


def _with_entry(**changes):
    doc = _valid_doc()
    doc["scenes"][0].update(changes)
    return _dump(doc)


def _without_key(key):
    doc = _valid_doc()
    del doc["scenes"][0][key]
    return _dump(doc)


def _assert_malformed(data):
    result = parse_record(data)
    assert isinstance(result, Violation)
    assert result.message == MALFORMED
    assert result.line is None


def test_p1_parse_record_rejects_legacy_language_field():
    # P1: synth_record.json rejects legacy "language" key (even null) after clean-cut retirement.
    doc = {
        "scenes": [
            {
                "ordinal": 1,
                "sha256": "a" * 64,
                "voice": "af_heart",
                "model": "local-kokoro",
                "language": None,
                "instruction": None,
                "alignment": None,
            }
        ]
    }
    _assert_malformed(_dump(doc))


def test_p1_parse_record_accepts_six_field_schema():
    # P1: synth_record.json accepts the exact 6-field schema (no "language" key).
    doc = {
        "scenes": [
            {
                "ordinal": 1,
                "sha256": "a" * 64,
                "voice": "af_heart",
                "model": "local-kokoro",
                "instruction": None,
                "alignment": None,
            }
        ]
    }
    result = parse_record(_dump(doc))
    assert not isinstance(result, Violation)
    assert len(result) == 1
    assert result[0].ordinal == 1


def test_empty_record_parses_to_empty_tuple():
    assert parse_record(serialize_record(())) == ()


def test_valid_record_parses_in_file_order():
    entries = (_entry(1), _entry(2, sha256="b" * 64, instruction="calm"))
    assert parse_record(serialize_record(entries)) == entries


def test_hand_written_record_with_other_whitespace_and_key_order():
    data = (
        b'\t{ "scenes":[{"alignment":null,"instruction":null,'
        b'"model":"local-http","voice":"alloy","sha256":"'
        + b"c" * 64
        + b'","ordinal":3}] }\r\n'
    )
    assert parse_record(data) == (
        _entry(3, sha256="c" * 64, voice="alloy"),
    )


def test_returned_entries_are_a_tuple():
    assert isinstance(parse_record(serialize_record((_entry(),))), tuple)


# P1 (settings-match guard): a malformed synth_record.json is refused before a
# regen can mix settings; one row or two per malformed class.
@pytest.mark.parametrize(
    "data",
    [
        pytest.param(b"\xff\xfe{}", id="not-utf8"),
        pytest.param(serialize_record(()) + b"x", id="trailing-data"),
        pytest.param(b'{"scenes": [NaN]}', id="nan"),
        pytest.param(b"[]", id="top-level-array"),
        pytest.param(b'{"scenes": [], "extra": 1}', id="extra-top-key"),
        pytest.param(b'{"scenes": ["x"]}', id="entry-string"),
    ],
)
def test_document_level_malformed(data):
    _assert_malformed(data)


def test_entry_missing_a_key_is_malformed():
    _assert_malformed(_without_key("sha256"))


def test_entry_with_extra_key_is_malformed():
    _assert_malformed(_with_entry(seed=1))


@pytest.mark.parametrize("ordinal", [0, True, "1"])
def test_bad_ordinal(ordinal):
    _assert_malformed(_with_entry(ordinal=ordinal))


def test_duplicate_or_descending_ordinals_are_malformed():
    doc = _valid_doc()
    doc["scenes"][1]["ordinal"] = 1
    _assert_malformed(_dump(doc))
    doc["scenes"][0]["ordinal"] = 2
    _assert_malformed(_dump(doc))


@pytest.mark.parametrize("sha", ["a" * 63, "A" + "a" * 63, None])
def test_bad_sha256(sha):
    _assert_malformed(_with_entry(sha256=sha))


@pytest.mark.parametrize("voice", ["", None])
def test_bad_voice(voice):
    _assert_malformed(_with_entry(voice=voice))


@pytest.mark.parametrize("model", ["", "unknown"])
def test_bad_model(model):
    _assert_malformed(_with_entry(model=model))


def test_bad_instruction_type():
    _assert_malformed(_with_entry(instruction=False))


def test_literal_none_instruction_is_valid():
    result = parse_record(_with_entry(instruction="(none)"))
    assert isinstance(result, tuple)
    assert result[0].instruction == "(none)"


def test_ordinal_gaps_are_valid():
    doc = _valid_doc()
    doc["scenes"][1]["ordinal"] = 3
    result = parse_record(_dump(doc))
    assert isinstance(result, tuple)
    assert [e.ordinal for e in result] == [1, 3]


EXAMPLE = paths_helper.FIXTURES / "synth_record_contract_example.json"


SHA = "b" * 64


ALIGNMENT = {
    "characters": ["H", "i"],
    "character_start_times_seconds": [0.0, 0.08],
    "character_end_times_seconds": [0.08, 0.16],
}


def entry(**changes):
    base = {
        "ordinal": 1, "sha256": SHA, "voice": "EXAVITQu4vr4xnSDxMaL",
        "model": "eleven_flash_v2_5", "instruction": None,
        "alignment": copy.deepcopy(ALIGNMENT),
    }
    base.update(changes)
    return base


def parse(item):
    return parse_record(json.dumps({"scenes": [item]}).encode())


def is_malformed(result):
    return isinstance(result, Violation) and result.line is None and (
        result.message == "synth_record.json is not a valid synth record "
        "(delete it to regenerate without a settings check)")


def test_valid_entry_carries_alignment_as_tuples_of_floats():
    result = parse(entry())
    assert not isinstance(result, Violation)
    assert result[0].alignment == Alignment(("H", "i"), (0.0, 0.08), (0.08, 0.16))
    assert result[0].instruction is None


def test_contract_example_parses_to_local_and_elevenlabs_entries():
    result = parse_record(EXAMPLE.read_bytes())
    assert not isinstance(result, Violation)
    assert [e.model for e in result] == ["local-http", "eleven_flash_v2_5"]
    assert result[0].alignment is None and result[1].alignment is not None


def test_integer_time_is_accepted_as_float():
    a = {**ALIGNMENT, "character_start_times_seconds": [0, 1]}
    result = parse(entry(alignment=a))
    assert result[0].alignment.character_start_times_seconds == (0.0, 1.0)
    assert all(type(t) is float for t in result[0].alignment.character_start_times_seconds)


def test_times_beyond_any_duration_are_not_clamped():
    a = {**ALIGNMENT, "character_end_times_seconds": [1e6, 2e6]}
    assert parse(entry(alignment=a))[0].alignment.character_end_times_seconds == (1e6, 2e6)


@pytest.mark.parametrize(
    "alignment",
    [
        None,
        {**ALIGNMENT, "extra": []},
        {x: v for x, v in ALIGNMENT.items() if x != "characters"},
        {**ALIGNMENT, "characters": ["H"]},
        {**ALIGNMENT, "character_end_times_seconds": [0.1, -1]},
    ],
    ids=["null", "fourth_key", "missing_key", "unequal", "negative_time"],
)
def test_bad_alignment_is_malformed(alignment):
    assert is_malformed(parse(entry(alignment=alignment)))


def test_retired_gemini_model_is_malformed():
    assert is_malformed(parse(entry(model="gemini-3.8-flash-tts", alignment=None)))


def test_elevenlabs_model_not_in_registry_is_malformed():
    assert is_malformed(parse(entry(model="eleven_v3")))


def _loaded_entry():
    return RecordEntry(1, "a" * 64, "alloy", "local-http", None, None)


def test_absent_file_returns_none(tmp_path):
    assert load_record(tmp_path) is None


def test_valid_file_returns_entries(tmp_path):
    (tmp_path / RECORD_NAME).write_bytes(serialize_record((_loaded_entry(),)))
    assert load_record(tmp_path) == (_loaded_entry(),)


def test_malformed_file_returns_violation(tmp_path):
    (tmp_path / RECORD_NAME).write_bytes(b"{")
    result = load_record(tmp_path)
    assert isinstance(result, Violation)
    assert result.message == MALFORMED
    assert result.line is None


@pytest.mark.parametrize(
    ("overrides", "parses"),
    [
        pytest.param({"instruction": None}, True, id="null-instruction"),
        pytest.param({"instruction": "Speak warmly."}, True, id="string-instruction"),
        pytest.param({"alignment": copy.deepcopy(ALIGNMENT)}, False, id="rejects-alignment"),
    ],
)
def test_p1_local_http_record_entry_validates_by_capabilities(overrides, parses):
    # P1: parse_record validates local-http by ProviderSpec capabilities (accepts instruction, rejects alignment).
    item = {
        "ordinal": 1,
        "sha256": SHA,
        "voice": "alloy",
        "model": "local-http",
        "instruction": None,
        "alignment": None,
        **overrides,
    }
    result = parse(item)
    assert isinstance(result, tuple) is parses
    if parses:
        assert result[0].instruction == item["instruction"]


@pytest.mark.parametrize(
    "item",
    [
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": "en_US-lessac-medium",
                "model": "piper", "instruction": None, "alignment": None,
            },
            id="retired-piper-model",
        ),
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": "af_heart",
                "model": "hf-tts", "instruction": None,
                "alignment": None, "model_ref": "hexgrad/Kokoro-82M",
            },
            id="retired-hf-tts-model-with-model-ref",
        ),
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": "alloy",
                "model": "local-http", "instruction": None,
                "alignment": None, "model_ref": "hexgrad/Kokoro-82M",
            },
            id="model-ref-rejected-on-6-key-schema",
        ),
    ],
)
def test_p1_retired_models_and_model_ref_are_malformed(item):
    # P1: synth_record.json uses the 6-key schema and rejects retired piper/hf-tts models and model_ref.
    assert is_malformed(parse(item))


WORD_ALIGNMENT = {
    "text": "Hello probe.",
    "words": [
        {"text": "Hello", "start": 0, "end": 0.4},
        {"text": "probe", "start": 0.4, "end": 1.2},
    ],
}


def test_p0_parse_record_roundtrips_word_alignment_for_openrouter():
    # P0: synth_record.json serializes and parses WordAlignment strictly for OpenRouter entries (converts int times to float, no clamp).
    item = {
        "ordinal": 1,
        "sha256": SHA,
        "voice": "fish-voice-1",
        "model": "fish-audio/s3-pro:free",
        "instruction": None,
        "alignment": copy.deepcopy(WORD_ALIGNMENT),
    }
    parsed = parse(item)
    assert isinstance(parsed, tuple)
    wa = parsed[0].alignment
    assert wa == WordAlignment(
        text="Hello probe.",
        words=(WordTiming("Hello", 0.0, 0.4), WordTiming("probe", 0.4, 1.2)),
    )
    assert all(type(w.start) is float and type(w.end) is float for w in wa.words)
    assert parse_record(serialize_record(parsed)) == parsed


@pytest.mark.parametrize(
    "bad_alignment",
    [
        pytest.param(ALIGNMENT, id="char-alignment-on-openrouter"),
        pytest.param({**WORD_ALIGNMENT, "extra": 1}, id="extra-top-key"),
        pytest.param({"text": "Hello."}, id="missing-words-key"),
        pytest.param({"text": "   ", "words": WORD_ALIGNMENT["words"]}, id="blank-text"),
        pytest.param({"text": "Hello.", "words": []}, id="empty-words"),
        pytest.param({"text": "Hello.", "words": [{"text": "Hello", "start": 0.0, "end": 0.4, "extra": 1}]}, id="extra-word-key"),
        pytest.param({"text": "Hello.", "words": [{"text": "Hello", "start": True, "end": 0.4}]}, id="bool-start"),
        pytest.param({"text": "Hello.", "words": [{"text": "Hello", "start": -0.1, "end": 0.4}]}, id="negative-start"),
        pytest.param({"text": "Hello.", "words": [{"text": "Hello", "start": 0.5, "end": 0.4}]}, id="end-before-start"),
        pytest.param(
            {
                "text": "One two.",
                "words": [
                    {"text": "One", "start": 0.5, "end": 0.6},
                    {"text": "two", "start": 0.4, "end": 0.7},
                ],
            },
            id="decreasing-start",
        ),
        pytest.param({"text": "Hello.", "words": [{"text": "...", "start": 0.0, "end": 0.4}]}, id="zero-tokens"),
    ],
)
def test_p0_parse_record_rejects_malformed_or_char_alignment_for_openrouter(bad_alignment):
    # P0: OpenRouter entries reject character Alignment and malformed WordAlignment in synth_record.json.
    item = {
        "ordinal": 1,
        "sha256": SHA,
        "voice": "Leda",
        "model": "google/gemini-3.8-flash-tts",
        "instruction": None,
        "alignment": copy.deepcopy(bad_alignment),
    }
    assert is_malformed(parse(item))


@pytest.mark.parametrize(
    ("model", "voice"),
    [
        pytest.param("eleven_flash_v2_5", "EXAVITQu4vr4xnSDxMaL", id="elevenlabs"),
        pytest.param("deepgram-aura-2", "aura-2-thalia-en", id="deepgram"),
        pytest.param("local-kokoro", "af_heart", id="local-starter"),
        pytest.param("local-http", "alloy", id="local-http"),
    ],
)
def test_p0_parse_record_rejects_word_alignment_for_non_openrouter_providers(model, voice):
    # P0: provider scoping rejects WordAlignment for ELEVENLABS, DEEPGRAM, LOCAL_STARTER, and LOCAL_HTTP.
    item = {
        "ordinal": 1,
        "sha256": SHA,
        "voice": voice,
        "model": model,
        "instruction": None,
        "alignment": copy.deepcopy(WORD_ALIGNMENT),
    }
    assert is_malformed(parse(item))


REF_SHA = "c" * 64


@pytest.mark.parametrize(
    ("model", "extra", "expected_custom_model", "expected_ref_text"),
    [
        pytest.param("local-kokoro", {"voice_ref_text": "Reference line."}, None, "Reference line.", id="custom-voice-with-transcript"),
        pytest.param("local-kokoro", {"voice_ref_text": None}, None, None, id="custom-voice-null-transcript"),
        pytest.param(
            "local-custom",
            {"custom_model": "/packs/pocket-fp32", "voice_ref_text": "Ref."},
            "/packs/pocket-fp32",
            "Ref.",
            id="local-custom-with-custom-voice",
        ),
    ],
)
def test_p0_parse_record_accepts_custom_voice_provenance_schema(
    model, extra, expected_custom_model, expected_ref_text
):
    # P0: custom:<slug> entries require exact key-set with voice_ref_sha256 and voice_ref_text (plus custom_model on local-custom).
    item = {
        "ordinal": 1,
        "sha256": SHA,
        "voice": "custom:alice",
        "model": model,
        "instruction": None,
        "alignment": None,
        "voice_ref_sha256": REF_SHA,
        **extra,
    }
    parsed = parse(item)
    assert isinstance(parsed, tuple)
    assert parsed[0] == RecordEntry(
        ordinal=1,
        sha256=SHA,
        voice="custom:alice",
        model=model,
        instruction=None,
        alignment=None,
        custom_model=expected_custom_model,
        voice_ref_sha256=REF_SHA,
        voice_ref_text=expected_ref_text,
    )
    assert parse_record(serialize_record(parsed)) == parsed


@pytest.mark.parametrize(
    "item",
    [
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": "custom:alice",
                "model": "local-kokoro", "instruction": None, "alignment": None,
                "voice_ref_text": None,
            },
            id="custom-voice-missing-sha256",
        ),
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": "custom:alice",
                "model": "local-kokoro", "instruction": None, "alignment": None,
                "voice_ref_sha256": REF_SHA,
            },
            id="custom-voice-missing-text",
        ),
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": "custom:alice",
                "model": "local-kokoro", "instruction": None, "alignment": None,
                "voice_ref_sha256": "BAD", "voice_ref_text": None,
            },
            id="custom-voice-bad-sha256",
        ),
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": "custom:alice",
                "model": "local-kokoro", "instruction": None, "alignment": None,
                "voice_ref_sha256": None, "voice_ref_text": None,
            },
            id="custom-voice-null-sha256",
        ),
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": "custom:alice",
                "model": "local-kokoro", "instruction": None, "alignment": None,
                "voice_ref_sha256": REF_SHA, "voice_ref_text": 123,
            },
            id="custom-voice-non-string-text",
        ),
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": "af_heart",
                "model": "local-kokoro", "instruction": None, "alignment": None,
                "voice_ref_sha256": REF_SHA, "voice_ref_text": None,
            },
            id="non-custom-voice-forbids-provenance-keys",
        ),
        pytest.param(
            {
                "ordinal": 1, "sha256": SHA, "voice": 123,
                "model": "local-kokoro", "instruction": None, "alignment": None,
            },
            id="non-string-voice-returns-malformed-without-error",
        ),
    ],
)
def test_p0_parse_record_rejects_invalid_custom_voice_provenance(item):
    # P0: exact key-set and type validation rejects missing/bad provenance on custom: and forbids provenance on non-custom voices.
    assert is_malformed(parse(item))


def test_p0_parse_record_elevenlabs_custom_voice_conditional_voice_id():
    # P0: elevenlabs_voice_id is required (non-blank printable string) ONLY when spec is ELEVENLABS and voice starts with custom:;
    # omitted by serialize_record and forbidden by parse_record on all other entries.
    good = entry(
        voice="custom:alice",
        voice_ref_sha256=REF_SHA,
        voice_ref_text=None,
        elevenlabs_voice_id="el_voice_42",
    )
    parsed = parse(good)
    assert isinstance(parsed, tuple)
    assert parsed[0].elevenlabs_voice_id == "el_voice_42"
    assert parsed[0].voice_ref_sha256 == REF_SHA
    assert parsed[0].voice_ref_text is None
    serialized = serialize_record(parsed)
    assert json.loads(serialized)["scenes"][0]["elevenlabs_voice_id"] == "el_voice_42"
    assert parse_record(serialized) == parsed

    # Preset ElevenLabs entry omits elevenlabs_voice_id when serialized and forbids it when parsed.
    preset_serialized = json.loads(serialize_record((parse(entry())[0],)))["scenes"][0]
    assert "elevenlabs_voice_id" not in preset_serialized
    assert is_malformed(parse(entry(elevenlabs_voice_id="el_voice_42")))

    # Non-ElevenLabs custom voice forbids elevenlabs_voice_id.
    non_el_custom = {
        "ordinal": 1,
        "sha256": SHA,
        "voice": "custom:alice",
        "model": "local-pocket",
        "instruction": None,
        "alignment": None,
        "voice_ref_sha256": REF_SHA,
        "voice_ref_text": None,
        "elevenlabs_voice_id": "el_voice_42",
    }
    assert is_malformed(parse(non_el_custom))

    # Missing, blank, non-printable, or non-string elevenlabs_voice_id on ElevenLabs custom voice is rejected.
    missing = entry(voice="custom:alice", voice_ref_sha256=REF_SHA, voice_ref_text=None)
    assert is_malformed(parse(missing))
    for bad_id in ("", "   ", "bad\nid", 123, None):
        assert is_malformed(
            parse(
                entry(
                    voice="custom:alice",
                    voice_ref_sha256=REF_SHA,
                    voice_ref_text=None,
                    elevenlabs_voice_id=bad_id,
                )
            )
        )

