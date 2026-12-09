"""Piper registry spec, readiness, and run_synth wiring (keyless, not-ready, DIR) (WS60 slice D)."""

import json
import os
import sys

import pytest
from run_synth_helper import Recorder, run
from tools_helper import fake_tool

from scenevoice.keys import KEY_NAMES
from scenevoice.synth import MODELS
from scenevoice.synth.piper_ready import piper_not_ready
from scenevoice.synth.provider_registry import PROVIDERS, provider_for_model

SENTINEL = "sk-or-SENTINEL-must-never-be-read"


def _ready_env(tmp_path):
    user_bin = tmp_path / "user-bin"
    fake_tool(user_bin, "piper", "sys.exit(0)")
    voices_dir = tmp_path / "voices"
    voices_dir.mkdir(parents=True, exist_ok=True)
    (voices_dir / "en_US-lessac-medium.onnx").write_bytes(b"onnx")
    (voices_dir / "en_US-lessac-medium.onnx.json").write_text("{}", encoding="utf-8")
    return {
        "PATH": str(user_bin),
        "SCENEVOICE_PIPER_VOICES_DIR": str(voices_dir),
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    }


def test_piper_resolves_to_a_keyless_local_spec_with_dynamic_voices():
    # P1: Piper is chosen by --model piper alone; no key, language or instruction; voices come from the user's folder.
    assert "piper" in MODELS and [spec.id for spec in PROVIDERS] == ["vertex", "elevenlabs", "piper", "hf_tts", "local_http"]
    spec = provider_for_model("piper")
    assert spec is not None and spec.models == ("piper",)
    assert spec.voices == ()
    assert spec.env_names == () and spec.secret_env_name == ""
    assert spec.local_alignment and not spec.accepts_language and not spec.accepts_instruction
    assert spec.unsupported_label == "a Piper model"
    assert spec.language_hint == "the accent comes from the voice: en_US- voices are US, en_GB- voices are UK"
    assert spec.check_ready is piper_not_ready


def test_readiness_checks_piper_command_and_voices_dir_and_ignores_own_bin(tmp_path, monkeypatch):
    # P1: .venv/bin/piper is never detected; piper_not_ready checks command, setting, and voice files.
    own_bin = tmp_path / "own-bin"
    fake_tool(own_bin, "piper", "sys.exit(0)")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    own_venv_bin = tmp_path / ("Scripts" if os.name == "nt" else "bin")
    fake_tool(own_venv_bin, "piper", "sys.exit(0)")

    res_own = piper_not_ready({"PATH": str(own_venv_bin), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}, "piper")
    assert res_own is not None and "own environment" in res_own

    env = _ready_env(tmp_path)
    assert piper_not_ready(env, "piper") is None


def test_not_installed_piper_writes_no_files(tmp_path):
    # P1: a missing piper command or voices dir stops the run before voice membership and before any output file.
    rec = Recorder()
    code, err = run(
        tmp_path,
        rec,
        env={"PATH": "", "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")},
        model="piper",
        voice="not-a-voice",
        language=None,
    )
    assert code == 1 and "piper" in err and "must be one of" not in err
    assert rec.models == [] and not (tmp_path / "out").exists()


def test_ready_piper_with_no_english_voices_fails_plainly(tmp_path):
    # P1: a ready piper with no English voices in SCENEVOICE_PIPER_VOICES_DIR fails plainly before any write.
    user_bin = tmp_path / "user-bin"
    fake_tool(user_bin, "piper", "sys.exit(0)")
    voices_dir = tmp_path / "voices"
    voices_dir.mkdir()
    (voices_dir / "de_DE-thorsten-medium.onnx").write_bytes(b"onnx")
    (voices_dir / "de_DE-thorsten-medium.onnx.json").write_text("{}", encoding="utf-8")
    env = {"PATH": str(user_bin), "SCENEVOICE_PIPER_VOICES_DIR": str(voices_dir), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    rec = Recorder()
    code, err = run(tmp_path, rec, env=env, model="piper", voice="en_US-lessac-medium", language=None)
    assert code == 1 and "no English Piper voice" in err
    assert rec.models == [] and not (tmp_path / "out").exists()


def test_keyless_piper_run_reads_no_env_or_key_file_and_passes_dir_and_tool_settings(tmp_path):
    # Key-leak criterion: a keyless Piper synth never opens .env or the key file, and passes tool settings + DIR, never keys.
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"OPENROUTER_API_KEY={SENTINEL}\nVERTEX_AUTHORIZATION_KEY={SENTINEL}\n")
    keys = tmp_path / "keys.env"
    keys.write_text("this is not a key file\x00\xff")
    env = _ready_env(tmp_path)
    env["OPENROUTER_API_KEY"] = SENTINEL
    env["XDG_CONFIG_HOME"] = str(tmp_path / "xdg")
    env["HOME"] = str(tmp_path)

    rec = Recorder()
    code, err = run(
        tmp_path, rec, env=env, model="piper", voice="en_US-lessac-medium", language=None,
        dotenv_path=dotenv, key_file_path=keys,
    )
    assert code == 0, err
    assert SENTINEL not in err and len(rec.envs) == 1
    passed = rec.envs[0]
    assert not (set(KEY_NAMES) & set(passed))
    assert SENTINEL not in passed.values()
    assert passed["SCENEVOICE_PIPER_VOICES_DIR"] == env["SCENEVOICE_PIPER_VOICES_DIR"]
    assert passed["PATH"] == env["PATH"]
    assert rec.directories == [tmp_path / "out"]


