from pathlib import Path

import pytest
from record_helper import (
    RECORD_FILE,
    eleven_entry,
    local_http_entry,
    per_char_alignment,
    sha_of,
    write_record,
)
from wav_helper import make_wav

from scenevoice.align import RecordRouting, SceneTimings, route_record
from scenevoice.synth import PlanScene, SceneWav

BODIES = {1: "Hello there.", 2: "Second one.", 3: "Third one."}


def _scenes(count: int = 3) -> list[PlanScene]:
    return [PlanScene(n, f"T{n}", BODIES[n]) for n in range(1, count + 1)]


def _wavs(count: int = 3) -> list[SceneWav]:
    return [SceneWav(make_wav(frames=10 + n), 10 + n) for n in range(1, count + 1)]


def _eleven(wavs: list[SceneWav], n: int, **kw) -> dict:
    return eleven_entry(n, wavs[n - 1].data, BODIES[n], **kw)


def _route(tmp_path: Path, count: int = 3):
    return route_record(_scenes(count), _wavs(count), tmp_path)


def _routing(result: RecordRouting | str) -> RecordRouting:
    assert isinstance(result, RecordRouting)
    return result


def _fail(result: RecordRouting | str) -> str:
    assert isinstance(result, str)
    return result


def _all_transcribe(routing: RecordRouting, count: int = 3) -> None:
    assert routing.routes == (None,) * count


def test_directory_at_record_name_fails(tmp_path: Path) -> None:
    (tmp_path / RECORD_FILE).mkdir()
    assert RECORD_FILE in _fail(_route(tmp_path))


def test_symlink_to_regular_file_fails(tmp_path: Path) -> None:
    target = tmp_path / "real.json"
    target.write_text('{"scenes": []}')
    (tmp_path / RECORD_FILE).symlink_to(target)
    assert RECORD_FILE in _fail(_route(tmp_path))


def test_dangling_symlink_fails(tmp_path: Path) -> None:
    (tmp_path / RECORD_FILE).symlink_to(tmp_path / "nowhere.json")
    assert RECORD_FILE in _fail(_route(tmp_path))


def test_absent_file_transcribes_all_with_no_file_flag(tmp_path: Path) -> None:
    routing = _routing(_route(tmp_path))
    _all_transcribe(routing)
    assert routing.no_file is True
    assert routing.mismatched == ()


@pytest.mark.parametrize(
    "text",
    ["not json", '{"scenes": [{"ordinal": 1}]}', '{"other": []}'],
)
def test_malformed_record_fails_without_synth_hint(tmp_path: Path, text: str) -> None:
    (tmp_path / RECORD_FILE).write_text(text)
    message = _fail(_route(tmp_path))
    assert RECORD_FILE in message
    assert "delete" not in message
    assert "--scene" not in message


def test_unknown_model_is_malformed(tmp_path: Path) -> None:
    wavs = _wavs()
    entry = local_http_entry(1, wavs[0].data)
    entry["model"] = "no-such-model"
    write_record(tmp_path, entry)
    message = _fail(_route(tmp_path))
    assert RECORD_FILE in message
    assert "--scene" not in message


def test_empty_record_transcribes_all(tmp_path: Path) -> None:
    write_record(tmp_path)
    routing = _routing(_route(tmp_path))
    _all_transcribe(routing)
    assert routing.no_file is False
    assert routing.no_file is False


def test_out_of_plan_entry_with_bad_sha_is_ignored_in_eleven_pack(
    tmp_path: Path,
) -> None:
    wavs = _wavs(2)
    write_record(
        tmp_path,
        _eleven(wavs, 1),
        _eleven(wavs, 2),
        eleven_entry(9, b"x", "Nine.", sha256="f" * 64),
    )
    routing = _routing(_route(tmp_path, 2))
    assert all(isinstance(r, SceneTimings) for r in routing.routes)


def test_missing_entry_in_eleven_pack_fails_naming_scene(tmp_path: Path) -> None:
    wavs = _wavs()
    write_record(tmp_path, _eleven(wavs, 1), _eleven(wavs, 3))
    message = _fail(_route(tmp_path))
    assert RECORD_FILE in message
    assert "scene 2" in message
    assert "synth --scene 2" in message


def test_sha_mismatch_fails_naming_scene(tmp_path: Path) -> None:
    wavs = _wavs()
    write_record(
        tmp_path, _eleven(wavs, 1), _eleven(wavs, 2, sha256="0" * 64), _eleven(wavs, 3)
    )
    message = _fail(_route(tmp_path))
    assert RECORD_FILE in message
    assert "scene 2" in message
    assert "synth --scene 2" in message


