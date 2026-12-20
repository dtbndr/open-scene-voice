"""synth --scene N on an ElevenLabs directory (D14, D21): offline, injected post, no network."""

import json

import pytest
from elevenlabs_scene_helper import (
    BODIES,
    FLASH,
    PREFIX,
    VOICE,
    FakePost,
    el,
    full_run,
    records,
    setup_env,
    synth,
)

from scenevoice.synth.regen_notes import missing_entry_note, missing_record_note

NO_RECORD = PREFIX + "NOTE " + missing_record_note(2)
NO_ENTRY = PREFIX + "NOTE " + missing_entry_note(2)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return setup_env(tmp_path, monkeypatch)


def test_scene_same_settings_updates_only_entry_two_with_plan_neighbours(env, capsys):
    out = full_run(env, capsys)
    before = records(out)
    old_wav = (out / "audio" / "002.wav").read_bytes()
    post = FakePost("success_v4_overshoot.json")
    code, err = synth(capsys, post, *el(FLASH, VOICE, "--scene", "2"))
    assert code == 0 and "NOTE" not in err
    assert len(post.calls) == 1
    assert post.calls[0]["previous_text"] == BODIES[0]
    assert post.calls[0]["next_text"] == BODIES[2]
    assert (out / "audio" / "002.wav").read_bytes() != old_wav
    after = records(out)
    assert after[1]["sha256"] != before[1]["sha256"]
    assert after[1]["alignment"] != before[1]["alignment"]
    assert after[0] == before[0] and after[2] == before[2]
    assert json.dumps(after[0]) == json.dumps(before[0])
    assert json.dumps(after[2]) == json.dumps(before[2])


def test_carried_over_entries_keep_their_serialized_bytes(env, capsys):
    out = full_run(env, capsys)
    before = (out / "synth_record.json").read_text(encoding="utf-8")
    code, err = synth(capsys, FakePost(), *el(FLASH, VOICE, "--scene", "2"))
    assert code == 0, err
    after = (out / "synth_record.json").read_text(encoding="utf-8")
    for ordinal in (1, 3):
        assert block(before, ordinal) == block(after, ordinal) != ""


def block(text, ordinal):
    """The serialized text of one entry, cut at its ordinal line up to the next ordinal line."""
    marker = f'"ordinal": {ordinal},'
    start = text.find(marker)
    nxt = text.find('"ordinal":', start + 1)
    return text[start:nxt if nxt != -1 else len(text)]


def test_last_scene_sends_previous_text_and_no_next_text(env, capsys):
    full_run(env, capsys)
    post = FakePost()
    code, err = synth(capsys, post, *el(FLASH, VOICE, "--scene", "3"))
    assert code == 0, err
    assert post.calls[0]["previous_text"] == BODIES[1]
    assert "next_text" not in post.calls[0]


def test_missing_record_gives_note_and_writes_entry_two_with_alignment(env, capsys):
    out = full_run(env, capsys)
    (out / "synth_record.json").unlink()
    code, err = synth(capsys, FakePost(), *el(FLASH, VOICE, "--scene", "2"))
    assert code == 0 and err.splitlines()[0] == NO_RECORD
    entries = records(out)
    assert [e["ordinal"] for e in entries] == [2]
    assert entries[0]["alignment"]["characters"] and "language" not in entries[0]


def test_unencodable_alignment_character_keeps_wav_and_old_record(env, capsys):
    out = full_run(env, capsys, "success_v4_overshoot.json")
    old_wav = (out / "audio" / "002.wav").read_bytes()
    rec = (out / "synth_record.json").read_bytes()
    post = FakePost("lone_surrogate_character.json")
    code, err = synth(capsys, post, *el(FLASH, VOICE, "--scene", "2"))
    assert code == 1
    assert err.strip().splitlines()[-1] == PREFIX + "FAIL scene 2: could not write synth_record.json"
    assert (out / "audio" / "002.wav").read_bytes() != old_wav
    assert (out / "synth_record.json").read_bytes() == rec


