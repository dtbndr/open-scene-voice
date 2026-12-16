"""Record hook: entries, seeding, write failures (D21: an unencodable alignment character is a write failure)."""

import hashlib
import json
import os
import sys
import wave

import paths_helper
from wav_helper import make_wav

from scenevoice.cli.main import main
from scenevoice.synth import (
    Alignment,
    ProviderAudio,
    RecordEntry,
    RecordSettings,
    make_elevenlabs_provider,
)
from scenevoice.synth.make_record_hook import make_record_hook
from scenevoice.synth.record_name import RECORD_NAME
from scenevoice.synth.regen_notes import missing_entry_note, missing_record_note
from scenevoice.synth.serialize_record import serialize_record
from scenevoice.synth.settings_mismatch import settings_mismatch
from scenevoice.synth.write_record_file import write_record_file

FIXTURE = paths_helper.FIXTURES / "synth_record_contract_example.json"


ALIGNMENT = Alignment(("H", "i", "."), (0.0, 0.08, 0.16), (0.08, 0.16, 0.2))


def _entry(**overrides):
    fields = dict(
        ordinal=1,
        sha256="a" * 64,
        voice="alloy",
        model="local-http",
        instruction=None,
        alignment=None,
    )
    fields.update(overrides)
    return RecordEntry(**fields)


def _contract_entries():
    return [
        _entry(),
        _entry(
            ordinal=2,
            sha256="b" * 64,
            voice="EXAVITQu4vr4xnSDxMaL",
            model="eleven_flash_v2_5",
            alignment=ALIGNMENT,
        ),
    ]


def test_record_name():
    assert RECORD_NAME == "synth_record.json"


def test_contract_example_bytes_match_fixture():
    assert serialize_record(_contract_entries()) == FIXTURE.read_bytes()


def test_empty_record_bytes():
    assert serialize_record([]) == b'{\n  "scenes": []\n}\n'


DATA = b'{\n  "scenes": []\n}\n'


MESSAGE = "could not write synth_record.json"


def _module():
    return sys.modules["scenevoice.synth.write_record_file"]


def test_creates_file_with_exact_bytes(tmp_path):
    assert write_record_file(tmp_path, DATA) is None
    assert os.listdir(tmp_path) == ["synth_record.json"]
    assert (tmp_path / "synth_record.json").read_bytes() == DATA


def test_replaces_existing_regular_file(tmp_path):
    (tmp_path / "synth_record.json").write_bytes(b"old")
    assert write_record_file(tmp_path, DATA) is None
    assert (tmp_path / "synth_record.json").read_bytes() == DATA
    assert os.listdir(tmp_path) == ["synth_record.json"]


def test_rename_failure_keeps_old_file_and_leaves_no_temp(tmp_path, monkeypatch):
    target = tmp_path / "synth_record.json"
    target.write_bytes(b"old")
    calls = []

    def fake_replace(src, dst):
        calls.append(src)
        raise OSError("boom")

    monkeypatch.setattr(_module().os, "replace", fake_replace)
    assert write_record_file(tmp_path, DATA) == MESSAGE
    assert calls  # positive control: the fake was reached
    assert target.read_bytes() == b"old"
    assert os.listdir(tmp_path) == ["synth_record.json"]


def test_missing_directory_returns_message_not_raises(tmp_path):
    assert write_record_file(tmp_path / "absent", DATA) == MESSAGE


HEAD = "scene 2 settings differ from synth_record.json: "


def entry(voice="V", model="M", instruction=None):
    return RecordEntry(2, "0" * 64, voice, model, instruction, None)


def passed(voice="V", model="M", instruction=None):
    return RecordSettings(voice, model, instruction)


def test_all_equal_is_none():
    assert settings_mismatch(2, entry(instruction="calm"), passed(instruction="calm")) is None


def test_voice_only():
    got = settings_mismatch(2, entry(voice="Callirrhoe"), passed(voice="Charon"))
    assert got == HEAD + 'voice recorded "Callirrhoe", passed "Charon"'


def test_all_three_in_order():
    got = settings_mismatch(
        2,
        entry("A", "C", "x"),
        passed("B", "D", "y"),
    )
    assert got == HEAD + (
        'voice recorded "A", passed "B"; model recorded "C", passed "D"; '
        'instruction recorded "x", passed "y"'
    )


def test_instruction_recorded_none():
    got = settings_mismatch(2, entry(), passed(instruction="calm"))
    assert got == HEAD + 'instruction recorded (none), passed "calm"'


