"""run_preflight and run_synth pass the provider spec through: its key names, its body check, the model."""

import dataclasses
import io
import json
import sys

import pytest
from common_helper import Stdin

from scenevoice.cli.main import main
from scenevoice.synth import (
    ProviderError,
    run_preflight,
    run_synth,
)
from scenevoice.synth.check_body_chars import check_body_chars
from scenevoice.synth.check_limits import check_limits
from scenevoice.synth.check_model import check_model
from scenevoice.synth.env_names import ELEVENLABS_ENV_NAMES
from scenevoice.synth.limits import CHAR_LIMITS
from scenevoice.synth.make_elevenlabs_provider import (
    make_elevenlabs_provider,
    validate_elevenlabs_custom_voice,
)
from scenevoice.synth.make_openrouter_provider import validate_openrouter_custom_voice
from scenevoice.synth.make_provider import make_provider
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.provider_registry import (
    DEEPGRAM,
    ELEVENLABS,
    LOCAL_HTTP,
    LOCAL_STARTER,
    OPENROUTER,
    OPENROUTER_GEMINI_MODELS,
    OPENROUTER_MODELS,
    PROVIDERS,
    provider_for_model,
)
from scenevoice.validation import Violation

ALL_MODELS = (
    "google/gemini-3.8-flash-tts",
    "google/gemini-3.8-flash-lite-tts",
    "fish-audio/s3-pro",
    "deepgram-aura-2",
    "deepgram-flux",
    "eleven_flash_v2_5",
    "eleven_v4",
    "local-kokoro",
    "local-kitten",
    "local-piper",
    "local-pocket",
    "local-custom",
    "local-http",
)


def test_p0_providers_registry_contains_only_supported_providers():
    # P0: provider registry exposes OpenRouter, Deepgram, ElevenLabs, Local starter, and Local HTTP (Vertex retired).
    assert PROVIDERS == (OPENROUTER, DEEPGRAM, ELEVENLABS, LOCAL_STARTER, LOCAL_HTTP)


def test_elevenlabs_fields():
    assert ELEVENLABS.models == ("eleven_flash_v2_5", "eleven_v4")
    assert ELEVENLABS.voices is None
    assert ELEVENLABS.env_names == ("ELEVENLABS_API_KEY",) == ELEVENLABS_ENV_NAMES
    assert ELEVENLABS.secret_env_name == "ELEVENLABS_API_KEY"
    assert ELEVENLABS.check_body_limit is check_body_chars
    assert ELEVENLABS.factory is make_elevenlabs_provider


def test_char_limits():
    assert CHAR_LIMITS == {
        "deepgram-aura-2": 2000,
        "deepgram-flux": 2000,
        "eleven_flash_v2_5": 40000,
        "eleven_v4": 10000,
        "local-kokoro": 2500,
        "local-kitten": 2500,
        "local-piper": 2500,
        "local-pocket": 2500,
        "local-custom": 2500,
        "local-http": 2500,
    }


@pytest.mark.parametrize(
    ("model", "spec"),
    [
        ("eleven_v4", ELEVENLABS),
        ("local-kokoro", LOCAL_STARTER),
        ("local-http", LOCAL_HTTP),
    ],
)
def test_known_models_resolve_to_their_provider(model, spec):
    assert provider_for_model(model) is spec


@pytest.mark.parametrize(
    "model",
    ["", "gemini-3.8-flash-tts", "eleven_v3", "kokoro", "qwen3-tts-customvoice", "piper", "hf-tts"],
)
def test_other_models_resolve_to_none(model):
    assert provider_for_model(model) is None


def test_check_model_text_names_all_models():
    violation = check_model("eleven_v3")
    assert violation == Violation(
        "synth-option",
        "model must be one of " + ", ".join(ALL_MODELS) + ", or an OpenRouter author/slug model ID",
    )


def test_check_limits_reports_count_first_then_characters():
    many = [PlanScene(n, "", "a" * 10001) for n in range(1, 1001)]
    bound = lambda s: check_body_chars(s, "eleven_v4")  # noqa: E731
    assert check_limits(many, body_check=bound) == Violation(
        "synth-limit", "1000 scenes exceeds the maximum of 999"
    )
    assert check_limits(many[:1], body_check=bound) == Violation(
        "synth-limit", "body over 10000 characters: scene 1: 10001 characters"
    )


MODEL = "eleven_flash_v2_5"


def test_make_provider_calls_owning_spec_factory(monkeypatch):
    calls = []
    sentinel = object()

    def factory(env, model):
        calls.append((env, model))
        return sentinel

    stand_in = dataclasses.replace(ELEVENLABS, factory=factory)
    module = sys.modules["scenevoice.synth.make_provider"]
    monkeypatch.setattr(module, "provider_for_model", lambda model: stand_in)
    env = {"A": "b"}
    assert make_provider(env, "m") is sentinel
    assert calls == [(env, "m")]


