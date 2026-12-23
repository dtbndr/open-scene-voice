import sys
from dataclasses import replace

import pytest

from scenevoice.web import (
    AudioScan,
    PlannedScene,
    ProjectFacts,
    RecordItem,
    RecordRead,
    TimingsRead,
    can_flags,
    collapse_text,
    describe_audio,
    job_availability,
    listen_scenes,
    text_witness,
)

SHA, OTHER = "a" * 64, "b" * 64
SCENE = PlannedScene(1, "T", "Hello  there.\r\nNext\xa0line.")


def item(characters):
    return RecordItem(1, SHA, "v", "m", None, characters)


def timings(sha=SHA, text="Hello there. Next line."):
    return TimingsRead("ok", {1: (sha, text)})


@pytest.mark.parametrize(
    ("raw", "collapsed"),
    [
        ("a  b", "a b"),
        ("  a\tb\r\n\r\nc  ", "a b c"),
        ("a\xa0b\u2028c\u3000d\u0085e", "a b c d e"),
        ("a\x1cb", "a\x1cb"),
        ("", ""),
        ("one", "one"),
    ],
)
def test_text_is_collapsed_by_unicode_white_space_runs_only(raw, collapsed):
    assert collapse_text(raw) == collapsed


def test_a_record_alignment_is_the_witness_by_exact_joined_characters_and_gives_its_text():
    assert text_witness(SCENE, item(SCENE.body), SHA, TimingsRead("none")) == (True, SCENE.body)
    assert text_witness(SCENE, item(SCENE.body + " "), SHA, TimingsRead("none")) == (False, SCENE.body + " ")
    raw = "Hello there.\r\nNext\xa0line."
    assert text_witness(SCENE, item(raw), SHA, TimingsRead("none")) == (False, raw)  # not collapsed


def test_the_alignment_wins_over_a_fresh_line_timings_entry():
    assert text_witness(SCENE, item("other"), SHA, timings()) == (False, "other")


def test_a_fresh_line_timings_entry_is_the_witness_by_the_collapsed_body_without_an_alignment_and_gives_its_text():
    gemini = item(None)
    assert text_witness(SCENE, gemini, SHA, timings()) == (True, "Hello there. Next line.")
    assert text_witness(SCENE, None, SHA, timings()) == (True, "Hello there. Next line.")
    other = "Hello there. Another line."
    assert text_witness(SCENE, gemini, SHA, timings(text=other)) == (False, other)


@pytest.mark.parametrize(
    ("wav_sha", "table"),
    [
        pytest.param(OTHER, timings(), id="entry-for-other-bytes"),
        pytest.param(None, timings(), id="no-wav-hash"),
        pytest.param(SHA, TimingsRead("none"), id="no-file"),
        pytest.param(SHA, TimingsRead("unreadable"), id="unreadable"),
        pytest.param(SHA, TimingsRead("ok", {2: (SHA, "x")}), id="no-entry-for-the-scene"),
    ],
)
def test_a_gemini_scene_never_aligned_or_with_a_stale_entry_has_no_witness(wav_sha, table):
    assert text_witness(SCENE, item(None), wav_sha, table) == (None, None)


SAVE = "Save a script first."
FIX = "Fix the problems in your script first."
STARTED = "Voicing has already started for this project. Choose Voice the rest or Start again."
NOTHING = "Nothing has been voiced yet."
MISMATCH = "What was voiced does not match this script or these settings. Choose Start again."
DIFFER = "One script uses one voice and model. These settings differ from the ones already used."
BEATS_EXIST = "Beats already exist. Choose Redo beats."
NO_BEATS = "There are no beats yet."
VOICE_EVERY = "Voice every scene before this step."
ALL_DONE = "Every scene is already voiced."

SCENES = tuple(PlannedScene(n, f"T{n}", f"Body {n}.") for n in (1, 2, 3))
H = {n: chr(96 + n) * 64 for n in range(1, 10)}
SETTINGS = {"voice": "alloy", "model": "local-http", "instruction": None}


def entry(n, **changes):
    return replace(RecordItem(n, H[n], "alloy", "local-http", None, None), **changes)


def facts(voiced=(), named=None, items=None, record="ok", beats="none", script="ok", scenes=SCENES, timings=None):
    named = tuple(voiced) if named is None else named
    items = tuple(entry(n) for n in voiced) if items is None else items
    return ProjectFacts(
        script, scenes if script == "ok" else (), AudioScan(tuple(named), {n: H[n] for n in voiced}),
        RecordRead(record, items if record == "ok" else ()), timings or TimingsRead("none"), beats,
    )


def flags(all=False, rest=False, restart=False, scene=False, align=False, beats=False, redo=False, pack=False):
    return {"synth": {"all": all, "rest": rest, "restart": restart}, "synth_scene": scene, "align": align, "beats": beats, "beats_redo": redo, "pack": pack}


