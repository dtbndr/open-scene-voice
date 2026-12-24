"""P0/P1 unit tests for `synth --dry-run` and `speak --dry-run` preflight JSON contracts."""

import io
import json
import os
import sys
from pathlib import Path

import pytest
from common_helper import Stdin
from run_synth_helper import Recorder
from wav_helper import make_wav

from scenevoice.synth import (
    ProviderAudio,
    RecordEntry,
    run_speak,
    run_synth,
    serialize_record,
)
from scenevoice.validation import Violation

VALID_WAV = make_wav()
PREFLIGHT_MOD = "scenevoice.synth.run_preflight"
SYNTH_MOD = "scenevoice.synth.run_synth"
SPEAK_MOD = "scenevoice.synth.run_speak"

MODEL_DG = "deepgram-aura-2"
VOICE_DG = "aura-2-thalia-en"
MODEL_OR = "google/gemini-3.8-flash-lite-tts"
VOICE_OR = "Leda"
MODEL_EL = "eleven_flash_v2_5"
VOICE_EL = "EXAVITQu4vr4xnSDxMaL"
MODEL_HTTP = "local-http"
VOICE_HTTP = "alloy"


def _write_plan(tmp_path: Path, bodies: list[str]) -> Path:
    path = tmp_path / "plan.json"
    scenes = [{"ordinal": i + 1, "title": f"Scene {i + 1}", "body": b} for i, b in enumerate(bodies)]
    path.write_text(json.dumps({"scenes": scenes}), encoding="utf-8")
    return path


def _speak_factory(calls: list[object]):
    def factory(env, model, **kwargs):
        calls.append((env, model, kwargs))
        return lambda req: ProviderAudio("audio/wav", VALID_WAV)

    return factory


