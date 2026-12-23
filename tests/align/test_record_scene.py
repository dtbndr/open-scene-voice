import base64
import json

from paths_helper import FIXTURES

from scenevoice.align import SceneTimings, record_scene, split_sentences
from scenevoice.pack import LineTiming
from scenevoice.synth import Alignment, PlanScene, WordAlignment, WordTiming
from scenevoice.synth.make_openrouter_provider import parse_openrouter_response
from scenevoice.synth.parse_elevenlabs_response import parse_elevenlabs_response

SHA = "ab" * 32
MARKED_SAMPLE = "{{sigh}} Hello. {{pause:800ms}} {{whisper}}Watch closely.{{/whisper}} Done."


def _alignment(elements: list[str], starts: list[float]) -> Alignment:
    return Alignment(tuple(elements), tuple(starts), tuple(starts))


def _per_char(body: str) -> Alignment:
    return _alignment(list(body), [i / 10 for i in range(len(body))])


def _scene(body: str, ordinal: int = 1) -> PlanScene:
    return PlanScene(ordinal, "Title", body)


def _timings(result: SceneTimings | str) -> SceneTimings:
    assert isinstance(result, SceneTimings)
    return result


def test_mini_example() -> None:
    alignment = _alignment(
        ["Hi", " there.", " ", "Go", " on."], [0.23999999865889549, 0.5, 1.1, 1.2344, 1.6]
    )
    result = _timings(record_scene(_scene("Hi there. Go on.", 4), SHA, alignment))
    assert result.ordinal == 4
    assert result.sha256 == SHA
    assert result.lines == [LineTiming("Hi there.", 240), LineTiming("Go on.", 1234)]


def test_offset_inside_multi_code_point_element_takes_that_elements_start() -> None:
    alignment = _alignment(["Hi. ", "Go", "od."], [0.1, 0.2, 0.3])
    result = _timings(record_scene(_scene("Hi. Good."), SHA, alignment))
    assert [line.start_ms for line in result.lines] == [100, 200]
    alignment = _alignment(["Hi.", " ", "Go.", " Fine."], [0.1, 0.2, 0.3, 0.4])
    result = _timings(record_scene(_scene("Hi. Go. Fine."), SHA, alignment))
    assert [line.start_ms for line in result.lines] == [100, 300, 400]


def test_empty_elements_are_never_chosen() -> None:
    alignment = _alignment(
        ["", "Hi.", "", " ", "", "Go.", ""], [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7]
    )
    result = _timings(record_scene(_scene("Hi. Go."), SHA, alignment))
    assert [line.start_ms for line in result.lines] == [200, 600]


def test_repeated_sentence_takes_second_start() -> None:
    result = _timings(record_scene(_scene("Yes. Yes."), SHA, _per_char("Yes. Yes.")))
    assert [line.start_ms for line in result.lines] == [0, 500]


def test_crlf_body_offsets_count_the_cr() -> None:
    body = "First line.\r\nSecond line."
    result = _timings(record_scene(_scene(body), SHA, _per_char(body)))
    assert [line.start_ms for line in result.lines] == [0, 1300]


def test_zero_token_sentence_has_null_start() -> None:
    body = "Hello. ... Next."
    result = _timings(record_scene(_scene(body), SHA, _per_char(body)))
    assert [line.text for line in result.lines] == ["Hello.", "...", "Next."]
    assert [line.start_ms for line in result.lines] == [0, None, 1100]


def test_zero_token_sentence_start_is_not_converted() -> None:
    body = "Hello. ... Next."
    starts = [i / 10 for i in range(len(body))]
    starts[7] = 1e306
    result = _timings(record_scene(_scene(body), SHA, _alignment(list(body), starts)))
    assert result.lines[1].start_ms is None


def test_overflow_on_sentence_start_returns_reason() -> None:
    body = "Hi. Go."
    starts = [i / 10 for i in range(len(body))]
    starts[4] = 1e306
    result = record_scene(_scene(body), SHA, _alignment(list(body), starts))
    assert isinstance(result, str)
    assert "\n" not in result
    assert not result.startswith("FAIL ")


def test_overflow_on_non_starting_element_is_ignored() -> None:
    body = "Hi. Go."
    starts = [i / 10 for i in range(len(body))]
    starts[1] = 1e306
    result = _timings(record_scene(_scene(body), SHA, _alignment(list(body), starts)))
    assert [line.start_ms for line in result.lines] == [0, 400]


def test_lines_text_matches_split_sentences() -> None:
    body = "Dr. Smith arrived. He sat down."
    result = _timings(record_scene(_scene(body), SHA, _per_char(body)))
    assert [line.text for line in result.lines] == split_sentences(body)