ALL_VOICED = (1, 2, 3)
ROWS = [
    pytest.param(facts(script="none"), flags(), id="no-script"),
    pytest.param(facts(script="problem"), flags(), id="script-problem"),
    pytest.param(facts(), flags(all=True, restart=True, beats=True), id="script-ok-nothing-voiced"),
    pytest.param(facts((1, 2)), flags(rest=True, restart=True, scene=True, beats=True), id="some-voiced-consistent"),
    pytest.param(facts(ALL_VOICED), flags(restart=True, scene=True, align=True, beats=True, pack=True), id="all-voiced"),
    pytest.param(facts((1, 2), record="none"), flags(restart=True, beats=True), id="voiced-no-record"),
    pytest.param(facts((1, 2), items=(entry(1), entry(2, voice="Zephyr"))), flags(restart=True, beats=True), id="voiced-inconsistent-settings"),
    pytest.param(facts((1, 2), items=(entry(1), entry(2, characters="Edited text."))), flags(restart=True, scene=True, beats=True), id="false-witness-blocks-rest-not-a-single-scene"),
    pytest.param(facts(ALL_VOICED, beats="fresh"), flags(restart=True, scene=True, align=True, redo=True, pack=True), id="all-voiced-beats-fresh"),
    pytest.param(facts((1,), beats="stale"), flags(rest=True, restart=True, scene=True, redo=True), id="beats-stale"),
]


@pytest.mark.parametrize(("project", "expected"), ROWS)
def test_the_can_flags_follow_the_facts(project, expected):
    assert can_flags(project) == expected


@pytest.mark.parametrize(
    ("project", "kind", "mode", "message"),
    [
        pytest.param(facts(script="none"), "synth", "all", SAVE, id="save-first"),
        pytest.param(facts(script="problem"), "synth", "restart", FIX, id="fix-first"),
        pytest.param(facts((1,)), "synth", "all", STARTED, id="all-after-voicing-started"),
        pytest.param(facts(), "synth", "rest", NOTHING, id="rest-nothing-voiced"),
        pytest.param(facts((1,), record="none"), "synth", "rest", MISMATCH, id="rest-no-record"),
        pytest.param(facts((1, 2), items=(entry(1), entry(2, model="x"))), "synth-scene", None, MISMATCH, id="scene-inconsistent"),
        pytest.param(facts(ALL_VOICED), "synth", "rest", ALL_DONE, id="rest-all-voiced"),
        pytest.param(facts((1,)), "align", None, VOICE_EVERY, id="align-partial"),
        pytest.param(facts(beats="stale"), "beats", None, BEATS_EXIST, id="beats-exist-stale"),
        pytest.param(facts(), "beats-redo", None, NO_BEATS, id="redo-without-beats"),
    ],
)
def test_each_refusal_is_its_j12_message(project, kind, mode, message):
    assert job_availability(project, kind, mode) == message


def test_allowed_requests_answer_none_and_restart_needs_only_a_script():
    assert job_availability(facts(), "synth", "restart") is None
    assert job_availability(facts((1, 2), record="none"), "synth", "restart") is None
    assert job_availability(facts(ALL_VOICED, beats="fresh"), "beats-redo") is None


@pytest.mark.parametrize(
    ("requested", "message"),
    [
        pytest.param(dict(SETTINGS), None, id="same-settings"),
        pytest.param({"voice": "Zephyr"}, DIFFER, id="other-voice"),
        pytest.param({"model": "eleven_flash_v2_5"}, DIFFER, id="other-model"),
        pytest.param({"instruction": "slow"}, DIFFER, id="other-instruction"),
    ],
)
@pytest.mark.parametrize(("kind", "mode"), [("synth", "rest"), ("synth-scene", None)])
def test_settings_that_differ_from_the_recorded_ones_are_refused_for_rest_and_scene(kind, mode, requested, message):
    assert job_availability(facts((1, 2)), kind, mode, requested) == message


def test_a_refusal_of_the_rest_check_wins_over_a_settings_comparison():
    assert job_availability(facts((1,), record="none"), "synth", "rest", {"voice": "Zephyr"}) == MISMATCH


def test_the_flags_call_the_one_availability_function_for_every_kind_and_mode(monkeypatch):
    asked = []
    module = sys.modules["scenevoice.web.can_flags"]
    monkeypatch.setattr(module, "job_availability", lambda *args: asked.append(args[1:]))
    assert can_flags(facts())["pack"] is True  # positive control: the patched function answered None for all
    assert asked == [
        ("synth", "all"), ("synth", "rest"), ("synth", "restart"), ("synth-scene", None), ("align", None),
        ("beats", None), ("beats-redo", None), ("pack", None),
    ]


def test_a_single_scene_needs_the_audio_folder_even_with_a_record():
    voiced = facts((1, 2))
    gone = replace(voiced, audio=AudioScan(voiced.audio.named, voiced.audio.hashes, folder=False))
    assert job_availability(voiced, "synth-scene", None, {}) is None
    assert job_availability(gone, "synth-scene", None, {}) == NOTHING
    assert can_flags(gone)["synth_scene"] is False


# ---------------------------------------------------------------------------
# Markup-aware Review & Align parity (P0/P1)
# ---------------------------------------------------------------------------