@pytest.mark.parametrize(
    ("case", "model", "voice", "env", "bodies", "scene", "expected"),
    [
        pytest.param(
            "hosted-full-deepgram",
            MODEL_DG,
            VOICE_DG,
            {"DEEPGRAM_API_KEY": "dg-test-key"},
            ["Hello {{sigh}} {{pause:500ms}} world.", "Clean scene."],
            None,
            {
                "provider": "deepgram",
                "mode": "full",
                "hosted": True,
                "requests": 3,
                "hosted_requests": 3,
                "total_scenes": 2,
                "target_scenes": [1, 2],
                "characters": len("Hello world.") + len("Clean scene."),
                "unsupported_markup": {"1": ["sigh"]},
                "notes": [
                    f"scene 1: {MODEL_DG} does not support markup tag sigh; stripped",
                    f"scene 1: pause synthesis splits into 2 hosted requests for {MODEL_DG}",
                ],
            },
            id="p0-hosted-full-deepgram-pause-split-and-unsupported-markup",
        ),
        pytest.param(
            "hosted-scene-openrouter",
            MODEL_OR,
            VOICE_OR,
            {"OPENROUTER_API_KEY": "or-test-key"},
            ["Clean first.", "{{whisper}}quiet{{/whisper}}"],
            2,
            {
                "provider": "openrouter",
                "mode": "scene",
                "hosted": True,
                "requests": 1,
                "hosted_requests": 1,
                "total_scenes": 2,
                "target_scenes": [2],
                "characters": len("quiet"),
                "unsupported_markup": {"2": ["whisper"]},
                "notes": [
                    f"scene 2: {MODEL_OR} does not support markup tag whisper; stripped",
                ],
            },
            id="p0-hosted-scene-openrouter-target-subset",
        ),
        pytest.param(
            "local-http-full",
            MODEL_HTTP,
            VOICE_HTTP,
            {"SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8880"},
            ["Hello {{pause:500ms}} world."],
            None,
            {
                "provider": "local_http",
                "mode": "full",
                "hosted": False,
                "requests": 2,
                "hosted_requests": 0,
                "total_scenes": 1,
                "target_scenes": [1],
                "characters": len("Hello world."),
                "unsupported_markup": {},
                "notes": [],
            },
            id="p0-local-http-zero-hosted-requests",
        ),
        pytest.param(
            "hosted-native-pause-elevenlabs",
            MODEL_EL,
            VOICE_EL,
            {"ELEVENLABS_API_KEY": "el-test-key"},
            ["Hi {{pause}}"],
            None,
            {
                "provider": "elevenlabs",
                "mode": "full",
                "hosted": True,
                "requests": 1,
                "hosted_requests": 1,
                "total_scenes": 1,
                "target_scenes": [1],
                "characters": len('Hi <break time="0.5s" />'),
                "unsupported_markup": {},
                "notes": [],
            },
            id="p0-native-pause-characters-matches-compiled-limit-body",
        ),
    ],
)
def test_p0_synth_dry_run_happy_paths_schema_and_zero_side_effects(
    tmp_path, case, model, voice, env, bodies, scene, expected
):
    # P0: zero-write dry-run / paid call without confirm — run_synth(..., dry_run=True) emits pinned JSON
    # on stdout, leaves stderr empty, never calls provider_factory, and writes nothing to disk.
    plan = _write_plan(tmp_path, bodies)
    out_dir = tmp_path / f"out_{case}"
    if scene is not None:
        (out_dir / "audio").mkdir(parents=True)
        (out_dir / "synth_record.json").write_bytes(
            serialize_record([RecordEntry(2, "0" * 64, voice, model, None, None)])
        )
    full_env = {**env, "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    rec = Recorder()
    stdout = io.StringIO()
    stderr = io.StringIO()

    code = run_synth(
        plan_path=plan,
        stdin=Stdin("", tty=True),
        process_env=full_env,
        dotenv_path=tmp_path / "missing.env",
        out_dir=out_dir,
        voice=voice,
        model=model,
        instruction=None,
        provider_factory=rec.factory,
        stderr=stderr,
        scene=scene,
        dry_run=True,
        stdout=stdout,
    )

    assert code == 0, stderr.getvalue()
    assert stderr.getvalue() == ""
    assert rec.envs == [] and rec.calls == []
    if scene is None:
        assert not out_dir.exists()
    else:
        assert list((out_dir / "audio").iterdir()) == []
    payload = json.loads(stdout.getvalue())
    assert payload == {
        "command": "synth",
        "dry_run": True,
        "model": model,
        "voice": voice,
        "out_dir": str(out_dir),
        **expected,
    }


def test_p0_synth_dry_run_skips_fs_probes_and_readonly_boundary(tmp_path, monkeypatch):
    # P0: zero-write dry-run & read-only boundary — synth --dry-run skips prepare_out_dir, probe_out_dir,
    # and write_record_file (exiting 0 on an unwritable dir with zero writes), while real synth fails
    # preflight (exit 1) before calling provider_factory.
    plan = _write_plan(tmp_path, ["Hello world."])
    pf_mod = sys.modules[PREFLIGHT_MOD]
    synth_mod = sys.modules[SYNTH_MOD]

    prepare_calls: list[object] = []
    probe_calls: list[object] = []
    record_calls: list[object] = []

    def unwritable_prepare(path):
        prepare_calls.append(path)
        return Violation("out-dir", "output directory is not writable")

    def unwritable_probe(path):
        probe_calls.append(path)
        return Violation("out-dir", "output directory is not writable")

    def spy_write_record(*args, **kwargs):
        record_calls.append((args, kwargs))
        return None

    monkeypatch.setattr(pf_mod, "prepare_out_dir", unwritable_prepare)
    monkeypatch.setattr(pf_mod, "probe_out_dir", unwritable_probe)
    monkeypatch.setattr(synth_mod, "write_record_file", spy_write_record)

    # Full mode: dry_run succeeds with zero prepare/record/provider calls.
    out_full = tmp_path / "readonly_full"
    rec_full_dry = Recorder()
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    code_full_dry = run_synth(
        plan, Stdin("", tty=True), {"ELEVENLABS_API_KEY": "el-key"}, tmp_path / "m.env",
        out_full, VOICE_EL, MODEL_EL, None, rec_full_dry.factory, err_buf,
        dry_run=True, stdout=out_buf,
    )
    assert code_full_dry == 0, err_buf.getvalue()
    assert err_buf.getvalue() == ""
    assert prepare_calls == [] and record_calls == [] and rec_full_dry.envs == []
    assert not out_full.exists()
    assert json.loads(out_buf.getvalue())["dry_run"] is True

    # Positive control: real full-mode synth calls prepare_out_dir and fails exit 1 before provider_factory.
    rec_full_real = Recorder()
    err_full_real = io.StringIO()
    code_full_real = run_synth(
        plan, Stdin("", tty=True), {"ELEVENLABS_API_KEY": "el-key"}, tmp_path / "m.env",
        out_full, VOICE_EL, MODEL_EL, None, rec_full_real.factory, err_full_real,
        dry_run=False,
    )
    assert code_full_real == 1
    assert len(prepare_calls) == 1
    assert "not writable" in err_full_real.getvalue()
    assert rec_full_real.envs == []

    # Scene mode: dry_run succeeds with zero probe/record/provider calls.
    out_scene = tmp_path / "readonly_scene"
    (out_scene / "audio").mkdir(parents=True)
    rec_scene_dry = Recorder()
    out_buf_s = io.StringIO()
    err_buf_s = io.StringIO()
    code_scene_dry = run_synth(
        plan, Stdin("", tty=True), {"ELEVENLABS_API_KEY": "el-key"}, tmp_path / "m.env",
        out_scene, VOICE_EL, MODEL_EL, None, rec_scene_dry.factory, err_buf_s,
        scene=1, dry_run=True, stdout=out_buf_s,
    )
    assert code_scene_dry == 0, err_buf_s.getvalue()
    assert err_buf_s.getvalue() == ""
    assert probe_calls == [] and record_calls == [] and rec_scene_dry.envs == []
    assert json.loads(out_buf_s.getvalue())["mode"] == "scene"

    # Positive control: real scene-mode synth calls probe_out_dir and fails exit 1 before provider_factory.
    rec_scene_real = Recorder()
    err_scene_real = io.StringIO()
    code_scene_real = run_synth(
        plan, Stdin("", tty=True), {"ELEVENLABS_API_KEY": "el-key"}, tmp_path / "m.env",
        out_scene, VOICE_EL, MODEL_EL, None, rec_scene_real.factory, err_scene_real,
        scene=1, dry_run=False,
    )
    assert code_scene_real == 1
    assert len(probe_calls) == 1
    assert "not writable" in err_scene_real.getvalue()
    assert rec_scene_real.envs == []


@pytest.mark.parametrize(
    ("case", "env", "bodies", "strict_markup", "progress_mode", "dangling_out", "expected_err"),
    [
        pytest.param(
            "missing-key-text",
            {},
            ["Hello."],
            False,
            "text",
            False,
            "ELEVENLABS_API_KEY",
            id="p0-missing-key-text",
        ),
        pytest.param(
            "missing-key-json",
            {},
            ["Hello."],
            False,
            "json",
            False,
            "missing_key",
            id="p0-missing-key-json",
        ),
        pytest.param(
            "strict-markup",
            {"ELEVENLABS_API_KEY": "el-key"},
            ["Hello {{sigh}}."],
            True,
            "text",
            False,
            "sigh",
            id="p0-strict-markup-fail",
        ),
        pytest.param(
            "dangling-symlink-out",
            {"ELEVENLABS_API_KEY": "el-key"},
            ["Hello."],
            False,
            "text",
            True,
            "--out exists and is not a directory",
            id="p0-full-mode-dangling-symlink-out",
        ),
        pytest.param(
            "body-limit",
            {"ELEVENLABS_API_KEY": "el-key"},
            ["x" * 40001],
            False,
            "text",
            False,
            "FAIL",
            id="p0-invalid-body-limit",
        ),
    ],
)
def test_p0_synth_dry_run_strict_failure_parity(
    tmp_path, case, env, bodies, strict_markup, progress_mode, dangling_out, expected_err
):
    # P0: strict exit-on-fail parity — synth --dry-run exits 1 with FAIL on stderr and empty stdout.
    plan = _write_plan(tmp_path, bodies)
    out_dir = tmp_path / f"out_{case}"
    if dangling_out:
        os.symlink(tmp_path / "does_not_exist_target", out_dir)
    rec = Recorder()
    stdout = io.StringIO()
    stderr = io.StringIO()

    code = run_synth(
        plan, Stdin("", tty=True), env, tmp_path / "missing.env",
        out_dir, VOICE_EL, MODEL_EL, None, rec.factory, stderr,
        progress_mode=progress_mode, strict_markup=strict_markup,
        dry_run=True, stdout=stdout,
    )

    assert code == 1
    assert stdout.getvalue() == ""
    assert rec.envs == [] and rec.calls == []
    err = stderr.getvalue()
    if progress_mode == "json":
        event = json.loads(err.strip())
        assert event["event"] == "fail"
        assert event["kind"] == expected_err
    else:
        assert "FAIL" in err and expected_err in err


def test_p0_synth_dry_run_redacts_resolved_secret_in_json_notes(tmp_path, monkeypatch):
    # P0: security: key leak — secrets resolved from .env/key file during run_preflight are appended to
    # secrets BEFORE buffered dry-run notes are redacted iteratively prior to json.dumps.
    plan = _write_plan(tmp_path, ["Hello world."])
    resolved_secret = "sk-el-RESOLVED-SECRET-98765"
    pf_mod = sys.modules[PREFLIGHT_MOD]
    warned = []

    def fake_resolve_env(process_env, dotenv_path, env_names, *, key_file=None, warn=None):
        if warn is not None:
            msg = f"warning mentioning {resolved_secret}"
            warned.append(msg)
            warn(msg)
        return {"ELEVENLABS_API_KEY": resolved_secret}

    monkeypatch.setattr(pf_mod, "resolve_env", fake_resolve_env)
    rec = Recorder()
    stdout = io.StringIO()
    stderr = io.StringIO()

    code = run_synth(
        plan, Stdin("", tty=True), {}, tmp_path / "missing.env",
        tmp_path / "out", VOICE_EL, MODEL_EL, None, rec.factory, stderr,
        dry_run=True, stdout=stdout,
    )

    assert code == 0, stderr.getvalue()
    assert len(warned) == 1  # positive control: resolve_env warning actually fired
    assert stderr.getvalue() == ""
    raw_out = stdout.getvalue()
    assert resolved_secret not in raw_out
    payload = json.loads(raw_out)
    assert payload["notes"] == ["warning mentioning [redacted]"]


@pytest.mark.parametrize(
    ("case", "text", "stdin_text", "model", "voice", "env", "expected"),
    [
        pytest.param(
            "hosted-positional-deepgram",
            "Hello {{sigh}} {{pause:500ms}} world.",
            "",
            MODEL_DG,
            VOICE_DG,
            {"DEEPGRAM_API_KEY": "dg-key"},
            {
                "provider": "deepgram",
                "hosted": True,
                "requests": 2,
                "hosted_requests": 2,
                "characters": len("Hello world."),
                "unsupported_markup": ["sigh"],
                "notes": [
                    f"{MODEL_DG} does not support markup tag sigh; stripped",
                    f"pause synthesis splits text into 2 hosted requests for {MODEL_DG}",
                ],
            },
            id="p0-speak-hosted-positional-pause-split-and-unsupported-markup",
        ),
        pytest.param(
            "local-stdin-http",
            "-",
            "Hello {{pause:500ms}} world.",
            MODEL_HTTP,
            VOICE_HTTP,
            {"SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8880"},
            {
                "provider": "local_http",
                "hosted": False,
                "requests": 2,
                "hosted_requests": 0,
                "characters": len("Hello world."),
                "unsupported_markup": [],
                "notes": [],
            },
            id="p0-speak-local-stdin-zero-hosted-requests",
        ),
        pytest.param(
            "hosted-native-pause-elevenlabs",
            "Hi {{pause}}",
            "",
            MODEL_EL,
            VOICE_EL,
            {"ELEVENLABS_API_KEY": "el-key"},
            {
                "provider": "elevenlabs",
                "hosted": True,
                "requests": 1,
                "hosted_requests": 1,
                "characters": len('Hi <break time="0.5s" />'),
                "unsupported_markup": [],
                "notes": [],
            },
            id="p0-speak-native-pause-characters-matches-limit-body",
        ),
    ],
)
def test_p0_speak_dry_run_happy_paths_schema_and_zero_side_effects(
    tmp_path, monkeypatch, case, text, stdin_text, model, voice, env, expected
):
    # P0: zero-write dry-run / paid call without confirm — run_speak(..., dry_run=True) emits pinned JSON
    # on stdout, leaves stderr empty, never installs StopSignals, never calls provider_factory, and writes nothing.
    out_path = tmp_path / f"{case}.wav"
    calls: list[object] = []
    signal_installs: list[bool] = []
    speak_mod = sys.modules[SPEAK_MOD]

    class _NoSignalInstall:
        def install(self):
            signal_installs.append(True)
            raise AssertionError("StopSignals.install must not be called under --dry-run")

    monkeypatch.setattr(speak_mod, "StopSignals", _NoSignalInstall)
    stdout = io.StringIO()
    stderr = io.StringIO()
    full_env = {**env, "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}

    code = run_speak(
        text=text,
        stdin=Stdin(stdin_text, tty=(text != "-")),
        process_env=full_env,
        dotenv_path=tmp_path / "missing.env",
        out_path=out_path,
        voice=voice,
        model=model,
        instruction=None,
        provider_factory=_speak_factory(calls),
        stderr=stderr,
        dry_run=True,
        stdout=stdout,
    )

    assert code == 0, stderr.getvalue()
    assert stderr.getvalue() == ""
    assert calls == []
    assert signal_installs == []
    assert not out_path.exists()
    assert list(tmp_path.glob(".speak-*.tmp")) == []
    payload = json.loads(stdout.getvalue())
    assert payload == {
        "command": "speak",
        "dry_run": True,
        "model": model,
        "voice": voice,
        "out_path": str(out_path),
        **expected,
    }


def test_p0_speak_dry_run_redacts_resolved_secret_in_json_notes(tmp_path, monkeypatch):
    # P0: security: key leak — secrets resolved by resolve_env in run_speak are appended to secrets
    # BEFORE buffered dry-run notes are redacted iteratively prior to json.dumps.
    resolved_secret = "sk-or-RESOLVED-SPEAK-SECRET-54321"
    speak_mod = sys.modules[SPEAK_MOD]
    warned = []

    def fake_resolve_env(process_env, dotenv_path, env_names, *, key_file=None, warn=None):
        if warn is not None:
            msg = f"speak dotenv note leaking {resolved_secret}"
            warned.append(msg)
            warn(msg)
        return {"OPENROUTER_API_KEY": resolved_secret}

    monkeypatch.setattr(speak_mod, "resolve_env", fake_resolve_env)
    calls: list[object] = []
    stdout = io.StringIO()
    stderr = io.StringIO()

    code = run_speak(
        text="Hello world.",
        stdin=Stdin("", tty=True),
        process_env={},
        dotenv_path=tmp_path / "missing.env",
        out_path=tmp_path / "out.wav",
        voice=VOICE_OR,
        model=MODEL_OR,
        instruction=None,
        provider_factory=_speak_factory(calls),
        stderr=stderr,
        dry_run=True,
        stdout=stdout,
    )

    assert code == 0, stderr.getvalue()
    assert len(warned) == 1  # positive control
    assert stderr.getvalue() == ""
    assert calls == []
    raw_out = stdout.getvalue()
    assert resolved_secret not in raw_out
    payload = json.loads(raw_out)
    assert payload["notes"] == ["speak dotenv note leaking [redacted]"]


@pytest.mark.parametrize(
    ("case", "text", "env", "strict_markup", "progress_mode", "expected_err"),
    [
        pytest.param(
            "missing-key-json",
            "Hello.",
            {},
            False,
            "json",
            "missing_key",
            id="p0-speak-missing-key-json",
        ),
        pytest.param(
            "strict-markup",
            "Hello {{sigh}}.",
            {"ELEVENLABS_API_KEY": "el-key"},
            True,
            "text",
            "sigh",
            id="p0-speak-strict-markup-fail",
        ),
        pytest.param(
            "invalid-blank-text",
            "   ",
            {"ELEVENLABS_API_KEY": "el-key"},
            False,
            "text",
            "blank",
            id="p0-speak-invalid-blank-text",
        ),
    ],
)
def test_p0_speak_dry_run_strict_failure_parity(
    tmp_path, case, text, env, strict_markup, progress_mode, expected_err
):
    # P0: strict exit-on-fail parity — speak --dry-run exits 1 with FAIL on stderr and empty stdout.
    out_path = tmp_path / f"{case}.wav"
    calls: list[object] = []
    stdout = io.StringIO()
    stderr = io.StringIO()

    code = run_speak(
        text=text,
        stdin=Stdin("", tty=True),
        process_env=env,
        dotenv_path=tmp_path / "missing.env",
        out_path=out_path,
        voice=VOICE_EL,
        model=MODEL_EL,
        instruction=None,
        provider_factory=_speak_factory(calls),
        stderr=stderr,
        progress_mode=progress_mode,
        strict_markup=strict_markup,
        dry_run=True,
        stdout=stdout,
    )

    assert code == 1
    assert stdout.getvalue() == ""
    assert calls == []
    assert not out_path.exists()
    err = stderr.getvalue()
    if progress_mode == "json":
        event = json.loads(err.strip())
        assert event["event"] == "fail"
        assert event["kind"] == expected_err
    else:
        assert "FAIL" in err and expected_err in err