def test_p0_record_scene_word_alignment_matches_sentences_and_first_word_unheard() -> None:
    # P0: WordAlignment aligns sentences via word_tokens + match_scene, preserving (start_ms, first_word_unheard).
    body = "Hello there. Alpha beta gamma."
    wa = WordAlignment(
        text=body,
        words=(
            WordTiming("Hello", 0.25, 0.5),
            WordTiming("there", 0.5, 0.8),
            # Omit "Alpha" so sentence 2 matches 2/3 words (>= threshold) with first_word_unheard=True.
            WordTiming("beta", 1.2344, 1.5),
            WordTiming("gamma", 1.5, 1.8),
        ),
    )
    result = _timings(record_scene(_scene(body, ordinal=2), SHA, wa))
    assert result.ordinal == 2
    assert result.sha256 == SHA
    assert result.lines == [
        LineTiming("Hello there.", 250, False),
        LineTiming("Alpha beta gamma.", 1234, True),
    ]


def test_p0_record_scene_word_alignment_overflow_returns_one_line_reason() -> None:
    # P0: WordAlignment with start time not representable in ms returns a one-line overflow reason string.
    body = "Hello there."
    wa = WordAlignment(
        text=body,
        words=(
            WordTiming("Hello", 0.0, 0.2),
            WordTiming("there", 1e306, 1e306),
        ),
    )
    result = record_scene(_scene(body), SHA, wa)
    assert isinstance(result, str)
    assert "\n" not in result
    assert not result.startswith("FAIL ")


def _load_eleven_fixture_alignment(rel_path: str, pcm_bytes: int) -> Alignment:
    doc = json.loads((FIXTURES / rel_path).read_text(encoding="utf-8"))
    payload = dict(doc["response"])
    payload["audio_base64"] = base64.b64encode(bytes(pcm_bytes)).decode("ascii")
    audio = parse_elevenlabs_response(json.dumps(payload).encode("utf-8"))
    assert isinstance(audio.alignment, Alignment)
    return audio.alignment


def _load_openrouter_fixture_alignment(rel_path: str, pcm_bytes: int) -> WordAlignment:
    doc = json.loads((FIXTURES / rel_path).read_text(encoding="utf-8"))
    payload = dict(doc["response"])
    payload["audio"] = base64.b64encode(bytes(pcm_bytes)).decode("ascii")
    audio = parse_openrouter_response(
        "application/json",
        json.dumps(payload).encode("utf-8"),
        want_timestamps=True,
        text=doc["request"]["input"],
    )
    assert isinstance(audio.alignment, WordAlignment)
    return audio.alignment


def test_p0_record_scene_eleven_v4_observed_fixture_projects_post_tag_timestamps() -> None:
    # P0: eleven_v4 character alignment projects stripped sentence offsets past compiled tags to exact post-tag starts.
    alignment = _load_eleven_fixture_alignment(
        "elevenlabs/markup_v4_observed_2026-12-23.json", pcm_bytes=249_600
    )
    result = _timings(record_scene(_scene(MARKED_SAMPLE), SHA, alignment, model="eleven_v4"))
    assert result.lines == [
        LineTiming("Hello.", 720),
        LineTiming("Watch closely.", 2896),
        LineTiming("Done.", 4480),
    ]


def test_p0_record_scene_eleven_flash_observed_fixture_projects_post_break_timestamps() -> None:
    # P0: eleven_flash_v2_5 character alignment projects stripped sentence offsets past compiled <break> tags.
    alignment = _load_eleven_fixture_alignment(
        "elevenlabs/markup_flash_observed_2026-12-23.json", pcm_bytes=120_000
    )
    result = _timings(
        record_scene(_scene(MARKED_SAMPLE), SHA, alignment, model="eleven_flash_v2_5")
    )
    assert result.lines == [
        LineTiming("Hello.", 0),
        LineTiming("Watch closely.", 1219),
        LineTiming("Done.", 1962),
    ]


def test_p0_record_scene_fish_s3_pro_observed_fixture_matches_clean_sentences() -> None:
    # P0: fish-audio/s3-pro WordAlignment matches clean stripped sentences and emits clean LineTiming.text.
    alignment = _load_openrouter_fixture_alignment(
        "openrouter/fish_s3_pro_markup_words_observed_2026-12-23.json", pcm_bytes=388_080
    )
    result = _timings(
        record_scene(_scene(MARKED_SAMPLE), SHA, alignment, model="fish-audio/s3-pro")
    )
    assert result.lines == [
        LineTiming("Hello.", 0),
        LineTiming("Watch closely.", 2240),
        LineTiming("Done.", 4080),
    ]


def test_p0_record_scene_word_alignment_stitched_markup_matches_clean_sentences() -> None:
    # P0: WS2 stitched non-native OpenRouter WordAlignment matches clean stripped sentences with merged offsets.
    body = "Hello. {{pause:1000ms}} Watch closely."
    wa = WordAlignment(
        text="Hello. Watch closely.",
        words=(
            WordTiming("Hello", 0.05, 0.45),
            WordTiming("Watch", 1.50, 1.90),
            WordTiming("closely", 1.90, 2.35),
        ),
    )
    result = _timings(record_scene(_scene(body), SHA, wa, model="openai/gpt-audio-mini"))
    assert result.lines == [
        LineTiming("Hello.", 50),
        LineTiming("Watch closely.", 1500),
    ]