_MARKUP_BODY = "{{sigh}} Hello.\n{{pause:800ms}} {{whisper}}Watch closely.{{/whisper}}"
_MARKUP_STRIPPED = "Hello.\nWatch closely."
_MARKUP_COLLAPSED = "Hello. Watch closely."
_MARKUP_V4_COMPILED = "[sighs] Hello.\n[long pause] [whispers] Watch closely."
_MARKUP_SCENE = PlannedScene(1, "T", _MARKUP_BODY)


@pytest.mark.parametrize(
    ("model", "characters", "expected_listened"),
    [
        pytest.param("eleven_v4", _MARKUP_V4_COMPILED, 0, id="P0-native-pause-compiled-reuses-free-record"),
        pytest.param("deepgram-aura-2", _MARKUP_STRIPPED, 0, id="P0-silence-stitched-stripped-reuses-free-record"),
        pytest.param("eleven_v4", _MARKUP_BODY, 1, id="P0-native-pause-raw-markup-mismatch-listens"),
    ],
)
def test_p0_paid_call_without_confirm_listen_scenes_matches_markup_by_model(
    model: str,
    characters: str,
    expected_listened: int,
):
    """P0 (security: paid call without confirm): listen_scenes compares record characters against model-aware expected text."""
    record = RecordRead("ok", (RecordItem(1, SHA, "v", model, None, characters),))
    assert listen_scenes((_MARKUP_SCENE,), record, {1: SHA}) == expected_listened


def test_p0_paid_call_without_confirm_listen_scenes_counts_markup_error_as_listened():
    """P0 (security: paid call without confirm): invalid markup in scene body counts as listened (safe upper bound)."""
    bad_body = "Hello {{unknown}}"
    bad_scene = PlannedScene(1, "T", bad_body)
    record = RecordRead("ok", (RecordItem(1, SHA, "v", "eleven_v4", None, bad_body),))
    assert listen_scenes((bad_scene,), record, {1: SHA}) == 1


@pytest.mark.parametrize(
    ("model", "characters", "expected"),
    [
        pytest.param(
            "eleven_v4",
            _MARKUP_V4_COMPILED,
            (True, _MARKUP_STRIPPED),
            id="P0-record-native-match-returns-stripped-display",
        ),
        pytest.param(
            "deepgram-aura-2",
            _MARKUP_STRIPPED,
            (True, _MARKUP_STRIPPED),
            id="P0-record-stitched-match-returns-stripped-display",
        ),
        pytest.param(
            "eleven_v4",
            "[sighs] Different.",
            (False, "[sighs] Different."),
            id="P0-record-mismatch-returns-raw-characters",
        ),
    ],
)
def test_p0_text_witness_record_markup_matching_and_clean_display(
    model: str,
    characters: str,
    expected: tuple[bool, str],
):
    """P0: text_witness matches synth_record by model dialect and returns stripped spoken text only on match."""
    rec = RecordItem(1, SHA, "v", model, None, characters)
    assert text_witness(_MARKUP_SCENE, rec, SHA, TimingsRead("none")) == expected


def test_p0_text_witness_fresh_line_timings_matches_collapsed_stripped_markup_verbatim():
    """P0: fresh line_timings witness compares against collapsed stripped markup and returns entry[1] verbatim."""
    rec = RecordItem(1, SHA, "v", "google/gemini-3.8-flash-tts", None, None)
    assert text_witness(_MARKUP_SCENE, rec, SHA, timings(text=_MARKUP_COLLAPSED)) == (True, _MARKUP_COLLAPSED)
    assert text_witness(_MARKUP_SCENE, rec, SHA, timings(text="Other text.")) == (False, "Other text.")


def test_p0_describe_audio_unaligned_fallback_strips_markup():
    """P0: describe_audio returns stripped spoken text for voiced scenes with no witness."""
    audio = AudioScan((1,), {1: SHA}, {1: 1.5})
    record = RecordRead("ok", (RecordItem(1, SHA, "v", "google/gemini-3.8-flash-tts", None, None),))
    described = describe_audio((_MARKUP_SCENE,), audio, record, TimingsRead("none"))
    row = described["scenes"][0]
    assert row["text_matches"] is None
    assert row["voiced_text"] == _MARKUP_STRIPPED


def test_p1_text_witness_and_describe_audio_fall_back_on_markup_error_without_raising():
    """P1: MarkupError in scene.body never raises in text_witness or describe_audio; falls back to raw body."""
    bad_body = "Hello  {{unknown}}"
    bad_scene = PlannedScene(1, "T", bad_body)
    rec = RecordItem(1, SHA, "v", "eleven_v4", None, bad_body)
    assert text_witness(bad_scene, rec, SHA, TimingsRead("none")) == (True, bad_body)
    assert text_witness(bad_scene, RecordItem(1, SHA, "v", "google/gemini-3.8-flash-tts", None, None), SHA, timings(text="Hello {{unknown}}")) == (
        True,
        "Hello {{unknown}}",
    )
    audio = AudioScan((1,), {1: SHA}, {1: 1.0})
    described = describe_audio((bad_scene,), audio, RecordRead("ok", ()), TimingsRead("none"))
    assert described["scenes"][0]["voiced_text"] == bad_body
