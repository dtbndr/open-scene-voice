"""run_synth with a local provider (Piper): keyless, ready-before-write, dynamic voice check, record shape, scene settings, body cap."""

import importlib
import json
import sys
from pathlib import Path

import pytest
from run_synth_helper import AUDIO, Recorder, run, wavs

from scenevoice.tools.piper import Piper

MODEL = "piper"
VOICE_A = "en_US-lessac-medium"
VOICE_B = "en_GB-alba-medium"
NOT_READY = "`piper` was not found on PATH"
SENTINEL = "sk-or-SENTINEL-must-never-be-read"


@pytest.fixture
def ready(monkeypatch):
    """Piper 'ready' for the readiness check and voice listing only."""
    importlib.import_module("scenevoice.synth.piper_ready")
    ready_mod = sys.modules["scenevoice.synth.piper_ready"]
    fake_piper = Piper(
        "/bin/piper",
        Path("/voices"),
        {VOICE_A: Path(f"/voices/{VOICE_A}.onnx"), VOICE_B: Path(f"/voices/{VOICE_B}.onnx")},
    )
    monkeypatch.setattr(ready_mod, "find_piper", lambda env: fake_piper)
    from scenevoice.synth.provider_registry import ProviderSpec

    orig_voices_for = ProviderSpec.voices_for
    monkeypatch.setattr(
        ProviderSpec,
        "voices_for",
        lambda self, env: (VOICE_A, VOICE_B) if self.id == "piper" else orig_voices_for(self, env),
    )


def local_run(tmp_path, rec, **kw):
    args = dict(env={}, model=MODEL, voice=VOICE_A, language=None)
    args.update(kw)
    return run(tmp_path, rec, **args)


def test_not_installed_local_provider_writes_no_files(tmp_path, monkeypatch):
    # P1: an unready local provider stops the run before DIR/audio or an empty synth_record.json is created.
    importlib.import_module("scenevoice.synth.piper_ready")
    module = sys.modules["scenevoice.synth.piper_ready"]
    monkeypatch.setattr(module, "find_piper", lambda env: NOT_READY)
    rec = Recorder()
    code, err = local_run(tmp_path, rec)
    assert code == 1 and err.strip() == "scenevoice synth: FAIL " + NOT_READY
    assert rec.models == [] and not (tmp_path / "out").exists()


def test_keyless_run_reads_no_env_or_key_file_and_hands_the_factory_only_the_models_dir(tmp_path, ready):
    # Key-leak criterion: a keyless local synth never opens .env or the key file, even a broken one,
    # and the factory receives only safe runtime paths and tool settings (never keys).
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"OPENROUTER_API_KEY={SENTINEL}\nVERTEX_AUTHORIZATION_KEY={SENTINEL}\n")
    keys = tmp_path / "keys.env"
    keys.write_text("this is not a key file\x00\xff")
    rec = Recorder()
    xdg = tmp_path / "xdg"
    code, err = local_run(
        tmp_path, rec, env={"XDG_CONFIG_HOME": str(xdg), "HOME": str(tmp_path), "OPENROUTER_API_KEY": SENTINEL},
        dotenv_path=dotenv, key_file_path=keys,
    )  # fmt: skip
    assert code == 0, err
    assert SENTINEL not in err and len(rec.envs) == 1
    assert SENTINEL not in rec.envs[0].values() and "OPENROUTER_API_KEY" not in rec.envs[0]
    assert set(rec.envs[0]) == {"XDG_CONFIG_HOME", "HOME"}


def test_p1_keyless_factory_env_forwards_canonical_windows_runtime_vars_and_no_keys(tmp_path, ready):
    # P1 + key-leak criterion: Windows runtime essentials are matched case-insensitively and
    # normalized to canonical uppercase keys; provider keys in any case are never forwarded.
    rec = Recorder()
    win_env = {
        "Path": r"C:\Windows\System32",
        "SystemRoot": r"C:\Windows",
        "windir": r"C:\Windows",
        "ComSpec": r"C:\Windows\System32\cmd.exe",
        "pathext": ".COM;.EXE;.BAT;.CMD",
        "UserProfile": str(tmp_path),
        "LocalAppData": str(tmp_path / "local"),
        "AppData": str(tmp_path / "roaming"),
        "temp": str(tmp_path / "temp"),
        "tmp": str(tmp_path / "tmp"),
        "openrouter_api_key": SENTINEL,
    }
    code, err = local_run(tmp_path, rec, env=win_env)
    assert code == 0, err
    seen = rec.envs[0]
    expected_keys = {
        "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
        "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP",
    }
    assert set(seen) == expected_keys
    assert seen["APPDATA"] == str(tmp_path / "roaming")
    assert SENTINEL not in seen.values()


def test_record_entry_has_null_language_instruction_and_alignment(tmp_path, ready):
    # P1: the local record entry shape; the audio is the provider's WAV, one file per scene.
    rec = Recorder(provider=lambda n: AUDIO)
    code, err = local_run(tmp_path, rec)
    assert code == 0, err
    scenes = json.loads((tmp_path / "out" / "synth_record.json").read_text())["scenes"]
    assert [(e["voice"], e["model"], e["language"], e["instruction"], e["alignment"]) for e in scenes] == [
        (VOICE_A, MODEL, None, None, None)
    ] * 3
    assert wavs(tmp_path) == ["001.wav", "002.wav", "003.wav"]


def test_scene_mode_refuses_other_settings_and_accepts_the_recorded_ones(tmp_path, ready):
    # P1: wrong settings must not silently regenerate; the recorded voice/model pass through the existing check.
    assert local_run(tmp_path, Recorder())[0] == 0
    refused = Recorder()
    code, err = local_run(tmp_path, refused, voice=VOICE_B, scene=2)
    assert code == 1 and refused.models == [] and VOICE_A in err and VOICE_B in err
    accepted = Recorder()
    code, err = local_run(tmp_path, accepted, scene=2)
    assert code == 0, err
    assert [c.voice for c in accepted.calls] == [VOICE_A]


@pytest.mark.parametrize(("size", "expected"), [(5000, 0), (5001, 1)])
def test_body_cap_boundary_through_run_synth(tmp_path, ready, size, expected):
    # P1: a scene at 5000 characters runs; one character over names the offender and writes nothing.
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"scenes": [{"ordinal": 1, "title": "t", "body": "x" * size}]}))
    code, err = local_run(tmp_path, Recorder(), plan=plan)
    assert code == expected
    if expected:
        assert "body over 5000 characters: scene 1: 5001 characters" in err
        assert not (tmp_path / "out").exists()
