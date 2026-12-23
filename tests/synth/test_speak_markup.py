"""P0/P1 tests for `run_speak` portable markup validation, compilation, buffered NOTE warnings, and --strict-markup."""

import importlib
import io
import json
import wave
from dataclasses import replace
from pathlib import Path

import pytest
from wav_helper import make_wav

from scenevoice.synth import ProviderAudio, ProviderError, ProviderRequest, run_speak
from scenevoice.synth.provider_registry import ELEVENLABS
from scenevoice.validation import Violation

run_speak_mod = importlib.import_module("scenevoice.synth.run_speak")
pause_stitch_mod = importlib.import_module("scenevoice.synth.pause_stitch")

VALID_WAV = make_wav()
FLASH = "eleven_flash_v2_5"
VOICE_EL = "EXAVITQu4vr4xnSDxMaL"
MODEL_OR = "google/gemini-3.8-flash-lite-tts"
VOICE_OR = "Leda"
DEEPGRAM_AURA2 = "deepgram-aura-2"
VOICE_DG = "aura-2-thalia-en"


def _make_pcm_wav(pcm: bytes, *, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _read_wav_pcm(wav_bytes: bytes) -> tuple[int, int, int, int, bytes]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        return (
            w.getframerate(),
            w.getnchannels(),
            w.getsampwidth(),
            w.getnframes(),
            w.readframes(w.getnframes()),
        )


class _Recorder:
    def __init__(self, replies: list[ProviderAudio | ProviderError] | None = None) -> None:
        self.calls: list[ProviderRequest] = []
        self._replies = list(replies) if replies is not None else []

    def __call__(self, env, model, **kwargs):
        rec = self

        class _Prov:
            def __call__(self, request: ProviderRequest) -> ProviderAudio:
                idx = len(rec.calls)
                rec.calls.append(request)
                if idx < len(rec._replies):
                    item = rec._replies[idx]
                    if isinstance(item, ProviderError):
                        raise item
                    return item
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
    # P0: keyless non-native models synthesize pauses via stitching without emitting a "pause" strip
    # or hosted split NOTE, while still flushing buffered strip NOTEs for unsupported vocal cues.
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
    assert [r.body for r in rec.calls] == ["Hello", "world."]
    rate, ch, width, frames, _ = _read_wav_pcm(out.read_bytes())
    assert (rate, ch, width, frames) == (24000, 1, 2, 10 + 12_000 + 10)
    events = [json.loads(line) for line in err.splitlines()]
    assert [e["event"] for e in events] == ["note", "ok"]
    assert "local-http" in events[0]["message"]
    assert "sigh" in events[0]["message"]
    assert "pause" not in events[0]["message"]


def test_p0_speak_non_native_pause_synthesis_stitches_exact_silence_and_passes_strict_markup(
    tmp_path,
):
    # P0: non-native models synthesize {{pause...}} into exact 24 kHz zero-sample silence PCM,
    # emit zero "pause" strip NOTEs, and pass --strict-markup for pause-only text.
    pcm1 = b"\x11\x22" * 10
    pcm2 = b"\x33\x44" * 10
    rec = _Recorder(
        [
            ProviderAudio("audio/wav", _make_pcm_wav(pcm1)),
            ProviderAudio("audio/wav", _make_pcm_wav(pcm2)),
        ]
    )
    env = {
        "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8880",
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    }
    code, err, out = _run(
        tmp_path,
        rec,
        text="Hello {{pause:500ms}} world.",
        model="local-http",
        voice="alloy",
        env=env,
        progress_mode="json",
        strict_markup=True,
    )
    assert code == 0, err
    assert [r.body for r in rec.calls] == ["Hello", "world."]
    rate, ch, width, frames, pcm = _read_wav_pcm(out.read_bytes())
    assert (rate, ch, width, frames) == (24000, 1, 2, 10 + 12_000 + 10)
    assert pcm == pcm1 + bytes(12_000 * 2) + pcm2
    events = [json.loads(line) for line in err.splitlines()]
    assert [e["event"] for e in events] == ["ok"]


def test_p0_speak_non_native_strict_markup_rejects_unsupported_cue_without_blaming_pause(
    tmp_path, monkeypatch
):
    # P0: --strict-markup on a non-native model fails closed on unsupported cues/spans before
    # resolve_env, provider calls, or WAV write, and never lists "pause" as unsupported.
    env_calls = _spy_resolve_env(monkeypatch)
    rec = _Recorder()
    code, err, out = _run(
        tmp_path,
        rec,
        text="Hello {{pause:500ms}} {{sigh}} world.",
        model=DEEPGRAM_AURA2,
        voice=VOICE_DG,
        env={"DEEPGRAM_API_KEY": "dg-test-key"},
        progress_mode="json",
        strict_markup=True,
    )
    assert code == 1
    assert env_calls == []
    assert rec.calls == []
    assert not out.exists()
    event = json.loads(err.strip())
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"
    assert DEEPGRAM_AURA2 in event["message"]
    assert "sigh" in event["message"]
    assert "pause" not in event["message"]


def test_p1_speak_hosted_non_native_split_note_and_strip_before_split_ordering(tmp_path):
    # P1: hosted non-native provider with >1 spoken segments emits buffered split NOTE after
    # resolve_env (after any strip NOTE) in both text and JSON modes, and emits zero NOTEs on missing key.
    rec_text = _Recorder()
    code_text, err_text, _ = _run(
        tmp_path,
        rec_text,
        text="Hello {{pause:500ms}} {{sigh}} world.",
        model=DEEPGRAM_AURA2,
        voice=VOICE_DG,
        env={"DEEPGRAM_API_KEY": "dg-test-key"},
        progress_mode="text",
    )
    assert code_text == 0, err_text
    strip_line = f"NOTE {DEEPGRAM_AURA2} does not support markup tag sigh; stripped"
    split_line = f"NOTE pause synthesis splits text into 2 hosted requests for {DEEPGRAM_AURA2}"
    assert strip_line in err_text
    assert split_line in err_text
    assert err_text.index(strip_line) < err_text.index(split_line)

    rec_json = _Recorder()
    code_json, err_json, _ = _run(
        tmp_path,
        rec_json,
        text="Hello {{pause:500ms}} {{sigh}} world.",
        model=DEEPGRAM_AURA2,
        voice=VOICE_DG,
        env={"DEEPGRAM_API_KEY": "dg-test-key"},
        progress_mode="json",
    )
    assert code_json == 0, err_json
    events = [json.loads(line) for line in err_json.splitlines()]
    assert [e["event"] for e in events] == ["note", "note", "ok"]
    assert "sigh" in events[0]["message"] and "pause" not in events[0]["message"]
    assert (
        events[1]["message"]
        == f"pause synthesis splits text into 2 hosted requests for {DEEPGRAM_AURA2}"
    )

    rec_fail = _Recorder()
    code_fail, err_fail, _ = _run(
        tmp_path,
        rec_fail,
        text="Hello {{pause:500ms}} world.",
        model=DEEPGRAM_AURA2,
        voice=VOICE_DG,
        env={},
        progress_mode="json",
    )
    assert code_fail == 1
    assert rec_fail.calls == []
    fail_events = [json.loads(line) for line in err_fail.splitlines()]
    assert [e["event"] for e in fail_events] == ["fail"]
    assert fail_events[0]["kind"] == "missing_key"


def test_p1_speak_leading_or_trailing_pause_only_emits_no_hosted_split_note(tmp_path):
    # P1: leading/trailing-only pauses (spoken_segment_count == 1) stitch silence around one
    # request and emit NO hosted split NOTE.
    rec = _Recorder()
    code, err, out = _run(
        tmp_path,
        rec,
        text="{{pause:250ms}} Hello world. {{pause:250ms}}",
        model=DEEPGRAM_AURA2,
        voice=VOICE_DG,
        env={"DEEPGRAM_API_KEY": "dg-test-key"},
        progress_mode="json",
    )
    assert code == 0, err
    assert [r.body for r in rec.calls] == ["Hello world."]
    rate, ch, width, frames, _ = _read_wav_pcm(out.read_bytes())
    assert (rate, ch, width, frames) == (24000, 1, 2, 6_000 + 10 + 6_000)
    events = [json.loads(line) for line in err.splitlines()]
    assert [e["event"] for e in events] == ["ok"]


def test_p0_speak_silence_budget_fails_closed_before_env_provider_and_wav(tmp_path, monkeypatch):
    # P0: silence budget >= MAX_STITCHED_FRAMES fails closed as invalid_input before resolve_env,
    # provider calls, or writing --out; under-budget pause succeeds as positive control.
    monkeypatch.setattr(pause_stitch_mod, "MAX_STITCHED_FRAMES", 24_000)
    env_calls = _spy_resolve_env(monkeypatch)
    rec = _Recorder()
    code, err, out = _run(
        tmp_path,
        rec,
        text="Hi {{pause:1s}} there.",
        model=DEEPGRAM_AURA2,
        voice=VOICE_DG,
        env={"DEEPGRAM_API_KEY": "dg-test-key"},
        progress_mode="json",
    )
    assert code == 1
    assert env_calls == []
    assert rec.calls == []
    assert not out.exists()
    event = json.loads(err.strip())
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"
    assert "24000" in event["message"]

    # Positive control: 500ms (12,000 frames) < 24,000 cap succeeds.
    rec_ok = _Recorder()
    code_ok, err_ok, out_ok = _run(
        tmp_path,
        rec_ok,
        text="Hi {{pause:500ms}} there.",
        model=DEEPGRAM_AURA2,
        voice=VOICE_DG,
        env={"DEEPGRAM_API_KEY": "dg-test-key"},
    )
    assert code_ok == 0, err_ok
    assert out_ok.exists()
    assert [r.body for r in rec_ok.calls] == ["Hi", "there."]


@pytest.mark.parametrize(
    "second_reply",
    [
        pytest.param(ProviderError("rate limited", status=429), id="provider-error"),
        pytest.param(ProviderAudio("audio/wav", b"not-a-wav"), id="invalid-audio"),
    ],
)
def test_p0_speak_mid_chunk_failure_writes_no_wav(tmp_path, second_reply):
    # P0: mid-chunk ProviderError or audio Violation writes nothing to --out and returns FAIL.
    rec = _Recorder([ProviderAudio("audio/wav", VALID_WAV), second_reply])
    code, err, out = _run(
        tmp_path,
        rec,
        text="Hello {{pause:500ms}} world.",
        model=DEEPGRAM_AURA2,
        voice=VOICE_DG,
        env={"DEEPGRAM_API_KEY": "dg-test-key"},
        progress_mode="json",
    )
    assert code == 1
    assert len(rec.calls) == 2
    assert not out.exists()
    events = [json.loads(line) for line in err.splitlines()]
    assert events[-1]["event"] == "fail"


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