def test_p0_run_synth_elevenlabs_custom_voice_offline_fail_fast_provenance_and_regen_drift(tmp_path):
    # P0: run_synth with eleven_flash_v2_5 + custom:<slug> fails closed offline before out_dir/audio, synth_record.json,
    # or ELEVENLABS_API_KEY checks on unlinked or drifted voice; records elevenlabs_voice_id + voice_ref_sha256 + voice_ref_text:null
    # when linked; and fails closed on --scene N regen when either elevenlabs_voice_id or voice_ref_sha256 drifts.
    import io
    import wave

    from elevenlabs_scene_helper import FIXTURES

    from scenevoice.synth import make_elevenlabs_provider, run_synth
    from scenevoice.voices import (
        ElevenLabsVoiceLink,
        add_voice,
        set_voice_elevenlabs,
        voice_wav_path,
    )

    plan_path = tmp_path / "plan.json"
    plan = {"scenes": [{"ordinal": i + 1, "title": f"t{i}", "body": b} for i, b in enumerate(BODIES)]}
    plan_path.write_text(json.dumps(plan), encoding="utf-8")

    voices_root = tmp_path / "voices"
    src_wav = tmp_path / "alice_src.wav"
    with wave.open(str(src_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x10" * 48000)
    base_env = {"SCENEVOICE_VOICES_DIR": str(voices_root)}
    rec = add_voice("alice", src_wav, transcript="Ignored by ElevenLabs.", env=base_env)

    seen_urls: list[str] = []

    def fake_post(url, headers, body, timeout):
        seen_urls.append(url)
        return (FIXTURES / "success_flash.json").read_bytes()

    def factory(factory_env, model, *, custom_voice=None):
        return make_elevenlabs_provider(factory_env, model, post=fake_post, custom_voice=custom_voice)

    # 1. Unlinked voice fails closed offline BEFORE out_dir/audio, synth_record.json, or ELEVENLABS_API_KEY check.
    out_unlinked = tmp_path / "out_unlinked"
    err_unlinked = io.StringIO()
    code_unlinked = run_synth(
        plan_path, None, base_env, tmp_path / ".env", out_unlinked,
        "custom:alice", FLASH, None, factory, err_unlinked, progress_mode="json",
    )
    assert code_unlinked == 1
    assert json.loads(err_unlinked.getvalue().strip())["kind"] == "invalid_input"
    assert not out_unlinked.exists()
    assert seen_urls == []

    # 2. Linked voice with drifted ref_sha256 fails closed offline BEFORE out_dir/audio or key check.
    set_voice_elevenlabs("alice", ElevenLabsVoiceLink("el_voice_1", "0" * 64), env=base_env)
    out_drifted = tmp_path / "out_drifted"
    err_drifted = io.StringIO()
    code_drifted = run_synth(
        plan_path, None, base_env, tmp_path / ".env", out_drifted,
        "custom:alice", FLASH, None, factory, err_drifted, progress_mode="json",
    )
    assert code_drifted == 1
    assert json.loads(err_drifted.getvalue().strip())["kind"] == "invalid_input"
    assert not out_drifted.exists()
    assert seen_urls == []

    # 3. Linked & synced voice succeeds, posts to elevenlabs.voice_id, and writes conditional elevenlabs_voice_id provenance.
    set_voice_elevenlabs("alice", ElevenLabsVoiceLink("el_voice_1", rec.sha256), env=base_env)
    full_env = {**base_env, "ELEVENLABS_API_KEY": "dummy-eleven-key"}
    out = tmp_path / "out_ok"
    err_ok = io.StringIO()
    code_ok = run_synth(
        plan_path, None, full_env, tmp_path / ".env", out,
        "custom:alice", FLASH, None, factory, err_ok,
    )
    assert code_ok == 0, err_ok.getvalue()
    assert len(seen_urls) == 3
    assert all("/v1/text-to-speech/el_voice_1/with-timestamps" in u for u in seen_urls)
    entries = records(out)
    assert len(entries) == 3
    for e in entries:
        assert e["voice"] == "custom:alice"
        assert e["voice_ref_sha256"] == rec.sha256
        assert e["voice_ref_text"] is None
        assert e["elevenlabs_voice_id"] == "el_voice_1"

    # 4. --scene 2 regen fails closed on elevenlabs_voice_id drift.
    set_voice_elevenlabs("alice", ElevenLabsVoiceLink("el_voice_2", rec.sha256), env=base_env)
    seen_urls.clear()
    err_id_drift = io.StringIO()
    code_id_drift = run_synth(
        plan_path, None, full_env, tmp_path / ".env", out,
        "custom:alice", FLASH, None, factory, err_id_drift, scene=2,
    )
    assert code_id_drift == 1
    assert "elevenlabs_voice_id" in err_id_drift.getvalue()
    assert seen_urls == []

    # 5. --scene 2 regen fails closed on voice_ref_sha256 drift (even if voice_id matches).
    wav_path = voice_wav_path("alice", env=base_env)
    new_wav = wav_path.read_bytes()[:-4] + b"\x01\x02\x03\x04"
    wav_path.write_bytes(new_wav)
    import hashlib
    new_sha = hashlib.sha256(new_wav).hexdigest()
    set_voice_elevenlabs("alice", ElevenLabsVoiceLink("el_voice_1", new_sha), env=base_env)
    err_sha_drift = io.StringIO()
    code_sha_drift = run_synth(
        plan_path, None, full_env, tmp_path / ".env", out,
        "custom:alice", FLASH, None, factory, err_sha_drift, scene=2,
    )
    assert code_sha_drift == 1
    assert "voice_ref_sha256" in err_sha_drift.getvalue()
    assert seen_urls == []
