import json

import pytest
from paths_helper import FIXTURES

from scenevoice.align import TranscriptionError, parse_transcription
from scenevoice.synth import ProviderError

OPENROUTER = FIXTURES / "openrouter"


def _body(words: list[object]) -> bytes:
    return json.dumps({"words": words}).encode()


def _w(word: str, start: object) -> dict[str, object]:
    return {"word": word, "start": start, "end": 1.0}


def test_real_fixture_accepted() -> None:
    result = parse_transcription((OPENROUTER / "whisper_verbose_json.json").read_bytes())
    assert not isinstance(result, str)
    assert len(result) == 36
    assert result[0][1] == pytest.approx(0.24, abs=1e-6)
    assert all(token == token.lower() and " " not in token for token, _ in result)


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        (b"not json", "not JSON"),
        (b"[1]", "object"),
        (b"{}", "words"),
        (b'{"words": []}', "no words array"),
        (_body([1]), "not an object"),
        (_body([{"word": 5, "start": 0}]), "not a string"),
        (_body([{"word": "a"}]), "start"),
        (_body([_w("a", True)]), "start"),
        (_body([_w("a", -0.5)]), "negative"),
        (b'{"words": [{"word": "a", "start": NaN}]}', "finite"),
        (_body([_w("a", 2.0), _w("b", 1.0)]), "decrease"),
        (_body([_w("a", 2.0), _w("...", 3.0), _w("b", 2.5)]), "decrease"),
        (_body([_w("", 0.0)]), "normalisation"),
    ],
)
def test_malformed(body: bytes, fragment: str) -> None:
    result = parse_transcription(body)
    assert isinstance(result, str)
    assert fragment in result


def test_negative_zero_accepted_as_zero() -> None:
    result = parse_transcription(b'{"words": [{"word": "a", "start": -0.0}]}')
    assert result == [("a", 0.0)]


def test_integer_start_accepted() -> None:
    assert parse_transcription(_body([_w(" Hi", 2)])) == [("hi", 2.0)]


def test_equal_consecutive_starts_allowed() -> None:
    result = parse_transcription(_body([_w("a", 1.0), _w("b", 1.0)]))
    assert result == [("a", 1.0), ("b", 1.0)]


def test_internal_whitespace_shares_start() -> None:
    result = parse_transcription(_body([_w(" one two", 1.5), _w("three", 2.0)]))
    assert result == [("one", 1.5), ("two", 1.5), ("three", 2.0)]


def test_punctuation_entry_skipped_but_ordering_checked() -> None:
    assert parse_transcription(_body([_w("a", 1.0), _w(".", 1.5), _w("b", 2.0)])) == [
        ("a", 1.0),
        ("b", 2.0),
    ]


def test_extra_fields_ignored() -> None:
    body = json.dumps(
        {"words": [_w("A.", 0.5)], "duration": "x", "segments": [{"id": 0}, {"id": 0}]}
    ).encode()
    assert parse_transcription(body) == [("a", 0.5)]


def test_transcription_error_shape() -> None:
    error = TranscriptionError(401, "User not found.")
    assert isinstance(error, ProviderError)
    assert error.status == 401
    assert str(error) == "User not found."
    assert TranscriptionError(None, "timed out").status is None


def test_p0_allow_segment_words_flattens_segments_and_prefers_top_level_words() -> None:
    # P0: local-http ASR servers may return words inside segments[].words[]; top-level words[] wins when non-empty.
    segment_only = json.dumps(
        {
            "segments": [
                {"words": None},
                {"words": [_w("Hello", 0.1)]},
                {"words": [_w("world", 0.5)]},
            ]
        }
    ).encode()
    assert parse_transcription(segment_only) == "response has no words array"
    assert parse_transcription(segment_only, allow_segment_words=True) == [("hello", 0.1), ("world", 0.5)]

    empty_top = json.dumps({"words": [], "segments": [{"words": [_w("Hi", 0.2)]}]}).encode()
    assert parse_transcription(empty_top, allow_segment_words=True) == [("hi", 0.2)]

    null_top = json.dumps({"words": None, "segments": [{"words": [_w("Yo", 0.3)]}]}).encode()
    assert parse_transcription(null_top, allow_segment_words=True) == [("yo", 0.3)]

    both = json.dumps({"words": [_w("Top", 0.1)], "segments": [{"words": [_w("Seg", 0.2)]}]}).encode()
    assert parse_transcription(both, allow_segment_words=True) == [("top", 0.1)]


@pytest.mark.parametrize(
    "body",
    [
        json.dumps({"words": "not-a-list", "segments": [{"words": [_w("a", 0.1)]}]}).encode(),
        json.dumps({"segments": "not-a-list"}).encode(),
        json.dumps({"segments": [1]}).encode(),
        json.dumps({"segments": [{"words": "not-a-list"}]}).encode(),
        json.dumps({"segments": [{"words": []}, {"words": None}]}).encode(),
    ],
)
def test_p0_allow_segment_words_rejects_malformed_segments(body: bytes) -> None:
    # P0: invalid top-level words or malformed/empty segments[].words[] are rejected with "response has no words array".
    assert parse_transcription(body, allow_segment_words=True) == "response has no words array"
