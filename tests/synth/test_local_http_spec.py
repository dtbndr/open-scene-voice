"""LOCAL_HTTP provider spec, readiness, factory error isolation, instruction forwarding, and keyless env wiring."""

from __future__ import annotations

import io
import struct
import sys
import wave
from pathlib import Path

import pytest
from run_synth_helper import Recorder, run

from scenevoice.keys import KEY_NAMES
from scenevoice.progress import Failure
from scenevoice.synth import MODELS, ProviderAudio, ProviderError, ProviderRequest
from scenevoice.synth.limits import CHAR_LIMITS
from scenevoice.synth.local_http_ready import local_http_not_ready
from scenevoice.synth.make_local_http_provider import make_local_http_provider
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.provider_registry import PROVIDERS, provider_for_model
from scenevoice.synth.synth_scenes import synth_scenes
from scenevoice.tools.local_http import LocalHttpError, find_local_http
from scenevoice.tools.settings import LOCAL_HTTP_MODEL, LOCAL_HTTP_URL
from scenevoice.web.tools_cache import PROVIDER_TOOLS

MODEL = "local-http"
SENTINEL = "sk-or-SENTINEL-must-never-be-read"


def _pcm16_wav(sample_rate: int = 24000, frames: int = 400) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 10000) * frames)
    return buf.getvalue()


def _ready_env(tmp_path: Path, *, url: str = "http://127.0.0.1:8000", model: str | None = None) -> dict[str, str]:
    env = {
        LOCAL_HTTP_URL: url,
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    }
    if model is not None:
        env[LOCAL_HTTP_MODEL] = model
    return env


def test_p1_local_http_spec_is_registered_keyless_with_instruction_and_2500_char_cap():
    # P1: --model local-http resolves to LOCAL_HTTP (keyless, free-form voice, accepts instruction, rejects language, local alignment, 2500-char cap).
    assert MODEL in MODELS
    assert [spec.id for spec in PROVIDERS][-1] == "local_http"
    spec = provider_for_model(MODEL)
    assert spec is not None
    assert spec.id == "local_http"
    assert spec.models == (MODEL,)
    assert getattr(spec, "display_name", None) == "Local HTTP"
    assert spec.voices is None
    assert spec.env_names == () and spec.secret_env_name == ""
    assert spec.accepts_instruction is True
    assert spec.local_alignment is True
    assert spec.unsupported_label == "a Local HTTP model"
    assert spec.check_ready is local_http_not_ready
    assert spec.factory is make_local_http_provider
    assert CHAR_LIMITS.get(MODEL) == 2500
    assert PROVIDER_TOOLS.get("local_http") == "local-http"