def test_characters_differing_by_one_extra_char_transcribe_with_note(
    tmp_path: Path,
) -> None:
    wavs = _wavs()
    write_record(
        tmp_path,
        _eleven(wavs, 1),
        eleven_entry(2, wavs[1].data, BODIES[2] + "!"),
        _eleven(wavs, 3),
    )
    routing = _routing(_route(tmp_path))
    assert routing.mismatched == (2,)
    assert routing.routes[1] is None
    # scenes 1 and 3 are unaffected: positive control that the record was accepted
    assert isinstance(routing.routes[0], SceneTimings)
    assert isinstance(routing.routes[2], SceneTimings)
    assert routing.no_file is False


def test_crlf_body_against_lf_record_transcribes_with_note(tmp_path: Path) -> None:
    wavs = _wavs(1)
    scenes = [PlanScene(1, "T", "One.\r\nTwo.")]
    write_record(tmp_path, eleven_entry(1, wavs[0].data, "One.\nTwo."))
    routing = _routing(route_record(scenes, wavs, tmp_path))
    assert routing.routes == (None,)
    assert routing.mismatched == (1,)


def test_matching_entry_takes_record_timings(tmp_path: Path) -> None:
    wavs = _wavs()
    write_record(tmp_path, _eleven(wavs, 1), _eleven(wavs, 2), _eleven(wavs, 3))
    routing = _routing(_route(tmp_path))
    assert routing.mismatched == ()
    assert routing.no_file is False
    for n, timings in enumerate(routing.routes, start=1):
        assert isinstance(timings, SceneTimings)
        assert timings.ordinal == n
        assert timings.sha256 == sha_of(wavs[n - 1].data)
        assert [line.start_ms for line in timings.lines] == [0]


def test_overflow_on_record_scene_fails_naming_scene(tmp_path: Path) -> None:
    wavs = _wavs(2)
    big = per_char_alignment(BODIES[2])
    big["character_start_times_seconds"][0] = 1e306
    write_record(tmp_path, _eleven(wavs, 1), _eleven(wavs, 2, alignment=big))
    message = _fail(_route(tmp_path, 2))
    assert RECORD_FILE in message
    assert "scene 2" in message


def test_overflow_value_on_mismatched_scene_does_not_fail(tmp_path: Path) -> None:
    wavs = _wavs(2)
    big = per_char_alignment(BODIES[2] + "!")
    big["character_start_times_seconds"][0] = 1e306
    write_record(
        tmp_path, _eleven(wavs, 1), eleven_entry(2, wavs[1].data, "", alignment=big)
    )
    routing = _routing(_route(tmp_path, 2))
    assert routing.mismatched == (2,)
    assert routing.routes[1] is None
    assert isinstance(routing.routes[0], SceneTimings)


def test_first_failing_scene_missing_before_later_mismatch(tmp_path: Path) -> None:
    wavs = _wavs()
    write_record(tmp_path, _eleven(wavs, 1), _eleven(wavs, 3, sha256="0" * 64))
    assert "scene 2" in _fail(_route(tmp_path))


def test_first_failing_scene_overflow_before_later_missing(tmp_path: Path) -> None:
    """Mutation: computing overflow in a second pass after routing all scenes reports scene 2."""
    wavs = _wavs(2)
    big = per_char_alignment(BODIES[1])
    big["character_start_times_seconds"][0] = 1e306
    write_record(
        tmp_path, _eleven(wavs, 1, alignment=big), eleven_entry(3, b"x", "Third one.")
    )
    message = _fail(_route(tmp_path, 2))
    assert "scene 1" in message
    assert "scene 2" not in message


def test_sha_mismatch_wins_over_character_mismatch(tmp_path: Path) -> None:
    """Order (e) before (f). Mutation: checking characters before sha makes this scene transcribe."""
    wavs = _wavs(1)
    write_record(
        tmp_path, eleven_entry(1, wavs[0].data, BODIES[1] + "!", sha256="0" * 64)
    )
    message = _fail(route_record(_scenes(1), wavs, tmp_path))
    assert "scene 1" in message
    assert "synth --scene 1" in message


def test_character_mismatch_is_transcribed_not_taken_from_record(
    tmp_path: Path,
) -> None:
    """Order (f) before (g). Mutation: skipping (f) calls record_scene, which raises IndexError."""
    wavs = _wavs(1)
    write_record(tmp_path, eleven_entry(1, wavs[0].data, "Hello"))
    routing = _routing(route_record(_scenes(1), wavs, tmp_path))
    assert routing.routes == (None,)
    assert routing.mismatched == (1,)


