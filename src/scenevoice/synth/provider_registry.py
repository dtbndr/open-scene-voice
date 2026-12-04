"""Provider registry: one spec per provider (Vertex, ElevenLabs, Kokoro, Piper, Qwen)."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from scenevoice.synth.check_body_bytes import check_body_bytes
from scenevoice.synth.check_body_chars import check_body_chars
from scenevoice.synth.env_names import ELEVENLABS_ENV_NAMES, ENV_NAMES
from scenevoice.synth.kokoro_ready import kokoro_not_ready
from scenevoice.synth.make_elevenlabs_provider import make_elevenlabs_provider
from scenevoice.synth.make_kokoro_provider import make_kokoro_provider
from scenevoice.synth.make_piper_provider import make_piper_provider
from scenevoice.synth.make_qwen_provider import make_qwen_provider
from scenevoice.synth.make_vertex_provider import make_vertex_provider
from scenevoice.synth.piper_ready import piper_not_ready
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.provider import ProviderFactory
from scenevoice.synth.qwen_ready import qwen_not_ready
from scenevoice.synth.qwen_voices import QWEN_VOICES
from scenevoice.synth.voices import VOICES
from scenevoice.tools.kokoro import list_kokoro_voices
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
    voices=None,
    env_names=ELEVENLABS_ENV_NAMES,
    secret_env_name="ELEVENLABS_API_KEY",
    check_body_limit=check_body_chars,
    factory=make_elevenlabs_provider,
    accepts_language=False,
    accepts_instruction=False,
    unsupported_label="an ElevenLabs model",
)

KOKORO = ProviderSpec(
    id="kokoro",
    models=("kokoro",),
    voices=(),
    voice_error="no cached English Kokoro voices in the Hugging Face cache",
    env_names=(),
    secret_env_name="",
    check_body_limit=check_body_chars,
    factory=make_kokoro_provider,
    accepts_language=False,
    accepts_instruction=False,
    local_alignment=True,
    unsupported_label="a Kokoro model",
    language_hint="the accent comes from the voice: af_ and am_ are US, bf_ and bm_ are UK",
    check_ready=kokoro_not_ready,
    list_voices=list_kokoro_voices,
)

PIPER = ProviderSpec(
    id="piper",
    models=("piper",),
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

QWEN = ProviderSpec(
    id="qwen",
    models=("qwen3-tts-customvoice",),
    voices=QWEN_VOICES,
    voice_error="voice must be one of the 9 Qwen voices (see docs/cli.md)",
    env_names=(),
    secret_env_name="",
    check_body_limit=check_body_chars,
    factory=make_qwen_provider,
    accepts_language=False,
    accepts_instruction=False,
    local_alignment=True,
    unsupported_label="a Qwen model",
    language_hint="Qwen voices speak English in this release, because line markers use an English-only aligner",
    check_ready=qwen_not_ready,
)

PROVIDERS = (VERTEX, ELEVENLABS, KOKORO, PIPER, QWEN)


def provider_for_model(model: str) -> ProviderSpec | None:
    """The spec that owns `model` (exact match), or None."""
    for spec in PROVIDERS:
        if model in spec.models:
            return spec
    return None
