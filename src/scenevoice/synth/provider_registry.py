"""Provider registry: one spec per provider (OpenRouter, Deepgram, ElevenLabs, Local starter, Local HTTP)."""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from scenevoice.synth.check_body_bytes import check_body_bytes
from scenevoice.synth.check_body_chars import check_body_chars
from scenevoice.synth.env_names import (
    DEEPGRAM_ENV_NAMES,
    ELEVENLABS_ENV_NAMES,
    OPENROUTER_ENV_NAMES,
)
from scenevoice.synth.limits import OPENROUTER_DEFAULT_CHAR_LIMIT
from scenevoice.synth.local_http_ready import local_http_not_ready
from scenevoice.synth.make_deepgram_provider import (
    DEEPGRAM_MODELS,
    check_deepgram_voice,
    make_deepgram_provider,
)
from scenevoice.synth.make_elevenlabs_provider import (
    make_elevenlabs_provider,
    validate_elevenlabs_custom_voice,
)
from scenevoice.synth.make_local_http_provider import make_local_http_provider
from scenevoice.synth.make_local_starter_provider import (
    LOCAL_STARTER_MODELS,
    list_local_starter_voices,
    local_starter_not_ready,
    make_local_starter_provider,
)
from scenevoice.synth.make_openrouter_provider import (
    make_openrouter_provider,
    validate_openrouter_custom_voice,
)
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.provider import ProviderFactory
from scenevoice.synth.resolved_custom_voice import ResolvedCustomVoice
from scenevoice.synth.voices import VOICES
from scenevoice.validation import Violation

# A body check already bound to its model.
BodyCheck = Callable[[Sequence[PlanScene]], Violation | None]

_OPENROUTER_MODEL_RE = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:-]+")
OPENROUTER_GEMINI_MODELS = (
    "google/gemini-3.8-flash-tts",
    "google/gemini-3.8-flash-lite-tts",
)
OPENROUTER_MODELS = (
    *OPENROUTER_GEMINI_MODELS,
    "fish-audio/s3-pro",
)


def is_openrouter_model_id(model: str) -> bool:
    """Accept single-slash OpenRouter `author/slug` IDs; reject '..' anywhere in either segment."""
    if not isinstance(model, str) or _OPENROUTER_MODEL_RE.fullmatch(model) is None:
        return False
    author, slug = model.split("/", 1)
    return ".." not in author and ".." not in slug


def _check_openrouter_body_limit(
    scenes: Sequence[PlanScene], model: str
) -> Violation | None:
    if model in OPENROUTER_GEMINI_MODELS:
        return check_body_bytes(scenes, model)
    return check_body_chars(scenes, model, default_limit=OPENROUTER_DEFAULT_CHAR_LIMIT)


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
    accepts_instruction: bool = True
    local_alignment: bool = False
    # Text of the voice-name error when `voices` is a closed list.
    voice_error: str = ""
    # Provider label in "--instruction is not supported with <label>" texts.
    unsupported_label: str = ""
    # A local provider's readiness for one model: the plain sentence naming what is missing, or None. Run before any write.
    check_ready: Callable[[Mapping[str, str], str], str | None] | None = None  # (environ, model)
    # Optional dynamic voice listing from environ (for providers whose voices come from user folders/caches).
    list_voices: Callable[[Mapping[str, str], str | None], tuple[str, ...]] | None = None
    # Optional per-model static closed voice lists (takes precedence over `voices` when set).
    voices_by_model: Mapping[str, tuple[str, ...]] | None = None
    # Optional per-model default voice names.
    default_voices_by_model: Mapping[str, str] | None = None
    # Optional pattern matcher for free-form model IDs (checked after exact `models` match).
    matches_model: Callable[[str], bool] | None = None
    # Optional per-model voice validator run after `check_voice` (returns Violation or None).
    validate_voice: Callable[[str, str], Violation | None] | None = None
    # Declarative cloning metadata.
    cloning_by_model: Mapping[str, Literal["only", "both"]] | None = None
    custom_model_cloning: Literal["only", "both"] | None = None
    dynamic_cloning_models: frozenset[str] = frozenset()
    sends_voice_ref_text: bool = False
    validate_custom_voice: Callable[[ResolvedCustomVoice], Violation | None] | None = None

    def cloning_support_for(self, model: str) -> bool | None:
        """True if `model` requires custom:<slug>, None if dual-mode, False if non-cloning."""
        if self.cloning_by_model is not None and model in self.cloning_by_model:
            return True if self.cloning_by_model[model] == "only" else None
        if model in self.dynamic_cloning_models:
            return None
        if model in self.models:
            return False
        if self.matches_model is not None and self.matches_model(model):
            if self.custom_model_cloning == "only":
                return True
            if self.custom_model_cloning == "both":
                return None
            return False
        return False

    def static_voices_for(self, model: str | None) -> tuple[str, ...] | None:
        """Static closed voice list for `model`, or `None` when the model takes a free-form voice."""
        if self.voices_by_model is not None:
            return self.voices_by_model.get(model) if model is not None else None
        return self.voices

    def voices_for(self, environ: Mapping[str, str], model: str | None = None) -> tuple[str, ...] | None:
        """Listed voices for `environ` (optionally scoped to `model`), or `None` when the provider takes a pasted voice ID."""
        if self.list_voices is not None:
            return self.list_voices(environ, model)
        return self.static_voices_for(model)

    def voice_error_for(self, voices: tuple[str, ...] | None) -> str:
        """Refusal text when a voice is not in `voices`."""
        if self.list_voices is not None:
            if not voices:
                return self.voice_error
            return f"voice must be one of: {', '.join(voices)}"
        return self.voice_error


