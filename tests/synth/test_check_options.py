"""check_elevenlabs_options owns the wording of both refusals; callers compare against it, not against a copy."""

import io
import json

import pytest

from scenevoice.synth import check_custom_voice_syntax, run_synth
from scenevoice.synth.check_elevenlabs_options import check_elevenlabs_options
from scenevoice.synth.check_instruction import check_instruction
from scenevoice.synth.check_model import check_model
from scenevoice.synth.check_scene import check_scene
from scenevoice.synth.check_voice import check_voice
from scenevoice.synth.voices import VOICES
from scenevoice.validation import Violation

CONTRACT_VOICES = [
    "Achernar",
    "Achird",
    "Algenib",
    "Algieba",
    "Alnilam",
    "Aoede",
    "Autonoe",
    "Callirrhoe",
    "Charon",
    "Despina",
    "Enceladus",
    "Erinome",
    "Fenrir",
    "Gacrux",
    "Iapetus",
    "Kore",
    "Laomedeia",
    "Leda",
    "Orus",
    "Puck",
    "Pulcherrima",
    "Rasalgethi",
    "Sadachbia",
    "Sadaltager",
    "Schedar",
    "Sulafat",
    "Umbriel",
    "Vindemiatrix",
    "Zephyr",
    "Zubenelgenubi",
]


def test_every_prebuilt_voice_is_accepted():
    assert all(check_voice(voice) is None for voice in CONTRACT_VOICES)


@pytest.mark.parametrize("voice", ["charon", "", "Nobody"])
def test_voice_rejected(voice):
    assert isinstance(check_voice(voice), Violation)


def test_voices_tuple():
    assert list(VOICES) == CONTRACT_VOICES


def test_voice_message_and_kind():
    violation = check_voice("Nobody")
    assert violation is not None
    assert violation.rule == "synth-option"
    assert (
        violation.message
        == "voice must be one of the 30 prebuilt Gemini voices (see docs/cli.md)"
    )


def test_instruction_accepted_and_blank_or_unencodable_rejected():
    assert check_instruction("Narrate calmly.") is None
    for text in ("", "   ", "\ud800"):
        assert isinstance(check_instruction(text), Violation)


MODEL_MESSAGE = (
    "model must be one of google/gemini-3.8-flash-tts, google/gemini-3.8-flash-lite-tts, "
    "fish-audio/s3-pro, "
    "deepgram-aura-2, deepgram-flux, eleven_flash_v2_5, eleven_v4, "
    "local-kokoro, local-kitten, local-piper, local-pocket, local-custom, local-http, "
    "or an OpenRouter author/slug model ID"
)


@pytest.mark.parametrize("scene,count", [(1, 5), (5, 5)])
def test_in_range_scene_passes(scene, count):
    assert check_scene(scene, count) is None


@pytest.mark.parametrize("scene", [0, 6])
def test_out_of_range_scene_is_refused_naming_scene_count(scene):
    violation = check_scene(scene, 5)
    assert isinstance(violation, Violation)
    assert violation.rule == "scene"
    assert violation.message == f"--scene {scene} is out of range (the plan has 5 scenes)"


@pytest.mark.parametrize("model", ["eleven_flash_v2_5", "eleven_v4"])
def test_model_accepted(model):
    assert check_model(model) is None


@pytest.mark.parametrize("model", ["", "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "kokoro"])
def test_model_rejected(model):
    violation = check_model(model)
    assert isinstance(violation, Violation)
    assert violation.rule == "synth-option"
    assert violation.message == MODEL_MESSAGE


def test_instruction_is_refused_with_its_exact_message_even_when_blank():
    for instruction in ("calm", ""):
        result = check_elevenlabs_options(instruction)
        assert isinstance(result, Violation)
        assert result.message == "--instruction is not supported with an ElevenLabs model"


def test_no_option_passes():
    assert check_elevenlabs_options(None) is None


class Stdin:
    def __init__(self):
        self.probed = 0

    def isatty(self):
        self.probed += 1
        return True


def call(tmp_path, **overrides):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"scenes": [{"ordinal": 1, "title": "t", "body": "hello"}]}))
    calls = []
    err = io.StringIO()
    stdin = Stdin()
    args = dict(
        plan_path=plan,
        stdin=stdin,
        process_env={"ELEVENLABS_API_KEY": "k"},
        dotenv_path=tmp_path / "missing.env",
        out_dir=tmp_path / "out",
        voice="v",
        model="eleven_flash_v2_5",
        instruction=None,
        provider_factory=lambda env, model: calls.append(1),
        stderr=err,
    )
    args.update(overrides)
    code = run_synth(**args)
    assert calls == [] and not (tmp_path / "out").exists() and stdin.probed == 0
    return code, err.getvalue()


def test_elevenlabs_unencodable_voice(tmp_path):
    code, err = call(tmp_path, voice="a\udcffb")
    assert code == 1
    assert err == "scenevoice synth: FAIL voice cannot be encoded as UTF-8\n"


@pytest.mark.parametrize("voice", ["nope"])
def test_check_voice_none_accepts_any_nonblank_encodable(voice):
    assert check_voice(voice, None) is None


def test_p0_check_custom_voice_syntax_resolves_via_provider_spec_and_supports_overrides():
    # P0: check_custom_voice_syntax with omitted supports_cloning queries ProviderSpec.cloning_support_for,
    # falls back to False on unknown models, and honors explicit True/False/None overrides.
    # Curated cloning-only OpenRouter model:
    assert check_custom_voice_syntax("fish-audio/s3-pro", "custom:alice") is None
    assert check_custom_voice_syntax("fish-audio/s3-pro", "Leda") is not None
    # Non-cloning Gemini preset:
    assert check_custom_voice_syntax("google/gemini-3.8-flash-tts", "Leda") is None
    assert check_custom_voice_syntax("google/gemini-3.8-flash-tts", "custom:alice") is not None
    # Dual-mode custom OpenRouter author/slug:
    assert check_custom_voice_syntax("openai/tts-1", "custom:alice") is None
    assert check_custom_voice_syntax("openai/tts-1", "alloy") is None
    assert check_custom_voice_syntax("openai/tts-1", "custom:BAD SLUG") is not None
    # Unknown model (provider_for_model returns None) falls back to False:
    assert check_custom_voice_syntax("no-such-model", "alloy") is None
    assert check_custom_voice_syntax("no-such-model", "custom:alice") is not None
    # Explicit overrides take precedence (including explicit None on a cloning-only model):
    assert check_custom_voice_syntax("fish-audio/s3-pro", "Leda", supports_cloning=None) is None
    assert check_custom_voice_syntax("fish-audio/s3-pro", "custom:alice", supports_cloning=None) is None
    assert check_custom_voice_syntax("fish-audio/s3-pro", "custom:alice", supports_cloning=False) is not None
    assert check_custom_voice_syntax("google/gemini-3.8-flash-tts", "custom:alice", supports_cloning=True) is None