def test_make_provider_unknown_model_raises_provider_error():
    with pytest.raises(ProviderError):
        make_provider({}, "nope")


def test_main_synth_defaults_to_make_provider(monkeypatch):
    seen = []

    def recorder(args, factory):
        seen.append(factory)
        return 0

    monkeypatch.setattr(sys.modules["scenevoice.cli.main"], "run_synth_command", recorder)
    code = main(["synth", "--voice", "voice-id", "--model", MODEL, "--out", "o"])
    assert seen, "run_synth_command was not called"
    assert code == 0
    assert seen[0] is make_provider


WIRING_ENV = {
    "ELEVENLABS_API_KEY": "SeCrEt-key-0123456789",
}


PLAN = json.dumps({"scenes": [{"ordinal": 1, "title": "t", "body": "hello"}]})


def test_preflight_uses_the_spec_key_names(tmp_path):
    fake = dataclasses.replace(ELEVENLABS, env_names=("FAKE_KEY",))
    result = run_preflight(None, Stdin(PLAN), {}, tmp_path / ".env", tmp_path / "out", spec=fake)
    assert result.startswith("Missing:") and "FAKE_KEY" in result


def test_preflight_applies_the_body_check(tmp_path):
    seen = []

    def fake(items):
        seen.append(items)
        return Violation("x", "stop here")

    result = run_preflight(None, Stdin(PLAN), WIRING_ENV, tmp_path / ".env", tmp_path / "out", body_check=fake)
    assert result == "stop here" and len(seen) == 1


def test_run_synth_binds_the_model_into_the_body_check(tmp_path, monkeypatch):
    received = []

    def check(items, model):
        received.append((list(items), model))
        return Violation("x", "stop here")

    stand_in = dataclasses.replace(ELEVENLABS, check_body_limit=check)
    monkeypatch.setattr(sys.modules["scenevoice.synth.run_synth"], "provider_for_model", lambda model: stand_in)
    err = io.StringIO()
    code = run_synth(
        None, Stdin(PLAN), WIRING_ENV, tmp_path / ".env", tmp_path / "out",
        "voice-id", MODEL, None, lambda env, model: None, err,
    )  # fmt: skip
    assert code == 1 and err.getvalue() == "scenevoice synth: FAIL stop here\n"
    assert len(received) == 1
    assert received[0][1] == MODEL and received[0][0][0].body == "hello"


def test_keyless_spec_never_reads_key_file_or_dotenv_key_leak_criterion(tmp_path):
    """Key-leak criterion: a spec with no env names must not open a key file or `.env` (D9)."""
    from preflight_helper import plan_bytes

    from scenevoice.synth import PreflightResult

    keyless = dataclasses.replace(ELEVENLABS, env_names=())
    plan = tmp_path / "plan.json"
    plan.write_bytes(plan_bytes())
    broken_key_file = tmp_path / "keys.env"
    broken_key_file.write_bytes(b"\xff\xfe not a key file \x00")
    if sys.platform != "win32":
        broken_key_file.chmod(0o000)
    unreadable_dotenv = tmp_path / "dotenv-dir"
    unreadable_dotenv.mkdir()  # a directory: reading it as .env fails
    try:
        result = run_preflight(
            plan, None, {}, unreadable_dotenv, tmp_path / "out",
            spec=keyless, key_file_path=broken_key_file,
        )  # fmt: skip
    finally:
        if sys.platform != "win32":
            broken_key_file.chmod(0o600)
    assert isinstance(result, PreflightResult), result
    assert result.env == {}


def test_p0_openrouter_gemini_vs_fish_s3_pro_limits_and_voices():
    # P0: fish-audio/s3-pro is in OPENROUTER_MODELS (not OPENROUTER_GEMINI_MODELS), has no static voice list,
    # and enforces 10,000-char limit instead of Gemini's 8,000-byte UTF-8 limit.
    assert OPENROUTER_GEMINI_MODELS == (
        "google/gemini-3.8-flash-tts",
        "google/gemini-3.8-flash-lite-tts",
    )
    assert OPENROUTER_MODELS == (*OPENROUTER_GEMINI_MODELS, "fish-audio/s3-pro")
    assert OPENROUTER.models == OPENROUTER_MODELS
    assert OPENROUTER.static_voices_for("fish-audio/s3-pro") is None
    assert OPENROUTER.default_voices_by_model is not None
    assert "fish-audio/s3-pro" not in OPENROUTER.default_voices_by_model
    assert set(OPENROUTER.default_voices_by_model) == set(OPENROUTER_GEMINI_MODELS)

    # 3000 3-byte UTF-8 chars = 9000 bytes (> 8000 Gemini byte limit) but 3000 chars (<= 10000 fish-audio limit).
    utf8_scene = [PlanScene(1, "t", "\u20ac" * 3000)]
    assert OPENROUTER.check_body_limit(utf8_scene, "fish-audio/s3-pro") is None
    gemini_violation = OPENROUTER.check_body_limit(utf8_scene, "google/gemini-3.8-flash-tts")
    assert gemini_violation is not None and "8000 UTF-8 bytes" in gemini_violation.message

    over_chars = [PlanScene(1, "t", "a" * 10_001)]
    fish_violation = OPENROUTER.check_body_limit(over_chars, "fish-audio/s3-pro")
    assert fish_violation is not None and "10000 characters" in fish_violation.message


