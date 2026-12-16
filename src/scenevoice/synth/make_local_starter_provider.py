"""Local starter TTS provider factory: on-demand `scenevoice-local serve --mode tts` over loopback HTTP."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from pathlib import Path

from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.synth.resolved_custom_voice import ResolvedCustomVoice
from scenevoice.tools.local_http import LocalHttpError, synthesize_local_http
from scenevoice.tools.local_starter import (
    LOCAL_STARTER_TOOL,
    LocalStarterError,
    LocalStarterModel,
    LocalStarterServer,
    probe_local_starter,
)
from scenevoice.tools.settings import LOCAL_TTS_MODEL, resolve_setting

LOCAL_STARTER_MODELS = ("local-kokoro", "local-kitten", "local-piper", "local-pocket", "local-custom")
_PACK_BY_MODEL: dict[str, str] = {
    "local-kokoro": "kokoro",
    "local-kitten": "kitten",
    "local-piper": "piper",
    "local-pocket": "pocket",
}


def local_starter_not_ready(environ: Mapping[str, str], model: str) -> str | None:
    """Plain sentence naming what is missing for `model`, or None when ready (strictly offline)."""
    probe = probe_local_starter(environ)
    if not probe.installed:
        return probe.message or f"`{LOCAL_STARTER_TOOL}` was not found on PATH"
    target: LocalStarterModel | None
    if model == "local-custom":
        if probe.custom_model is None:
            if probe.custom_error:
                return probe.custom_error
            return f"{LOCAL_TTS_MODEL} is not set; set it with `scenevoice tools set {LOCAL_TTS_MODEL} <path>`."
        target = probe.custom_model
    else:
        pack = _PACK_BY_MODEL.get(model)
        if pack is None:
            return f"Unsupported Local starter model: {model}"
        target = next((m for m in probe.models if m.pack == pack), None)
        if target is None:
            return f"Local starter voice pack `{pack}` is not installed; run `scenevoice-local setup --voice-pack {pack}`."
    if target.requires_espeak and not probe.espeak_ready:
        return probe.message or "espeak-ng-data is not ready; run `scenevoice-local setup`."
    return None


def list_local_starter_voices(environ: Mapping[str, str], model: str | None = None) -> tuple[str, ...]:
    """Discovered speakers for `model`, or `()` with zero subprocess calls when `model is None`."""
    if model is None:
        return ()
    probe = probe_local_starter(environ)
    if not probe.installed:
        return ()
    if model == "local-custom":
        return probe.custom_model.speakers if probe.custom_model is not None else ()
    pack = _PACK_BY_MODEL.get(model)
    if pack is None:
        return ()
    for item in probe.models:
        if item.pack == pack:
            return item.speakers
    return ()


class _LocalStarterProvider:
    def __init__(
        self,
        server: LocalStarterServer,
        *,
        reference_audio_b64: str | None = None,
        reference_text: str | None = None,
    ) -> None:
        self._server = server
        self._reference_audio_b64 = reference_audio_b64
        self._reference_text = reference_text

    def __call__(self, request: ProviderRequest) -> ProviderAudio:
        if not request.body.strip():
            raise ProviderError("Local starter text must not be blank", kind="invalid_input")
        if self._reference_audio_b64 is not None:
            result = synthesize_local_http(
                self._server.base_url,
                "tts-1",
                None,
                request.body,
                instruction=None,
                reference_audio=self._reference_audio_b64,
                reference_text=self._reference_text,
            )
        else:
            result = synthesize_local_http(
                self._server.base_url,
                "tts-1",
                request.voice,
                request.body,
                instruction=None,
            )
        if isinstance(result, LocalHttpError):
            raise ProviderError(result.message, status=result.status, kind=result.kind)
        return ProviderAudio("audio/wav", result)

    def close(self) -> None:
        self._server.close()


def make_local_starter_provider(
    env: Mapping[str, str],
    model: str,
    *,
    directory: str | Path | None = None,
    custom_voice: ResolvedCustomVoice | None = None,
) -> Provider:
    """Launch one on-demand `scenevoice-local serve --mode tts` server and return a closeable provider."""
    if model == "local-custom":
        setting = resolve_setting(LOCAL_TTS_MODEL, env)
        if setting.value is None:
            raise ProviderError(
                setting.problem or f"{LOCAL_TTS_MODEL} is not set",
                kind="invalid_input",
            )
        tts_model = setting.value.strip()
    elif model in _PACK_BY_MODEL:
        tts_model = _PACK_BY_MODEL[model]
    else:
        raise ProviderError(f"Unsupported Local starter model: {model}", kind="invalid_input")

    reference_audio_b64: str | None = None
    if custom_voice is not None:
        reference_audio_b64 = base64.b64encode(custom_voice.wav_bytes).decode("ascii")

    server = LocalStarterServer(mode="tts", environ=env, tts_model=tts_model)
    try:
        server.start()
    except LocalStarterError as exc:
        raise ProviderError(str(exc), kind="provider_down") from exc
    return _LocalStarterProvider(server, reference_audio_b64=reference_audio_b64, reference_text=None)