def test_missing_entry_never_reaches_hash_comparison(tmp_path: Path) -> None:
    """Order (c) first. Mutation: reading entry.sha256 before the missing check raises
    AttributeError/KeyError (a test error, not a FAIL line); the assertion fails either way."""
    wavs = _wavs()
    write_record(tmp_path, _eleven(wavs, 1), _eleven(wavs, 3))
    assert "scene 2" in _fail(_route(tmp_path))


def _openrouter_word_entry(ordinal: int, wav_bytes: bytes, text: str, words: list[dict]) -> dict:
    return {
        "ordinal": ordinal,
        "sha256": sha_of(wav_bytes),
        "voice": "fish-voice-1",
        "model": "fish-audio/s3-pro:free",
        "instruction": None,
        "alignment": {"text": text, "words": words},
    }


def test_p0_route_record_openrouter_word_alignment_fresh_and_stale(tmp_path: Path) -> None:
    # P0: fresh OpenRouter WordAlignment routes to from_record (SceneTimings); stale script routes to mismatched.
    wavs = _wavs(2)
    write_record(
        tmp_path,
        _openrouter_word_entry(
            1,
            wavs[0].data,
            BODIES[1],
            [{"text": "Hello", "start": 0.1, "end": 0.3}, {"text": "there", "start": 0.3, "end": 0.6}],
        ),
        _openrouter_word_entry(
            2,
            wavs[1].data,
            BODIES[2] + " edited",
            [{"text": "Second", "start": 1e306, "end": 1e306}],
        ),
    )
    routing = _routing(_route(tmp_path, 2))
    assert routing.no_file is False
    assert isinstance(routing.routes[0], SceneTimings)
    assert [line.start_ms for line in routing.routes[0].lines] == [100]
    assert routing.routes[1] is None
    assert routing.mismatched == (2,)


def test_p0_route_record_invalid_markup_returns_clean_error(tmp_path: Path) -> None:
    # P0: direct caller of route_record with invalid markup fails cleanly instead of raising ValueError.
    wavs = _wavs(1)
    scenes = [PlanScene(1, "T1", "{{bogus}} Hello.")]
    write_record(tmp_path, eleven_entry(1, wavs[0].data, "Hello."))
    message = _fail(route_record(scenes, wavs, tmp_path))
    assert message.startswith("scene 1: ")
    assert "\n" not in message


def test_p0_route_record_reuses_marked_up_native_and_stitched_records(tmp_path: Path) -> None:
    # P0: route_record matches compiled text for native models and stripped text for non-native stitched records,
    # passing model into record_scene so clean stripped lines and projected timestamps are emitted.
    body = "{{sigh}} Hello. {{pause:800ms}} {{whisper}}Watch closely.{{/whisper}} Done."
    wavs = [SceneWav(make_wav(frames=10 + n), 10 + n) for n in range(1, 5)]
    scenes = [PlanScene(n, f"T{n}", body) for n in range(1, 5)]
    flash_compiled = 'Hello. <break time="0.8s" /> Watch closely. Done.'
    v4_compiled = "[sighs] Hello. [long pause] [whispers] Watch closely. [normal] Done."
    fish_compiled = "[sigh] Hello. [long pause] <whisper>Watch closely.</whisper> Done."
    stitched_stripped = "Hello. Watch closely. Done."
    words = [
        {"text": "Hello", "start": 0.0, "end": 0.4},
        {"text": "Watch", "start": 1.2, "end": 1.6},
        {"text": "closely", "start": 1.6, "end": 2.0},
        {"text": "Done", "start": 2.5, "end": 2.8},
    ]
    write_record(
        tmp_path,
        eleven_entry(1, wavs[0].data, flash_compiled, model="eleven_flash_v2_5"),
        eleven_entry(2, wavs[1].data, v4_compiled, model="eleven_v4"),
        {
            "ordinal": 3,
            "sha256": sha_of(wavs[2].data),
            "voice": "fish-voice-1",
            "model": "fish-audio/s3-pro",
            "instruction": None,
            "alignment": {"text": fish_compiled, "words": words},
        },
        {
            "ordinal": 4,
            "sha256": sha_of(wavs[3].data),
            "voice": "alloy",
            "model": "openai/gpt-audio-mini",
            "instruction": None,
            "alignment": {"text": stitched_stripped, "words": words},
        },
    )
    routing = _routing(route_record(scenes, wavs, tmp_path))
    assert routing.mismatched == ()
    for idx, timings in enumerate(routing.routes):
        assert isinstance(timings, SceneTimings), f"scene {idx + 1} did not reuse record"
        assert [line.text for line in timings.lines] == ["Hello.", "Watch closely.", "Done."]
    # Verify eleven_v4 projected past "[sighs] " (offset 8 -> 800ms under per_char_alignment's i/10s).
    v4_timings = routing.routes[1]
    assert isinstance(v4_timings, SceneTimings)
    assert [line.start_ms for line in v4_timings.lines] == [800, 3900, 6300]