def test_p0_provider_spec_cloning_metadata_and_cloning_support_for():
    # P0: ProviderSpec declarative cloning metadata and cloning_support_for cover all providers and custom slugs.
    assert OPENROUTER.cloning_support_for("fish-audio/s3-pro") is True
    assert OPENROUTER.cloning_support_for("google/gemini-3.8-flash-tts") is False
    assert OPENROUTER.cloning_support_for("google/gemini-3.8-flash-lite-tts") is False
    assert OPENROUTER.cloning_support_for("openai/gpt-audio-mini") is None
    assert OPENROUTER.cloning_support_for("not-a-valid-slug") is False

    assert LOCAL_STARTER.cloning_support_for("local-pocket") is True
    assert LOCAL_STARTER.cloning_support_for("local-custom") is None
    assert LOCAL_STARTER.cloning_support_for("local-kokoro") is False

    assert LOCAL_HTTP.cloning_support_for("local-http") is None

    assert DEEPGRAM.cloning_support_for("deepgram-aura-2") is False
    assert ELEVENLABS.cloning_support_for("eleven_flash_v2_5") is None
    assert ELEVENLABS.cloning_support_for("eleven_v4") is None

    assert OPENROUTER.sends_voice_ref_text is True
    assert LOCAL_HTTP.sends_voice_ref_text is True
    assert LOCAL_STARTER.sends_voice_ref_text is False
    assert DEEPGRAM.sends_voice_ref_text is False
    assert ELEVENLABS.sends_voice_ref_text is False
    assert OPENROUTER.validate_custom_voice is validate_openrouter_custom_voice
    assert ELEVENLABS.validate_custom_voice is validate_elevenlabs_custom_voice
    assert LOCAL_STARTER.validate_custom_voice is None


def test_p0_resolve_custom_voice_populates_elevenlabs_link(tmp_path):
    # P0: resolve_custom_voice populates ResolvedCustomVoice.elevenlabs from get_voice(slug) (None when unlinked, ElevenLabsVoiceLink when linked).
    import wave

    from scenevoice.synth.resolved_custom_voice import resolve_custom_voice
    from scenevoice.voices import ElevenLabsVoiceLink, add_voice, set_voice_elevenlabs

    wav_path = tmp_path / "ref.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x10" * 48000)
    env = {"SCENEVOICE_VOICES_DIR": str(tmp_path / "voices")}
    rec = add_voice("alice", wav_path, env=env)

    unlinked = resolve_custom_voice("custom:alice", env)
    assert unlinked.elevenlabs is None

    link = ElevenLabsVoiceLink(voice_id="el_voice_123", ref_sha256=rec.sha256)
    set_voice_elevenlabs("alice", link, env=env)
    linked = resolve_custom_voice("custom:alice", env)
    assert linked.elevenlabs == link


def test_p0_validate_elevenlabs_custom_voice_rules():
    # P0: validate_elevenlabs_custom_voice fails closed offline on missing link or ref_sha256 drift, and passes when linked & synced.
    from scenevoice.synth.resolved_custom_voice import ResolvedCustomVoice
    from scenevoice.voices import ElevenLabsVoiceLink

    sha = "a" * 64
    other_sha = "b" * 64
    unlinked = ResolvedCustomVoice("alice", b"wav", sha, None, elevenlabs=None)
    v_unlinked = validate_elevenlabs_custom_voice(unlinked)
    assert isinstance(v_unlinked, Violation)
    assert "not linked" in v_unlinked.message.lower()
    assert "scenevoice voices upload alice --provider elevenlabs" in v_unlinked.message
    assert "voices clone" not in v_unlinked.message

    drifted = ResolvedCustomVoice(
        "alice", b"wav", sha, None, elevenlabs=ElevenLabsVoiceLink("el_123", other_sha)
    )
    v_drifted = validate_elevenlabs_custom_voice(drifted)
    assert isinstance(v_drifted, Violation)
    assert "sha256" in v_drifted.message.lower() or "changed" in v_drifted.message.lower()
    assert "scenevoice voices unlink alice --provider elevenlabs" in v_drifted.message
    assert "scenevoice voices upload alice --provider elevenlabs" in v_drifted.message
    assert "voices clone" not in v_drifted.message

    synced = ResolvedCustomVoice(
        "alice", b"wav", sha, None, elevenlabs=ElevenLabsVoiceLink("el_123", sha)
    )
    assert validate_elevenlabs_custom_voice(synced) is None
