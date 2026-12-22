"""P0/P1 tests for `run_speak` portable markup validation, compilation, buffered NOTE warnings, and --strict-markup."""

import importlib
import io
import json
from dataclasses import replace
from pathlib import Path

import pytest
from wav_helper import make_wav

from scenevoice.synth import ProviderAudio, ProviderRequest, run_speak
from scenevoice.synth.provider_registry import ELEVENLABS
from scenevoice.validation import Violation

run_speak_mod = importlib.import_module("scenevoice.synth.run_speak")

VALID_WAV = make_wav()
FLASH = "eleven_flash_v2_5"
VOICE_EL = "EXAVITQu4vr4xnSDxMaL"
MODEL_OR = "google/gemini-3.8-flash-lite-tts"
VOICE_OR = "Leda"


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[ProviderRequest] = []

    def __call__(self, env, model, **kwargs):
        rec = self

        class _Prov:
            def __call__(self, request: ProviderRequest) -> ProviderAudio:
                rec.calls.append(request)
                return ProviderAudio("audio/wav", VALID_WAV)

            def close(self) -> None:
                pass

        return _Prov()


def _run(
    tmp_path: Path,
    rec: _Recorder,
    *,
    text: str,
    model: str = FLASH,
    voice: str = VOICE_EL,
    instruction: str | None = None,
    env: dict[str, str] | None = None,
    progress_mode: str = "text",
    strict_markup: bool = False,
) -> tuple[int, str, Path]:
    out = tmp_path / "clip.wav"
    stderr = io.StringIO()
    proc_env = {"ELEVENLABS_API_KEY": "sk-el-test"} if env is None else env
    code = run_speak(
        text=text,
        stdin=io.StringIO(""),
        process_env=proc_env,
        dotenv_path=tmp_path / ".env",
        out_path=out,
        voice=voice,
        model=model,
        instruction=instruction,
        provider_factory=rec,
        stderr=stderr,
        progress_mode=progress_mode,
        strict_markup=strict_markup,
    )
    return code, stderr.getvalue(), out