OPENROUTER = ProviderSpec(
    id="openrouter",
    models=OPENROUTER_MODELS,
    display_name="OpenRouter",
    voices=None,
    voices_by_model={m: VOICES for m in OPENROUTER_GEMINI_MODELS},
    default_voices_by_model={m: "Leda" for m in OPENROUTER_GEMINI_MODELS},
    voice_error="voice must be one of the 30 prebuilt Gemini voices (see docs/cli.md)",
    env_names=OPENROUTER_ENV_NAMES,
    secret_env_name="OPENROUTER_API_KEY",
    check_body_limit=_check_openrouter_body_limit,
    factory=make_openrouter_provider,
    accepts_instruction=True,
    unsupported_label="an OpenRouter model",
    matches_model=is_openrouter_model_id,
    cloning_by_model={"fish-audio/s3-pro": "only"},
    custom_model_cloning="both",
    sends_voice_ref_text=True,
    validate_custom_voice=validate_openrouter_custom_voice,
)

DEEPGRAM = ProviderSpec(
    id="deepgram",
    models=DEEPGRAM_MODELS,
    display_name="Deepgram",
    voices=None,
    validate_voice=check_deepgram_voice,
    env_names=DEEPGRAM_ENV_NAMES,
    secret_env_name="DEEPGRAM_API_KEY",
    check_body_limit=check_body_chars,
    factory=make_deepgram_provider,
    accepts_instruction=False,
    local_alignment=False,
    unsupported_label="a Deepgram model",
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
    accepts_instruction=False,
    unsupported_label="an ElevenLabs model",
    cloning_by_model={"eleven_flash_v2_5": "both", "eleven_v4": "both"},
    validate_custom_voice=validate_elevenlabs_custom_voice,
)

LOCAL_STARTER = ProviderSpec(
    id="local",
    models=LOCAL_STARTER_MODELS,
    display_name="Local starter",
    voices=None,
    voice_error="no voices found for the selected Local starter model (run `scenevoice-local setup`)",
    env_names=(),
    secret_env_name="",
    check_body_limit=check_body_chars,
    factory=make_local_starter_provider,
    accepts_instruction=False,
    local_alignment=True,
    unsupported_label="a Local starter model",
    check_ready=local_starter_not_ready,
    list_voices=list_local_starter_voices,
    cloning_by_model={"local-pocket": "only"},
    dynamic_cloning_models=frozenset({"local-custom"}),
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
    accepts_instruction=True,
    local_alignment=True,
    unsupported_label="a Local HTTP model",
    check_ready=local_http_not_ready,
    cloning_by_model={"local-http": "both"},
    sends_voice_ref_text=True,
)

PROVIDERS = (OPENROUTER, DEEPGRAM, ELEVENLABS, LOCAL_STARTER, LOCAL_HTTP)


def provider_for_model(model: str) -> ProviderSpec | None:
    """The spec that owns `model` (exact match first, then pattern match), or None."""
    for spec in PROVIDERS:
        if model in spec.models:
            return spec
    for spec in PROVIDERS:
        if spec.matches_model is not None and spec.matches_model(model):
            return spec
    return None
