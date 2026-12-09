"""Provider registry: one spec per provider (Vertex, ElevenLabs, Piper, HF TTS, Local HTTP)."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from scenevoice.synth.check_body_bytes import check_body_bytes
from scenevoice.synth.check_body_chars import check_body_chars
from scenevoice.synth.env_names import ELEVENLABS_ENV_NAMES, ENV_NAMES
from scenevoice.synth.hf_tts_ready import hf_tts_not_ready
from scenevoice.synth.local_http_ready import local_http_not_ready
from scenevoice.synth.make_elevenlabs_provider import make_elevenlabs_provider
from scenevoice.synth.make_hf_tts_provider import make_hf_tts_provider
from scenevoice.synth.make_local_http_provider import make_local_http_provider
from scenevoice.synth.make_piper_provider import make_piper_provider
from scenevoice.synth.make_vertex_provider import make_vertex_provider
from scenevoice.synth.piper_ready import piper_not_ready
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.provider import ProviderFactory
from scenevoice.synth.voices import VOICES
from scenevoice.tools.piper import list_piper_voices
from scenevoice.validation import Violation

# A body check already bound to its model.
BodyCheck = Callable[[Sequence[PlanScene]], Violation | None]


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    models: tuple[str, ...]
    voices: tuple[str, ...] | None
    env_names: tuple[str, ...]
    secret_env_name: str  # empty: the provider has no secret to redact
    check_body_limit: Callable[[Sequence[PlanScene], str], Violation | None]  # (scenes, model)
    factory: ProviderFactory
    display_name: str = ""
    accepts_language: bool = True
    accepts_instruction: bool = True
    local_alignment: bool = False
    # Text of the voice-name error when `voices` is a closed list.
    voice_error: str = ""
    # Provider label in "--language is not supported with <label>" texts.
    unsupported_label: str = ""
    # Appended to the CLI's "--language is not supported" error, when the provider has a better answer.
    language_hint: str = ""
    # A local provider's readiness for one model: the plain sentence naming what is missing, or None. Run before any write.
    check_ready: Callable[[Mapping[str, str], str], str | None] | None = None  # (environ, model)
    # Optional dynamic voice listing from environ (for providers whose voices come from user folders/caches).
    list_voices: Callable[[Mapping[str, str]], tuple[str, ...]] | None = None

    def voices_for(self, environ: Mapping[str, str]) -> tuple[str, ...] | None:
        """Listed voices for `environ`, or `None` when the provider takes a pasted voice ID."""
        if self.list_voices is not None:
            return self.list_voices(environ)
        return self.voices

    def voice_error_for(self, voices: tuple[str, ...] | None) -> str:
        """Refusal text when a voice is not in `voices`."""
        if self.list_voices is not None:
            if not voices:
                return self.voice_error
            return f"voice must be one of: {', '.join(voices)}"
        return self.voice_error


VERTEX = ProviderSpec(
    id="vertex",
    models=("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"),
    display_name="Vertex",
    voices=VOICES,
    voice_error="voice must be one of the 30 prebuilt Gemini voices (see docs/cli.md)",
    env_names=ENV_NAMES,
    secret_env_name="VERTEX_AUTHORIZATION_KEY",
    check_body_limit=check_body_bytes,
    factory=make_vertex_provider,
)

ELEVENLABS = ProviderSpec(
    id="elevenlabs",
    models=("eleven_flash_v2_5", "eleven_v4"),
    display_name="ElevenLabs",
    voices=None,
    env_names=ELEVENLABS_ENV_NAMES,
    secret_env_name="ELEVENLABS_API_KEY",
    check_body_limit=check_body_chars,
    factory=make_elevenlabs_provider,
    accepts_language=False,
    accepts_instruction=False,
    unsupported_label="an ElevenLabs model",
)

PIPER = ProviderSpec(
    id="piper",
    models=("piper",),
    display_name="Piper",
    voices=(),
    voice_error="no English Piper voices in the voices folder",
    env_names=(),
    secret_env_name="",
    check_body_limit=check_body_chars,
    factory=make_piper_provider,
    accepts_language=False,
    accepts_instruction=False,
    local_alignment=True,
    unsupported_label="a Piper model",
    language_hint="the accent comes from the voice: en_US- voices are US, en_GB- voices are UK",
    check_ready=piper_not_ready,
    list_voices=list_piper_voices,
)

HF_TTS = ProviderSpec(
    id="hf_tts",
    models=("hf-tts",),
    display_name="Hugging Face TTS",
    voices=None,
    env_names=(),
    secret_env_name="",
    check_body_limit=check_body_chars,
    factory=make_hf_tts_provider,
    accepts_language=False,
    accepts_instruction=True,
    local_alignment=True,
    unsupported_label="a Hugging Face TTS model",
    language_hint="Hugging Face TTS voices use the configured model's language in this release",
    check_ready=hf_tts_not_ready,
)

LOCAL_HTTP = ProviderSpec(
    id="local_http",
    models=("local-http",),
    display_name="Local HTTP",
    voices=None,
    env_names=(),
    secret_env_name="",
    check_body_limit=check_body_chars,
    factory=make_local_http_provider,
    accepts_language=False,
    accepts_instruction=True,
    local_alignment=True,
    unsupported_label="a Local HTTP model",
    language_hint="Local HTTP voices use the server's configured model language in this release",
    check_ready=local_http_not_ready,
)

PROVIDERS = (VERTEX, ELEVENLABS, PIPER, HF_TTS, LOCAL_HTTP)


def provider_for_model(model: str) -> ProviderSpec | None:
    """The spec that owns `model` (exact match), or None."""
    for spec in PROVIDERS:
        if model in spec.models:
            return spec
    return None