def test_voice_outside_the_folder_is_refused_before_any_write(tmp_path):
    # P1: a voice not in the user's voices folder is refused with the available voices before any write.
    rec = Recorder()
    code, err = run(tmp_path, rec, env=_ready_env(tmp_path), model="piper", voice="af_heart", language=None)
    assert code == 1 and "en_US-lessac-medium" in err and "voice must be one of" in err
    assert rec.models == [] and not (tmp_path / "out").exists()


def test_catalog_lists_piper_voices_from_env_or_empty(tmp_path):
    # P1: /api/catalog lists Piper voices from SCENEVOICE_PIPER_VOICES_DIR, or [] when unset (never None or crash).
    from scenevoice.web.get_catalog import get_catalog
    from scenevoice.web.request import Request

    empty_resp = get_catalog({"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
    assert json.loads(empty_resp.body)["providers"]["piper"]["voices"] == []

    env = _ready_env(tmp_path)
    voices_dir = tmp_path / "voices"
    (voices_dir / "en_GB-alba-medium.onnx").write_bytes(b"onnx")
    (voices_dir / "en_GB-alba-medium.onnx.json").write_text("{}", encoding="utf-8")
    ready_resp = get_catalog(env)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
    assert json.loads(ready_resp.body)["providers"]["piper"]["voices"] == ["en_GB-alba-medium", "en_US-lessac-medium"]


def test_redo_scene_refuses_recorded_voice_removed_from_folder(tmp_path):
    # P1: parse_record does not check voices; on --scene N redo, a removed voice is refused plainly.
    env = _ready_env(tmp_path)
    rec = Recorder()
    assert run(tmp_path, rec, env=env, model="piper", voice="en_US-lessac-medium", language=None)[0] == 0
    out_dir = tmp_path / "out"
    (out_dir / "audio" / "001.wav").write_bytes(b"RIFF" + b"\x00" * 40)
    (out_dir / "synth_record.json").write_bytes(_piper_record(voice="en_US-lessac-medium"))
    # Replace en_US-lessac-medium with another English voice so Piper is still ready, but the recorded voice is gone.
    voices_dir = tmp_path / "voices"
    (voices_dir / "en_US-lessac-medium.onnx").unlink()
    (voices_dir / "en_US-lessac-medium.onnx.json").unlink()
    (voices_dir / "en_GB-alba-medium.onnx").write_bytes(b"onnx")
    (voices_dir / "en_GB-alba-medium.onnx.json").write_text("{}", encoding="utf-8")

    rec2 = Recorder()
    code, err = run(tmp_path, rec2, env=env, model="piper", voice="en_US-lessac-medium", language=None, scene=1)
    assert code == 1 and "en_GB-alba-medium" in err
    assert rec2.models == []


def _piper_record(**overrides):
    entry = {"ordinal": 1, "sha256": "a" * 64, "voice": "en_US-lessac-medium", "model": "piper",
             "language": None, "instruction": None, "alignment": None}  # fmt: skip
    entry.update(overrides)
    return json.dumps({"scenes": [entry]}).encode()


@pytest.mark.parametrize(
    ("overrides", "parses"),
    [
        ({}, True),  # P1: the local entry shape, decided by the capability field
        ({"language": "en-GB"}, False),
        ({"instruction": "calm"}, False),
        ({"alignment": {"characters": []}}, False),
        ({"model": "eleven_flash_v2_5"}, False),  # an ElevenLabs entry still needs its alignment
    ],
)
def test_piper_record_entry_is_accepted_only_with_null_language_instruction_and_alignment(overrides, parses):
    # P1: wrong record handling silently regenerates or rejects; --scene and align parse by capability
    from scenevoice.synth import parse_record

    assert isinstance(parse_record(_piper_record(**overrides)), tuple) is parses