def test_p1_local_http_not_ready_checks_presence_without_network(tmp_path):
    # P1: local_http_not_ready delegates to find_local_http with zero network I/O.
    assert local_http_not_ready(_ready_env(tmp_path), MODEL) is None
    missing = local_http_not_ready({"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}, MODEL)
    assert missing is not None and LOCAL_HTTP_URL in missing
    bad_url = local_http_not_ready(_ready_env(tmp_path, url="https://example.com"), MODEL)
    assert bad_url is not None and "http://" in bad_url


def test_p0_make_local_http_provider_refuses_unready_env_and_blank_body(tmp_path):
    # P0: unready env or blank scene text raises ProviderError with kind="invalid_input".
    with pytest.raises(ProviderError) as unready_exc:
        make_local_http_provider({"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}, MODEL)
    assert unready_exc.value.kind == "invalid_input"

    provider = make_local_http_provider(_ready_env(tmp_path), MODEL)
    with pytest.raises(ProviderError) as blank_exc:
        provider(ProviderRequest("   ", None, None, "alloy", None))
    assert blank_exc.value.kind == "invalid_input"


@pytest.mark.parametrize(
    ("err", "expected_status", "expected_kind"),
    [
        pytest.param(LocalHttpError("HTTP 401", status=401, kind="other"), 401, "other", id="http-401-not-bad-key"),
        pytest.param(LocalHttpError("HTTP 429", status=429, kind="other"), 429, "other", id="http-429-not-quota"),
        pytest.param(LocalHttpError("HTTP 400", status=400, kind="other"), 400, "other", id="http-400"),
        pytest.param(LocalHttpError("redirect HTTP 302", status=302, kind="other"), 302, "other", id="http-302"),
        pytest.param(LocalHttpError("unexpected HTTP 204", status=204, kind="other"), 204, "other", id="http-204"),
        pytest.param(LocalHttpError("response exceeded", status=200, kind="other"), 200, "other", id="oversize-or-nonwav"),
        pytest.param(LocalHttpError("HTTP 503", status=503, kind="provider_down"), 503, "provider_down", id="http-503"),
        pytest.param(LocalHttpError("timed out", status=None, kind="provider_down"), None, "provider_down", id="transport-timeout"),
        pytest.param(LocalHttpError("blank", status=None, kind="invalid_input"), None, "invalid_input", id="blank-text"),
    ],
)
def test_p0_make_local_http_provider_preserves_status_and_strict_kind(tmp_path, monkeypatch, err, expected_status, expected_kind):
    # P0 (WS63-01 error kind isolation): ProviderError always carries err.status and explicit err.kind (never None).
    called: list[tuple] = []

    def fake_synth(base_url, model, voice, text, *, instruction=None):
        called.append((base_url, model, voice, text, instruction))
        return err

    monkeypatch.setattr(sys.modules["scenevoice.synth.make_local_http_provider"], "synthesize_local_http", fake_synth, raising=False)
    provider = make_local_http_provider(_ready_env(tmp_path), MODEL)
    with pytest.raises(ProviderError) as exc:
        provider(ProviderRequest("Hello world.", None, None, "alloy", None))
    assert len(called) == 1
    assert exc.value.status == expected_status
    assert exc.value.kind == expected_kind
    assert exc.value.kind is not None


@pytest.mark.parametrize(
    ("model_env", "err", "expect_hint"),
    [
        pytest.param(None, LocalHttpError("HTTP 500: boom", status=500, kind="provider_down"), True, id="default-model-500"),
        pytest.param(None, LocalHttpError("HTTP 404: not found", status=404, kind="other"), True, id="default-model-404"),
        pytest.param("mlx-community/Qwen3-TTS", LocalHttpError("HTTP 500: boom", status=500, kind="provider_down"), False, id="explicit-model-500"),
        pytest.param(None, LocalHttpError("timed out", status=None, kind="provider_down"), False, id="default-model-transport"),
        pytest.param(None, LocalHttpError("unreadable audio", status=200, kind="other"), False, id="default-model-200"),
    ],
)
def test_p1_make_local_http_provider_model_hint_on_4xx_5xx_with_default_model(
    tmp_path, monkeypatch, model_env, err, expect_hint
):
    # P1 (WS63 end-smoke 2A): append SCENEVOICE_LOCAL_HTTP_MODEL hint only on 4xx/5xx when using default tts-1, preserving status and kind.
    def fake_synth(base_url, model, voice, text, *, instruction=None):
        return err

    monkeypatch.setattr(sys.modules["scenevoice.synth.make_local_http_provider"], "synthesize_local_http", fake_synth, raising=False)
    provider = make_local_http_provider(_ready_env(tmp_path, model=model_env), MODEL)
    with pytest.raises(ProviderError) as exc:
        provider(ProviderRequest("Hello world.", None, None, "alloy", None))
    assert exc.value.status == err.status
    assert exc.value.kind == err.kind
    hint = "(set SCENEVOICE_LOCAL_HTTP_MODEL if your server requires a specific model name)"
    if expect_hint:
        assert hint in str(exc.value)
    else:
        assert LOCAL_HTTP_MODEL not in str(exc.value)


@pytest.mark.parametrize("status", [401, 429])
def test_p0_synth_scenes_never_maps_local_http_401_or_429_to_bad_key_or_quota(tmp_path, monkeypatch, status):
    # P0 (WS63-01): synth_scenes must emit kind="other" (preserving status), never "bad_key" or "quota".
    def fake_synth(base_url, model, voice, text, *, instruction=None):
        return LocalHttpError(f"HTTP {status}", status=status, kind="other")

    monkeypatch.setattr(sys.modules["scenevoice.synth.make_local_http_provider"], "synthesize_local_http", fake_synth, raising=False)
    provider = make_local_http_provider(_ready_env(tmp_path), MODEL)
    out_dir = tmp_path / "out"
    (out_dir / "audio").mkdir(parents=True)
    scene = PlanScene(1, "Intro", "Hello world.")
    failure = synth_scenes([scene], None, "alloy", out_dir, provider, lambda _t: None, plan=[scene])
    assert isinstance(failure, Failure)
    assert failure.kind == "other"
    assert failure.status == status


def test_p1_make_local_http_provider_forwards_instruction_and_returns_wav(tmp_path, monkeypatch):
    # P1: --instruction is forwarded to synthesize_local_http and WAV bytes return as ProviderAudio("audio/wav", ...).
    wav = _pcm16_wav()
    seen: list[tuple] = []

    def fake_synth(base_url, model, voice, text, *, instruction=None):
        seen.append((base_url, model, voice, text, instruction))
        return wav

    monkeypatch.setattr(sys.modules["scenevoice.synth.make_local_http_provider"], "synthesize_local_http", fake_synth, raising=False)
    provider = make_local_http_provider(_ready_env(tmp_path, model="my-model"), MODEL)
    audio = provider(ProviderRequest("Hello world.", None, None, "alloy", "Speak calmly."))
    assert seen == [("http://127.0.0.1:8000", "my-model", "alloy", "Hello world.", "Speak calmly.")]
    assert audio == ProviderAudio("audio/wav", wav)


def test_p1_run_synth_forwards_scenevoice_tools_file_and_withholds_keys_key_leak_criterion(tmp_path):
    # P1 + security (key leak): _keyless_factory_env forwards SCENEVOICE_TOOLS_FILE so find_local_http ignores
    # $XDG_CONFIG_HOME/scenevoice/tools.env when SCENEVOICE_LOCAL_HTTP_MODEL is unset; never reads keys.env/.env.
    xdg_tools = tmp_path / "xdg" / "scenevoice" / "tools.env"
    xdg_tools.parent.mkdir(parents=True)
    xdg_tools.write_text(f"{LOCAL_HTTP_MODEL}=wrong-default-model\n", encoding="utf-8")

    custom_tools = tmp_path / "custom-tools.env"
    custom_tools.write_text(f"{LOCAL_HTTP_URL}=http://127.0.0.1:8123\n", encoding="utf-8")

    dotenv = tmp_path / ".env"
    dotenv.write_text(f"OPENROUTER_API_KEY={SENTINEL}\nVERTEX_AUTHORIZATION_KEY={SENTINEL}\n", encoding="utf-8")
    keys = tmp_path / "keys.env"
    keys.write_text("not a valid key file\x00\xff", encoding="utf-8")

    env = {
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
        "HOME": str(tmp_path),
        "SCENEVOICE_TOOLS_FILE": str(custom_tools),
        "OPENROUTER_API_KEY": SENTINEL,
        "ELEVENLABS_API_KEY": SENTINEL,
    }
    rec = Recorder()
    code, err = run(
        tmp_path,
        rec,
        env=env,
        model=MODEL,
        voice="alloy",
        instruction="Warm narrator.",
        dotenv_path=dotenv,
        key_file_path=keys,
    )
    assert code == 0, err
    assert SENTINEL not in err
    assert len(rec.envs) == 1
    passed = rec.envs[0]
    assert not (set(KEY_NAMES) & set(passed))
    assert SENTINEL not in passed.values()
    assert passed.get("SCENEVOICE_TOOLS_FILE") == str(custom_tools)
    found = find_local_http(passed)
    assert not isinstance(found, str)
    assert found.base_url == "http://127.0.0.1:8123"
    assert found.model == "tts-1"


def test_p1_local_http_scene_redo_checks_instruction_mismatch(tmp_path):
    # P1: --scene N checks --instruction against synth_record.json for local-http.
    env = _ready_env(tmp_path)
    rec = Recorder()
    code, err = run(tmp_path, rec, env=env, model=MODEL, voice="alloy", instruction="Warm.")
    assert code == 0, err

    # Matching instruction succeeds.
    rec_ok = Recorder()
    code_ok, err_ok = run(tmp_path, rec_ok, env=env, model=MODEL, voice="alloy", instruction="Warm.", scene=1)
    assert code_ok == 0, err_ok
    assert len(rec_ok.models) == 1

    # Mismatched instruction fails before calling provider.
    rec_bad = Recorder()
    code_bad, err_bad = run(tmp_path, rec_bad, env=env, model=MODEL, voice="alloy", instruction="Fast.", scene=1)
    assert code_bad == 1 and "instruction" in err_bad
    assert rec_bad.models == []


def _make_voice_library(
    tmp_path: Path,
    slug: str = "alice",
    *,
    transcript: str | None = "Hello reference.",
    raw_transcript: str | None = None,
) -> tuple[Path, bytes]:
    import json

    from scenevoice.voices import add_voice, voice_wav_path

    voices_root = tmp_path / "voices"
    src_wav = tmp_path / f"{slug}_src.wav"
    src_wav.write_bytes(_pcm16_wav(sample_rate=24000, frames=48000))
    env = {"SCENEVOICE_VOICES_DIR": str(voices_root)}
    add_voice(slug, src_wav, transcript=transcript, env=env)
    if raw_transcript is not None:
        meta_path = voices_root / slug / "voice.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["transcript"] = raw_transcript
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    wav_bytes = voice_wav_path(slug, env=env).read_bytes()
    return voices_root, wav_bytes


def test_p0_check_custom_voice_syntax_local_http_dual_mode_and_explicit_override() -> None:
    # P0: LOCAL_HTTP.cloning_support_for("local-http") is None (dual-mode); check_custom_voice_syntax accepts both
    # preset and valid custom:<slug>, rejects invalid custom:<slug>, and honors explicit supports_cloning overrides.
    from scenevoice.synth import LOCAL_HTTP
    from scenevoice.synth.resolved_custom_voice import check_custom_voice_syntax

    assert LOCAL_HTTP.cloning_support_for(MODEL) is None
    assert check_custom_voice_syntax(MODEL, "alloy") is None
    assert check_custom_voice_syntax(MODEL, "custom:alice") is None
    assert check_custom_voice_syntax(MODEL, "custom:BAD_SLUG") is not None

    # Explicit supports_cloning=False / True still overrides ProviderSpec metadata.
    assert check_custom_voice_syntax(MODEL, "custom:alice", supports_cloning=False) is not None
    assert check_custom_voice_syntax(MODEL, "alloy", supports_cloning=False) is None
    assert check_custom_voice_syntax(MODEL, "alloy", supports_cloning=True) is not None
    assert check_custom_voice_syntax(MODEL, "custom:alice", supports_cloning=True) is None


def test_p0_make_local_http_provider_custom_voice_routes_to_clone_and_preserves_error_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P0 (WS63-01 + WS78 dual-mode): custom_voice routes to clone_local_http with wav_bytes/ref_text/instruction,
    # preserves 401/429 -> kind="other" and SCENEVOICE_LOCAL_HTTP_MODEL hint; custom_voice=None keeps
    # synthesize_local_http with the exact existing signature.
    from scenevoice.synth.resolved_custom_voice import ResolvedCustomVoice

    out_wav = _pcm16_wav()
    ref_wav = _pcm16_wav(frames=160)
    resolved = ResolvedCustomVoice("alice", ref_wav, "a" * 64, "Ref line.")

    clone_calls: list[tuple] = []
    synth_calls: list[tuple] = []

    def fake_clone(
        base_url,
        model,
        text,
        ref_audio_wav,
        *,
        ref_text=None,
        instruction=None,
        prefer_temp_path=False,
        on_temp_path_fallback=None,
    ):
        clone_calls.append((base_url, model, text, ref_audio_wav, ref_text, instruction))
        return out_wav

    def fake_synth(base_url, model, voice, text, *, instruction=None):
        synth_calls.append((base_url, model, voice, text, instruction))
        return out_wav

    mod = sys.modules["scenevoice.synth.make_local_http_provider"]
    monkeypatch.setattr(mod, "clone_local_http", fake_clone, raising=False)
    monkeypatch.setattr(mod, "synthesize_local_http", fake_synth, raising=False)

    # Custom voice routes exclusively to clone_local_http.
    prov_clone = make_local_http_provider(_ready_env(tmp_path, model="qwen-base"), MODEL, custom_voice=resolved)
    audio = prov_clone(ProviderRequest("Hello clone.", None, None, "custom:alice", "Warm."))
    assert audio == ProviderAudio("audio/wav", out_wav)
    assert clone_calls == [("http://127.0.0.1:8000", "qwen-base", "Hello clone.", ref_wav, "Ref line.", "Warm.")]
    assert synth_calls == []

    # Preset (custom_voice=None) keeps exact existing synthesize_local_http signature.
    prov_preset = make_local_http_provider(_ready_env(tmp_path, model="qwen-base"), MODEL)
    audio_p = prov_preset(ProviderRequest("Hello preset.", None, None, "alloy", "Calm."))
    assert audio_p == ProviderAudio("audio/wav", out_wav)
    assert synth_calls == [("http://127.0.0.1:8000", "qwen-base", "alloy", "Hello preset.", "Calm.")]

    # Error-kind isolation (401/429 -> other) and default-model hint on clone path.
    for status in (401, 429):
        monkeypatch.setattr(
            mod,
            "clone_local_http",
            lambda *a, s=status, **k: LocalHttpError(f"HTTP {s}", status=s, kind="other"),
            raising=False,
        )
        prov_err = make_local_http_provider(_ready_env(tmp_path), MODEL, custom_voice=resolved)
        with pytest.raises(ProviderError) as exc:
            prov_err(ProviderRequest("Hello.", None, None, "custom:alice", None))
        assert exc.value.status == status
        assert exc.value.kind == "other"
        assert LOCAL_HTTP_MODEL in str(exc.value)


def test_p0_make_local_http_provider_latches_temp_path_fallback_across_scenes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P0: make_local_http_provider passes prefer_temp_path=False on scene 1, latches prefer_temp_path=True on
    # scene 2+ once on_temp_path_fallback() fires, and leaves preset (custom_voice=None) calls untouched.
    from scenevoice.synth.resolved_custom_voice import ResolvedCustomVoice

    out_wav = _pcm16_wav()
    ref_wav = _pcm16_wav(frames=160)
    resolved = ResolvedCustomVoice("alice", ref_wav, "a" * 64, "Ref line.")
    seen_clone: list[dict[str, object]] = []
    seen_synth: list[tuple] = []

    def fake_clone(base_url, model, text, ref_audio_wav, **kwargs):
        seen_clone.append({"text": text, **kwargs})
        cb = kwargs.get("on_temp_path_fallback")
        if len(seen_clone) == 1 and callable(cb):
            cb()
        return out_wav

    def fake_synth(base_url, model, voice, text, *, instruction=None):
        seen_synth.append((base_url, model, voice, text, instruction))
        return out_wav

    mod = sys.modules["scenevoice.synth.make_local_http_provider"]
    monkeypatch.setattr(mod, "clone_local_http", fake_clone, raising=False)
    monkeypatch.setattr(mod, "synthesize_local_http", fake_synth, raising=False)

    prov_clone = make_local_http_provider(_ready_env(tmp_path, model="qwen-base"), MODEL, custom_voice=resolved)
    assert prov_clone(ProviderRequest("Scene 1.", None, None, "custom:alice", None)) == ProviderAudio("audio/wav", out_wav)
    assert prov_clone(ProviderRequest("Scene 2.", None, None, "custom:alice", None)) == ProviderAudio("audio/wav", out_wav)
    assert prov_clone(ProviderRequest("Scene 3.", None, None, "custom:alice", None)) == ProviderAudio("audio/wav", out_wav)

    assert len(seen_clone) == 3
    assert seen_clone[0].get("prefer_temp_path") is False
    assert callable(seen_clone[0].get("on_temp_path_fallback"))
    assert seen_clone[1].get("prefer_temp_path") is True
    assert seen_clone[2].get("prefer_temp_path") is True

    # Preset provider is unaffected.
    prov_preset = make_local_http_provider(_ready_env(tmp_path, model="qwen-base"), MODEL)
    assert prov_preset(ProviderRequest("Preset.", None, None, "alloy", None)) == ProviderAudio("audio/wav", out_wav)
    assert len(seen_synth) == 1


def test_p0_run_synth_local_http_custom_voice_provenance_fail_closed_and_keyless(tmp_path: Path) -> None:
    # P0 + security (key leak): run_synth with local-http + custom:<slug> resolves custom_voice once, never reads
    # keys.env/.env, records voice_ref_sha256 + stripped voice_ref_text (None when blank), fails closed on --scene N
    # if either voice_ref_sha256 or voice_ref_text drifts, and keeps preset local-http provenance as None/None.
    import hashlib
    import json

    voices_root, ref_wav = _make_voice_library(tmp_path, "alice", raw_transcript="  Hello reference.  ")
    live_sha = hashlib.sha256(ref_wav).hexdigest()
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"OPENROUTER_API_KEY={SENTINEL}\n", encoding="utf-8")
    keys = tmp_path / "keys.env"
    keys.write_text("not a valid key file\x00\xff", encoding="utf-8")
    env = {
        **_ready_env(tmp_path),
        "SCENEVOICE_VOICES_DIR": str(voices_root),
        "OPENROUTER_API_KEY": SENTINEL,
    }

    seen_custom_voices: list[object] = []

    class _CustomRecorder(Recorder):
        def factory(self, factory_env, model, directory=None, custom_voice=None):
            seen_custom_voices.append(custom_voice)
            return super().factory(factory_env, model, directory=directory)

    rec = _CustomRecorder()
    out_clone = tmp_path / "out_clone"
    code, err = run(
        tmp_path,
        rec,
        env=env,
        model=MODEL,
        voice="custom:alice",
        out_dir=out_clone,
        dotenv_path=dotenv,
        key_file_path=keys,
    )
    assert code == 0, err
    assert SENTINEL not in err
    assert len(seen_custom_voices) == 1
    assert getattr(seen_custom_voices[0], "sha256", None) == live_sha
    assert not (set(KEY_NAMES) & set(rec.envs[0]))

    recorded = json.loads((out_clone / "synth_record.json").read_text(encoding="utf-8"))
    assert recorded["scenes"][0]["voice"] == "custom:alice"
    assert recorded["scenes"][0]["voice_ref_sha256"] == live_sha
    assert recorded["scenes"][0]["voice_ref_text"] == "Hello reference."

    # Mutate transcript in voice.json -> --scene 1 fails closed on voice_ref_text before provider call.
    meta_path = voices_root / "alice" / "voice.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["transcript"] = "Different transcript."
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    rec_drift_text = _CustomRecorder()
    code_dt, err_dt = run(
        tmp_path, rec_drift_text, env=env, model=MODEL, voice="custom:alice", out_dir=out_clone, scene=1
    )
    assert code_dt == 1 and "voice_ref_text" in err_dt
    assert rec_drift_text.models == []

    # Restore transcript, mutate reference.wav -> --scene 1 fails closed on voice_ref_sha256.
    meta["transcript"] = "  Hello reference.  "
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    (voices_root / "alice" / "reference.wav").write_bytes(_pcm16_wav(sample_rate=24000, frames=48100))
    rec_drift_sha = _CustomRecorder()
    code_ds, err_ds = run(
        tmp_path, rec_drift_sha, env=env, model=MODEL, voice="custom:alice", out_dir=out_clone, scene=1
    )
    assert code_ds == 1 and "voice_ref_sha256" in err_ds
    assert rec_drift_sha.models == []

    # Whitespace-only transcript records voice_ref_text=None (matching clone_local_http x_vector_only_mode).
    _make_voice_library(tmp_path, "blankref", raw_transcript="   \t ")
    rec_blank = _CustomRecorder()
    out_blank = tmp_path / "out_blank"
    code_b, err_b = run(tmp_path, rec_blank, env=env, model=MODEL, voice="custom:blankref", out_dir=out_blank)
    assert code_b == 0, err_b
    rec_b_json = json.loads((out_blank / "synth_record.json").read_text(encoding="utf-8"))
    assert rec_b_json["scenes"][0]["voice_ref_text"] is None

    # Preset local-http synth passes custom_voice=None and writes voice_ref_sha256=None, voice_ref_text=None.
    seen_custom_voices.clear()
    rec_preset = _CustomRecorder()
    out_preset = tmp_path / "out_preset"
    code_p, err_p = run(tmp_path, rec_preset, env=env, model=MODEL, voice="alloy", out_dir=out_preset)
    assert code_p == 0, err_p
    assert seen_custom_voices == [None]
    rec_p_json = json.loads((out_preset / "synth_record.json").read_text(encoding="utf-8"))
    assert rec_p_json["scenes"][0].get("voice_ref_sha256") is None
    assert rec_p_json["scenes"][0].get("voice_ref_text") is None


def test_p0_run_speak_local_http_dual_mode_custom_and_preset(tmp_path: Path) -> None:
    # P0: run_speak with local-http supports both custom:<slug> (resolving custom_voice once) and preset voices.
    import hashlib

    from scenevoice.synth.run_speak import run_speak

    voices_root, ref_wav = _make_voice_library(tmp_path, "alice", transcript="Hello ref.")
    live_sha = hashlib.sha256(ref_wav).hexdigest()
    env = {**_ready_env(tmp_path), "SCENEVOICE_VOICES_DIR": str(voices_root)}
    wav_out = _pcm16_wav()

    seen: list[object] = []

    def _factory(factory_env, model, *, directory=None, custom_voice=None):
        seen.append(custom_voice)
        return lambda req: ProviderAudio("audio/wav", wav_out)

    out_dir = tmp_path / "speak"
    out_dir.mkdir()
    err_c = io.StringIO()
    code_c = run_speak(
        "Cloned line.", None, env, tmp_path / ".env", out_dir / "clone.wav",
        "custom:alice", MODEL, None, _factory, err_c,
    )
    assert code_c == 0, err_c.getvalue()
    assert len(seen) == 1 and getattr(seen[0], "sha256", None) == live_sha

    err_p = io.StringIO()
    code_p = run_speak(
        "Preset line.", None, env, tmp_path / ".env", out_dir / "preset.wav",
        "alloy", MODEL, None, _factory, err_p,
    )
    assert code_p == 0, err_p.getvalue()
    assert len(seen) == 2 and seen[1] is None