@pytest.mark.parametrize(
    ("model", "stored_text", "edited_body", "is_word_alignment"),
    [
        pytest.param(
            "eleven_v4",
            "Hello. [pause] Done.",
            "Hello. {{pause:700ms}} Done.",
            False,
            id="v4-equivalent-coarse-pause",
        ),
        pytest.param(
            "openai/gpt-audio-mini",
            "Hello. Done.",
            "Hello. {{pause:900ms}} Done.",
            True,
            id="non-native-stitched-pause-edit",
        ),
    ],
)
def test_p0_route_record_equivalent_stored_text_boundary_reuses_timings(
    tmp_path: Path,
    model: str,
    stored_text: str,
    edited_body: str,
    is_word_alignment: bool,
) -> None:
    # P0: edits leaving stored record text unchanged reuse existing-WAV timings until re-synth.
    wavs = _wavs(1)
    scenes = [PlanScene(1, "T1", edited_body)]
    if is_word_alignment:
        entry = {
            "ordinal": 1,
            "sha256": sha_of(wavs[0].data),
            "voice": "alloy",
            "model": model,
            "instruction": None,
            "alignment": {
                "text": stored_text,
                "words": [
                    {"text": "Hello", "start": 0.0, "end": 0.4},
                    {"text": "Done", "start": 1.0, "end": 1.4},
                ],
            },
        }
    else:
        entry = eleven_entry(1, wavs[0].data, stored_text, model=model)
    write_record(tmp_path, entry)
    routing = _routing(route_record(scenes, wavs, tmp_path))
    assert routing.mismatched == ()
    assert isinstance(routing.routes[0], SceneTimings)
    assert [line.text for line in routing.routes[0].lines] == ["Hello.", "Done."]


@pytest.mark.parametrize(
    ("model", "stored_text", "edited_body", "is_word_alignment"),
    [
        pytest.param(
            "eleven_flash_v2_5",
            'Hello. <break time="0.8s" /> Done.',
            "Hello. {{pause:800ms}} Changed.",
            False,
            id="flash-prose-edit",
        ),
        pytest.param(
            "eleven_flash_v2_5",
            'Hello. <break time="0.8s" /> Done.',
            "Hello. {{pause:2000ms}} Done.",
            False,
            id="flash-pause-duration-edit",
        ),
        pytest.param(
            "eleven_v4",
            "Hello. [pause] Done.",
            "Hello. {{pause:2000ms}} Done.",
            False,
            id="v4-short-to-long-pause-edit",
        ),
        pytest.param(
            "eleven_v4",
            "Hello. Done.",
            "Hello. {{whisper}}Done.{{/whisper}}",
            False,
            id="v4-added-whisper-span",
        ),
        pytest.param(
            "fish-audio/s3-pro",
            "[sigh] Hello. [pause] Done.",
            "{{sigh}} Hello. {{pause:2000ms}} Done.",
            True,
            id="fish-compiled-markup-edit",
        ),
    ],
)
def test_security_paid_call_without_confirm_route_record_compiled_markup_edit_mismatches(
    tmp_path: Path,
    model: str,
    stored_text: str,
    edited_body: str,
    is_word_alignment: bool,
) -> None:
    # P0 / Security (paid call without confirm): prose or compiled-markup edits that change stored record text
    # mark the scene mismatched so bare align fails closed before key reads or paid transcription.
    wavs = _wavs(1)
    scenes = [PlanScene(1, "T1", edited_body)]
    if is_word_alignment:
        entry = {
            "ordinal": 1,
            "sha256": sha_of(wavs[0].data),
            "voice": "fish-voice-1",
            "model": model,
            "instruction": None,
            "alignment": {
                "text": stored_text,
                "words": [
                    {"text": "Hello", "start": 0.0, "end": 0.4},
                    {"text": "Done", "start": 1.0, "end": 1.4},
                ],
            },
        }
    else:
        entry = eleven_entry(1, wavs[0].data, stored_text, model=model)
    write_record(tmp_path, entry)
    routing = _routing(route_record(scenes, wavs, tmp_path))
    assert routing.routes == (None,)
    assert routing.mismatched == (1,)