def _spy_resolve_env(monkeypatch) -> list[tuple]:
    calls: list[tuple] = []
    real = run_speak_mod.resolve_env

    def wrapped(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(run_speak_mod, "resolve_env", wrapped)
    return calls


@pytest.mark.parametrize(
    "bad_text",
    [
        pytest.param("Hello {{bogus}} world", id="invalid-syntax"),
        pytest.param("{{pause}} {{sigh}}", id="zero-speakable"),
    ],
)
def test_p0_speak_invalid_or_zero_speakable_markup_fails_before_env_provider_and_wav(
    tmp_path, monkeypatch, bad_text
):
    # P0: invalid markup or zero-speakable text fails as invalid_input before resolve_env, provider call, or WAV write.
    env_calls = _spy_resolve_env(monkeypatch)
    rec = _Recorder()
    code, err, out = _run(tmp_path, rec, text=bad_text, progress_mode="json")
    assert code == 1
    assert env_calls == []
    assert rec.calls == []
    assert not out.exists()
    event = json.loads(err.strip())
    assert event["command"] == "speak"
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"


def test_p0_speak_strict_markup_fails_closed_before_env_provider_and_wav(tmp_path, monkeypatch):
    # P0: --strict-markup fails closed (invalid_input) naming model and unsupported tags before resolve_env,
    # provider call, or WAV write; supported-only markup succeeds as positive control.
    env_calls = _spy_resolve_env(monkeypatch)
    rec = _Recorder()
    code, err, out = _run(
        tmp_path,
        rec,
        text="Hello {{sigh}} {{whisper}}secret{{/whisper}}.",
        strict_markup=True,
        progress_mode="json",
    )
    assert code == 1
    assert env_calls == []
    assert rec.calls == []
    assert not out.exists()
    event = json.loads(err.strip())
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"
    assert FLASH in event["message"]
    assert "sigh" in event["message"] and "whisper" in event["message"]

    # Positive control: supported-only markup succeeds with strict_markup=True.
    rec_ok = _Recorder()
    code_ok, err_ok, out_ok = _run(
        tmp_path,
        rec_ok,
        text="Hello {{pause:500ms}} world.",
        strict_markup=True,
    )
    assert code_ok == 0, err_ok
    assert out_ok.read_bytes() == VALID_WAV
    assert [r.body for r in rec_ok.calls] == ['Hello <break time="0.5s" /> world.']


def test_p0_speak_body_limit_checks_compiled_body_before_env_provider_and_wav(tmp_path, monkeypatch):
    # P0: spec.check_body_limit runs against the compiled body (not raw markup) before resolve_env, provider, or WAV.
    def max_15_chars(scenes, _model):
        for s in scenes:
            if len(s.body) > 15:
                return Violation("synth-limit", f"body exceeds 15 chars ({len(s.body)})")
        return None

    limited_spec = replace(ELEVENLABS, check_body_limit=max_15_chars)
    monkeypatch.setattr(run_speak_mod, "provider_for_model", lambda _m: limited_spec)
    env_calls = _spy_resolve_env(monkeypatch)

    rec = _Recorder()
    # Raw "Hi {{pause}}" is 12 chars (<= 15); compiled 'Hi <break time="0.5s" />' is 24 chars (> 15).
    code, err, out = _run(tmp_path, rec, text="Hi {{pause}}", progress_mode="json")
    assert code == 1
    assert env_calls == []
    assert rec.calls == []
    assert not out.exists()
    event = json.loads(err.strip())
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"
    assert "exceeds 15 chars" in event["message"]


def test_p0_speak_default_mode_compiles_body_and_buffers_note_after_resolve_env(tmp_path):
    # P0/P1: default mode sends compiled body, emits buffered NOTE after resolve_env in text and JSON modes,
    # and emits zero NOTEs when resolve_env fails.
    rec_text = _Recorder()
    code_text, err_text, out_text = _run(
        tmp_path,
        rec_text,
        text="Hello {{pause:500ms}} {{sigh}} world.",
        progress_mode="text",
    )
    assert code_text == 0, err_text
    assert out_text.read_bytes() == VALID_WAV
    assert [r.body for r in rec_text.calls] == ['Hello <break time="0.5s" /> world.']
    assert "scenevoice speak: NOTE " in err_text
    assert FLASH in err_text and "sigh" in err_text

    # --progress json emits a note event before ok.
    rec_json = _Recorder()
    code_json, err_json, _ = _run(
        tmp_path,
        rec_json,
        text="Hello {{pause:500ms}} {{sigh}} world.",
        progress_mode="json",
    )
    assert code_json == 0, err_json
    events = [json.loads(line) for line in err_json.splitlines()]
    assert [e["event"] for e in events] == ["note", "ok"]
    assert events[0]["command"] == "speak"
    assert FLASH in events[0]["message"] and "sigh" in events[0]["message"]

    # Failed resolve_env (missing key) emits zero note events before fail.
    rec_fail = _Recorder()
    code_fail, err_fail, _ = _run(
        tmp_path,
        rec_fail,
        text="Hello {{sigh}} world.",
        env={},
        progress_mode="json",
    )
    assert code_fail == 1
    assert rec_fail.calls == []
    fail_events = [json.loads(line) for line in err_fail.splitlines()]
    assert [e["event"] for e in fail_events] == ["fail"]
    assert fail_events[0]["kind"] == "missing_key"


def test_p0_speak_keyless_model_emits_strip_all_note_outside_env_block(tmp_path):
    # P0: keyless models (spec.env_names == ()) still flush buffered strip-all markup NOTE warnings.
    rec = _Recorder()
    env = {
        "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8880",
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    }
    code, err, out = _run(
        tmp_path,
        rec,
        text="Hello {{pause:500ms}} {{sigh}} world.",
        model="local-http",
        voice="alloy",
        env=env,
        progress_mode="json",
    )
    assert code == 0, err
    assert out.read_bytes() == VALID_WAV
    assert [r.body for r in rec.calls] == ["Hello world."]
    events = [json.loads(line) for line in err.splitlines()]
    assert [e["event"] for e in events] == ["note", "ok"]
    assert "local-http" in events[0]["message"]
    assert "pause" in events[0]["message"] and "sigh" in events[0]["message"]


def test_p1_speak_instruction_never_parsed_as_markup(tmp_path):
    # P1: --instruction passes through untouched and is never parsed as portable markup.
    rec = _Recorder()
    code, err, _ = _run(
        tmp_path,
        rec,
        text="Plain line.",
        model=MODEL_OR,
        voice=VOICE_OR,
        instruction="Speak with {{unclosed style",
        env={"OPENROUTER_API_KEY": "sk-or-test"},
    )
    assert code == 0, err
    assert rec.calls == [ProviderRequest("Plain line.", None, None, VOICE_OR, "Speak with {{unclosed style")]
