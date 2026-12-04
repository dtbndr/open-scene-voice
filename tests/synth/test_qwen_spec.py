"""Qwen registry spec, readiness, cap and voice allowlist (WS60 slice F). No test runs a real tool."""

import json
from pathlib import Path

from run_synth_helper import Recorder, run
from tools_helper import fake_tool

from scenevoice.synth import MODELS
from scenevoice.synth.limits import CHAR_LIMITS
from scenevoice.synth.provider_registry import PROVIDERS, provider_for_model
from scenevoice.synth.qwen_ready import qwen_not_ready
from scenevoice.synth.qwen_voices import QWEN_VOICES
from scenevoice.tools.qwen import QWEN_COMMAND
from scenevoice.tools.settings import QWEN_MODEL

MODEL = "qwen3-tts-customvoice"
VOICE = "serena"


def _ready_env(tmp_path: Path) -> dict[str, str]:
    user_bin = tmp_path / "user-bin"
    user_bin.mkdir(exist_ok=True)
    fake_tool(user_bin, QWEN_COMMAND, "raise SystemExit(0)")
    model_dir = tmp_path / "qwen-model"
    model_dir.mkdir(exist_ok=True)
    return {"PATH": str(user_bin), QWEN_MODEL: str(model_dir)}


def test_qwen_resolves_to_a_keyless_local_spec_with_nine_voices_and_a_2500_character_cap():
    # P1: chosen by --model alone; no key, language or instruction; closed voice list; cap registered (no KeyError).
    assert MODEL in MODELS and [spec.id for spec in PROVIDERS][-1] == "qwen"
    spec = provider_for_model(MODEL)
    assert spec is not None and spec.models == (MODEL,)
    assert spec.voices == QWEN_VOICES == (
        "serena", "vivian", "uncle_fu", "ryan", "aiden", "ono_anna", "sohee", "eric", "dylan",
    )  # fmt: skip
    assert spec.env_names == () and spec.secret_env_name == ""
    assert spec.local_alignment and not spec.accepts_language and not spec.accepts_instruction
    assert spec.voice_error == "voice must be one of the 9 Qwen voices (see docs/cli.md)"
    assert spec.unsupported_label == "a Qwen model"
    assert spec.check_ready is qwen_not_ready
    assert CHAR_LIMITS[MODEL] == 2500


def qwen_run(tmp_path: Path, rec: Recorder, **kw):
    args = dict(env=_ready_env(tmp_path), model=MODEL, voice=VOICE, language=None)
    args.update(kw)
    return run(tmp_path, rec, **args)


def test_voice_outside_the_nine_is_refused_with_the_qwen_sentence_before_any_write(tmp_path: Path):
    # P1: the allowlist is enforced in the core too (the web calls the core through the CLI).
    rec = Recorder()
    code, err = qwen_run(tmp_path, rec, voice="Serena")
    assert code == 1 and err.strip() == "scenevoice synth: FAIL voice must be one of the 9 Qwen voices (see docs/cli.md)"
    assert rec.models == [] and not (tmp_path / "out").exists()


def test_a_body_over_the_2500_character_cap_is_refused_not_clipped(tmp_path: Path):
    # P1: boundary: 2500 passes, 2501 is refused before any write.
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"scenes": [{"ordinal": 1, "title": "t", "body": "a" * 2500}]}))
    code, err = qwen_run(tmp_path, Recorder(), plan=plan)
    assert code == 0, err
    plan.write_text(json.dumps({"scenes": [{"ordinal": 1, "title": "t", "body": "a" * 2501}]}))
    rec = Recorder()
    code, err = qwen_run(tmp_path, rec, plan=plan, out_dir=tmp_path / "out2")
    assert code == 1 and "body over 2500 characters: scene 1: 2501 characters" in err
    assert rec.models == [] and not (tmp_path / "out2").exists()


def test_unready_qwen_writes_no_files(tmp_path: Path):
    # P1: a missing command or model stops the run before DIR/audio or an empty record is created.
    rec = Recorder()
    code, err = qwen_run(tmp_path, rec, env={"PATH": str(tmp_path / "empty")})
    assert code == 1 and "mlx_audio.tts.generate" in err
    assert rec.models == [] and not (tmp_path / "out").exists()
