"""CLI wiring for synth markup compilation, buffered NOTE warnings, --strict-markup, and ElevenLabs neighbours."""

import json

from paths_helper import FIXTURES
from wav_helper import make_wav

from scenevoice.cli.main import main
from scenevoice.synth import (
    ELEVENLABS_ENV_NAMES,
    Alignment,
    ProviderAudio,
    make_elevenlabs_provider,
)

ELEVEN = FIXTURES / "elevenlabs"
VOICE = "EXAVITQu4vr4xnSDxMaL"
FLASH = "eleven_flash_v2_5"
V4 = "eleven_v4"
AUDIO = ProviderAudio("audio/wav", make_wav(), Alignment(("a",), (0.0,), (0.1,)))


def _write_plan(tmp_path, bodies):
    plan = tmp_path / "plan.json"
    scenes = [{"ordinal": i + 1, "title": f"t{i + 1}", "body": b} for i, b in enumerate(bodies)]
    plan.write_text(json.dumps({"scenes": scenes}), encoding="utf-8")
    return plan


def test_p0_cli_strict_markup_wiring_blocks_provider_and_default_compiles(tmp_path, monkeypatch, capsys):
    # P0: --strict-markup wires through cli/synth -> run_synth -> run_preflight and blocks provider calls;
    # default mode compiles markup into ProviderRequest.body and emits a NOTE.
    monkeypatch.chdir(tmp_path)
    for name in ELEVENLABS_ENV_NAMES:
        monkeypatch.setenv(name, "dummy-eleven-key")
    plan = _write_plan(tmp_path, ["Hello {{pause:500ms}} {{sigh}} world."])

    strict_calls = []
    out_strict = tmp_path / "out_strict"
    code_strict = main(
        ["synth", str(plan), "--out", str(out_strict), "--voice", VOICE, "--model", FLASH, "--strict-markup"],
        provider_factory=lambda env, model: lambda req: strict_calls.append(req) or AUDIO,
    )
    err_strict = capsys.readouterr().err
    assert code_strict == 1
    assert "FAIL" in err_strict and FLASH in err_strict and "scene 1" in err_strict and "sigh" in err_strict
    assert strict_calls == []
    assert not out_strict.exists()

    # Positive control: default mode (no --strict-markup) succeeds, sends compiled body, and emits NOTE.
    default_calls = []
    out_ok = tmp_path / "out_ok"
    code_ok = main(
        ["synth", str(plan), "--out", str(out_ok), "--voice", VOICE, "--model", FLASH],
        provider_factory=lambda env, model: lambda req: default_calls.append(req) or AUDIO,
    )
    err_ok = capsys.readouterr().err
    assert code_ok == 0, err_ok
    assert [r.body for r in default_calls] == ['Hello <break time="0.5s" /> world.']
    assert "scenevoice synth: NOTE " in err_ok and "sigh" in err_ok


def test_p1_cli_markup_notes_in_json_progress_and_silent_on_failed_preflight(tmp_path, monkeypatch, capsys):
    # P1: markup NOTE warnings emit as JSON note events under --progress json and never emit on failed preflight.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "dummy-eleven-key")
    plan = _write_plan(tmp_path, ["Hello {{sigh}} world."])

    code = main(
        [
            "synth", str(plan), "--out", str(tmp_path / "out_json"),
            "--voice", VOICE, "--model", FLASH, "--progress", "json",
        ],
        provider_factory=lambda env, model: lambda req: AUDIO,
    )
    err = capsys.readouterr().err
    assert code == 0, err
    events = [json.loads(line) for line in err.splitlines()]
    note_events = [e for e in events if e["event"] == "note"]
    assert len(note_events) == 1
    assert note_events[0]["command"] == "synth"
    assert FLASH in note_events[0]["message"] and "sigh" in note_events[0]["message"]

    # Failed preflight (missing key) under --progress json emits zero note events before fail.
    monkeypatch.delenv("ELEVENLABS_API_KEY")
    code_fail = main(
        [
            "synth", str(plan), "--out", str(tmp_path / "out_fail"),
            "--voice", VOICE, "--model", FLASH, "--progress", "json",
        ],
        provider_factory=lambda env, model: lambda req: AUDIO,
    )
    err_fail = capsys.readouterr().err
    assert code_fail == 1
    fail_events = [json.loads(line) for line in err_fail.splitlines()]
    assert [e["event"] for e in fail_events] == ["fail"]


def test_p0_cli_elevenlabs_neighbour_texts_receive_clean_stripped_text(tmp_path, monkeypatch, capsys):
    # P0: ElevenLabs previous_text/next_text receive clean-stripped plain spoken text (never raw {{...}} or dialect tags),
    # while text receives compiled dialect text.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "dummy-eleven-key")
    plan = _write_plan(
        tmp_path,
        [
            "First {{sigh}} scene.",
            "Second {{whisper}}quiet{{/whisper}} scene.",
            "Third {{pause:long}} scene.",
        ],
    )
    posted_bodies = []

    def fake_post(url, headers, body, timeout):
        posted_bodies.append(json.loads(body.decode("utf-8")))
        return (ELEVEN / "success_v4_overshoot.json").read_bytes()

    code = main(
        ["synth", str(plan), "--out", str(tmp_path / "out"), "--voice", VOICE, "--model", V4],
        provider_factory=lambda env, model: make_elevenlabs_provider(env, model, post=fake_post),
    )
    err = capsys.readouterr().err
    assert code == 0, err
    assert len(posted_bodies) == 3
    assert posted_bodies[0]["text"] == "First [sighs] scene."
    assert posted_bodies[0]["next_text"] == "Second quiet scene."
    assert posted_bodies[1]["text"] == "Second [whispers] quiet [normal] scene."
    assert posted_bodies[1]["previous_text"] == "First scene."
    assert posted_bodies[1]["next_text"] == "Third scene."
    assert posted_bodies[2]["text"] == "Third [long pause] scene."
    assert posted_bodies[2]["previous_text"] == "Second quiet scene."


def test_p1_cli_instruction_never_parsed_as_markup(tmp_path, monkeypatch, capsys):
    # P1: --instruction passes through untouched and is never parsed as portable markup.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SCENEVOICE_LOCAL_HTTP_URL", "http://127.0.0.1:8880")
    monkeypatch.setenv("SCENEVOICE_TOOLS_FILE", str(tmp_path / "tools.env"))
    plan = _write_plan(tmp_path, ["Plain scene."])
    seen = []

    def factory(env, model, *, directory=None):
        def provider(req):
            seen.append((req.body, req.instruction))
            return AUDIO

        return provider

    code = main(
        [
            "synth", str(plan), "--out", str(tmp_path / "out"),
            "--voice", "alloy", "--model", "local-http",
            "--instruction=Speak with {{unclosed style",
        ],
        provider_factory=factory,
    )
    err = capsys.readouterr().err
    assert code == 0, err
    assert seen == [("Plain scene.", "Speak with {{unclosed style")]
