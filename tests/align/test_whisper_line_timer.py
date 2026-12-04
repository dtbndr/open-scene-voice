"""The local line timer over a fake `whisper-cli` (WS60 slice B). No real tool or model is used."""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from tools_helper import fake_whisper_tools

from scenevoice.align.whisper_line_timer import make_whisper_aligner
from scenevoice.progress import Failure
from scenevoice.synth import PlanScene, SceneWav
from scenevoice.synth.pcm_to_wav import pcm_to_wav

# whisper.cpp 1.9.6 base.en, observed 2026-12-03; argv and `say` input are in the .txt beside it.
RECORDED = Path(__file__).parents[1] / "fixtures" / "whisper" / "base_en_2026-12-03.json"
BODY = (
    "Welcome to the corner café, where the morning starts early. The owner is a naïve optimist. "
    "She opens the doors at six and counts the cups twice. Nobody expected the Zürich delegation to arrive. "
    "They ordered crème brûlée, jalapeño soup, and a piñata. Après that, the façade of calm cracked a little. "
    "By noon the queue reached the old fountain, and the baker had run out of flour. "
    "So she wrote a short sign, hung it in the window, and went to find more. "
    "That is the whole story for today. Thank you for listening, and see you next time."
)
WAV = SceneWav(pcm_to_wav(bytes(48000)), 24000)


def time_scene(tmp_path, transcript: bytes, body: str):
    environ = fake_whisper_tools(tmp_path, transcript)
    project = tmp_path / "project"
    project.mkdir()
    return make_whisper_aligner(environ, project)(PlanScene(1, "T", body), WAV), project


def transcript(*segments: tuple[bytes, int]) -> bytes:
    """The shape whisper-cli writes; texts are raw bytes so a character can be cut in two."""
    entries = [b'{"offsets": {"from": %d, "to": %d}, "text": "%s"}' % (ms, ms, text) for text, ms in segments]
    return b'{"transcription": [' + b", ".join(entries) + b"]}"


def test_recorded_whisper_milliseconds_become_line_starts_p1_wrong_units_give_silent_wrong_markers(tmp_path):
    result, project = time_scene(tmp_path, RECORDED.read_bytes(), BODY)
    assert not isinstance(result, Failure), result
    assert result.sha256 == hashlib.sha256(WAV.data).hexdigest()
    assert [line.start_ms for line in result.lines] == [
        0, 6790, 14080, 20440, 25300, 31300, 38600, 45840, 50310, 52680,
    ]  # each is that word's `offsets.from` in the fixture
    # security criterion (write outside the project): run files live inside DIR and are removed
    argv = (tmp_path / "whisper_argv").read_text()
    assert str(project / ".sv-run-") in argv and list(project.iterdir()) == []
    words = RECORDED.read_bytes()
    assert json.loads(words)["transcription"][0]["text"] == ""  # the empty token the timer must skip


def test_a_character_cut_between_two_pieces_still_times_the_line_p1(tmp_path):
    # P1: word-level splitting may leave invalid UTF-8 (synthetic: the real run showed none); pieces without a
    # leading space belong to the previous word, which keeps its start
    cut = transcript((b" Menu", 100), (b" caf\xc3", 1200), (b"\xa9", 1500), (b" open", 2000), (b"s.", 2100))
    result, _ = time_scene(tmp_path, cut, "Menu café. Opens.")
    assert not isinstance(result, Failure), result
    assert [line.start_ms for line in result.lines] == [100, 2000]


def test_p0_the_local_timer_carries_the_first_word_flag_so_a_late_marker_is_not_silent(tmp_path):
    result, _ = time_scene(tmp_path, transcript((b" menu", 300), (b" open.", 900)), "Our menu open.")
    assert not isinstance(result, Failure), result
    assert [asdict(line) for line in result.lines] == [
        {"text": "Our menu open.", "start_ms": 300, "first_word_unheard": True}
    ]


def test_no_spoken_word_heard_is_a_plain_local_failure_p1_never_silent_null_markers(tmp_path):
    # P1: empty tokens, bare punctuation and non-speech marks (split across tokens) are not words;
    # kind "other" so the web never words it as a provider or quota problem
    marks = transcript((b"", 0), (b" [BLANK_AUDIO]", 0), (b" (creepy", 900), (b" music)", 1400), (b".", 2000))
    result, project = time_scene(tmp_path, marks, "The music is creepy.")
    assert isinstance(result, Failure) and result.kind == "other"
    assert str(result) == "whisper-cli heard no words in this audio"
    assert list(project.iterdir()) == []