def test_literal_none_text_stays_distinct():
    got = settings_mismatch(2, entry(instruction="(none)"), passed())
    assert got == HEAD + 'instruction recorded "(none)", passed (none)'


def test_line_break_runs_collapse_to_one_space():
    got = settings_mismatch(2, entry(instruction="a\r\nb\n\nc"), passed(instruction="z"))
    assert got == HEAD + 'instruction recorded "a b c", passed "z"'


def test_note_texts():
    assert missing_record_note(2) == (
        "no settings recorded for scene 2 (synth_record.json is missing); settings not checked"
    )
    assert missing_entry_note(2) == (
        "no settings recorded for scene 2 in synth_record.json; settings not checked"
    )


SETTINGS = RecordSettings("alloy", "local-http", None)


EL_FIXTURES = paths_helper.FIXTURES / "elevenlabs"


def read(tmp_path):
    return json.loads((tmp_path / "synth_record.json").read_text())["scenes"]


def seed(n, sha="aa"):
    return RecordEntry(n, sha, "V", "M", "seed", None)


def test_two_scenes_in_order_with_hashes_and_settings(tmp_path):
    hook = make_record_hook(tmp_path, SETTINGS, [])
    wav1, wav2 = make_wav(5), make_wav(9)
    assert hook(1, ProviderAudio("audio/wav", wav1)) is None
    assert hook(2, ProviderAudio("audio/wav", wav2)) is None
    scenes = read(tmp_path)
    assert [s["ordinal"] for s in scenes] == [1, 2]
    assert [s["sha256"] for s in scenes] == [hashlib.sha256(w).hexdigest() for w in (wav1, wav2)]
    for s in scenes:
        assert (s["voice"], s["model"], s["instruction"], s["alignment"]) == (
            "alloy", "local-http", None, None)


def test_alignment_written_as_object(tmp_path):
    al = Alignment(("a", "b"), (0.0, 0.08), (0.08, 0.16))
    hook = make_record_hook(tmp_path, SETTINGS, [])
    assert hook(1, ProviderAudio("audio/wav", make_wav(5), al)) is None
    assert read(tmp_path)[0]["alignment"] == {
        "characters": ["a", "b"],
        "character_start_times_seconds": [0.0, 0.08],
        "character_end_times_seconds": [0.08, 0.16],
    }


def test_seeded_entries_insert_and_replace(tmp_path):
    hook = make_record_hook(tmp_path, SETTINGS, [seed(1), seed(3)])
    wav = make_wav(5)
    assert hook(2, ProviderAudio("audio/wav", wav)) is None
    scenes = read(tmp_path)
    assert [s["ordinal"] for s in scenes] == [1, 2, 3]
    assert scenes[1]["sha256"] == hashlib.sha256(wav).hexdigest()
    assert scenes[0]["instruction"] == "seed" and scenes[2]["instruction"] == "seed"
    assert hook(3, ProviderAudio("audio/wav", wav)) is None
    scenes = read(tmp_path)
    assert [s["ordinal"] for s in scenes] == [1, 2, 3]
    assert scenes[2]["instruction"] is None and scenes[2]["sha256"] == hashlib.sha256(wav).hexdigest()
    assert scenes[0]["instruction"] == "seed" and scenes[1]["instruction"] is None


def test_write_failure_returns_message(tmp_path, monkeypatch):
    calls = []

    def fake(directory, data):
        calls.append(directory)
        return "could not write synth_record.json"

    monkeypatch.setattr(sys.modules["scenevoice.synth.make_record_hook"], "write_record_file", fake)
    hook = make_record_hook(tmp_path, SETTINGS, [])
    assert hook(1, ProviderAudio("audio/wav", make_wav(5))) == "could not write synth_record.json"
    assert calls  # positive control: the fake was called
    assert not (tmp_path / "synth_record.json").exists()


FAILURE = "could not write synth_record.json"


EL_SETTINGS = RecordSettings("EXAVITQu4vr4xnSDxMaL", "eleven_flash_v2_5", None)


GOOD = Alignment(("a", "b"), (0.0, 0.08), (0.08, 0.16))


LONE = Alignment(("\ud83d", "t"), (0.0, 0.1), (0.1, 0.2))


def test_full_run_stops_with_the_write_failure_and_no_traceback(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "dummy-eleven-key")
    plan = {"scenes": [{"ordinal": i, "title": "t", "body": f"Body {i}."} for i in (1, 2, 3)]}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    names = {2: "lone_surrogate_character.json"}
    calls = []

    def post(url, headers, body, timeout):
        calls.append(url)
        return (EL_FIXTURES / names.get(len(calls), "success_flash.json")).read_bytes()

    out = tmp_path / "out"
    code = main(
        ["synth", "plan.json", "--out", str(out), "--voice", "EXAVITQu4vr4xnSDxMaL",
         "--model", "eleven_flash_v2_5"],
        provider_factory=lambda env, m: make_elevenlabs_provider(env, m, post=post))
    captured = capsys.readouterr()
    assert code == 1 and captured.out == ""
    assert f"scenevoice synth: FAIL scene 2: {FAILURE}" in captured.err
    assert "Traceback" not in captured.err
    for n in (1, 2):
        with wave.open(str(out / "audio" / f"00{n}.wav")) as w:
            assert w.getnframes() == 4800
    assert not (out / "audio" / "003.wav").exists()
    scenes = json.loads((out / "synth_record.json").read_text(encoding="utf-8"))["scenes"]
    assert [s["ordinal"] for s in scenes] == [1]
    assert len(calls) == 2


REF_SHA_A = "c" * 64
REF_SHA_B = "d" * 64


def test_p0_serialize_record_custom_voice_provenance_key_set():
    # P0: custom:<slug> entries always serialize voice_ref_sha256 and voice_ref_text (including null); non-custom entries omit both.
    custom_null = _entry(
        ordinal=1,
        voice="custom:alice",
        model="local-kokoro",
        voice_ref_sha256=REF_SHA_A,
        voice_ref_text=None,
    )
    custom_text = _entry(
        ordinal=2,
        voice="custom:bob",
        model="local-custom",
        custom_model="/packs/pocket",
        voice_ref_sha256=REF_SHA_B,
        voice_ref_text="Hello there.",
    )
    non_custom = _entry(
        ordinal=3,
        voice="af_heart",
        model="local-kokoro",
        voice_ref_sha256=REF_SHA_A,
        voice_ref_text="ignored",
    )
    scenes = json.loads(serialize_record([custom_null, custom_text, non_custom]).decode("utf-8"))["scenes"]
    assert set(scenes[0]) == {"ordinal", "sha256", "voice", "model", "instruction", "alignment", "voice_ref_sha256", "voice_ref_text"}
    assert scenes[0]["voice_ref_sha256"] == REF_SHA_A
    assert scenes[0]["voice_ref_text"] is None
    assert set(scenes[1]) == {"ordinal", "sha256", "voice", "model", "instruction", "alignment", "custom_model", "voice_ref_sha256", "voice_ref_text"}
    assert scenes[1]["voice_ref_text"] == "Hello there."
    assert "voice_ref_sha256" not in scenes[2] and "voice_ref_text" not in scenes[2]


def test_p0_settings_mismatch_detects_voice_ref_provenance_drift():
    # P0: settings_mismatch detects drift on voice_ref_sha256 and voice_ref_text (including None vs str).
    rec = RecordEntry(2, "0" * 64, "custom:alice", "local-kokoro", None, None, voice_ref_sha256=REF_SHA_A, voice_ref_text=None)
    same = RecordSettings("custom:alice", "local-kokoro", None, voice_ref_sha256=REF_SHA_A, voice_ref_text=None)
    assert settings_mismatch(2, rec, same) is None

    diff_sha = RecordSettings("custom:alice", "local-kokoro", None, voice_ref_sha256=REF_SHA_B, voice_ref_text=None)
    got_sha = settings_mismatch(2, rec, diff_sha)
    assert got_sha == HEAD + f'voice_ref_sha256 recorded "{REF_SHA_A}", passed "{REF_SHA_B}"'

    diff_text = RecordSettings("custom:alice", "local-kokoro", None, voice_ref_sha256=REF_SHA_A, voice_ref_text="Hello.")
    got_text = settings_mismatch(2, rec, diff_text)
    assert got_text == HEAD + 'voice_ref_text recorded (none), passed "Hello."'


def test_p0_make_record_hook_writes_voice_ref_provenance(tmp_path):
    # P0: make_record_hook forwards voice_ref_sha256 and voice_ref_text from RecordSettings into synth_record.json.
    settings = RecordSettings(
        "custom:alice",
        "local-kokoro",
        None,
        voice_ref_sha256=REF_SHA_A,
        voice_ref_text="Reference transcript.",
    )
    hook = make_record_hook(tmp_path, settings, [])
    assert hook(1, ProviderAudio("audio/wav", make_wav(5))) is None
    scene = read(tmp_path)[0]
    assert scene.get("voice_ref_sha256") == REF_SHA_A
    assert scene.get("voice_ref_text") == "Reference transcript."
