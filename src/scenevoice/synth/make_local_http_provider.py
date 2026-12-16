"""Local HTTP TTS provider factory: loopback-only OpenAI-compatible HTTP server, no key."""

from collections.abc import Mapping
from pathlib import Path

from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.synth.resolved_custom_voice import ResolvedCustomVoice
from scenevoice.tools.local_http import (
    LocalHttpError,
    clone_local_http,
    find_local_http,
    synthesize_local_http,
)


def make_local_http_provider(
    env: Mapping[str, str],
    model: str,
    *,
    directory: str | Path | None = None,
    custom_voice: ResolvedCustomVoice | None = None,
) -> Provider:
    found = find_local_http(env)
    if isinstance(found, str):
        raise ProviderError(found, kind="invalid_input")

    use_temp_path = False

    def _latch_temp_path() -> None:
        nonlocal use_temp_path
        use_temp_path = True

    def provider(request: ProviderRequest) -> ProviderAudio:
        if not request.body.strip():
            raise ProviderError("Local HTTP text must not be blank", kind="invalid_input")
        if custom_voice is not None:
            result = clone_local_http(
                found.base_url,
                found.model,
                request.body,
                custom_voice.wav_bytes,
                ref_text=custom_voice.transcript,
                instruction=request.instruction,
                prefer_temp_path=use_temp_path,
                on_temp_path_fallback=_latch_temp_path,
            )
        else:
            result = synthesize_local_http(
                found.base_url,
                found.model,
                request.voice,
                request.body,
                instruction=request.instruction,
            )
        if isinstance(result, LocalHttpError):
            message = result.message
            if not found.model_explicit and result.status is not None and 400 <= result.status <= 599:
                message += " (set SCENEVOICE_LOCAL_HTTP_MODEL if your server requires a specific model name)"
            raise ProviderError(message, status=result.status, kind=result.kind)
        return ProviderAudio("audio/wav", result)

    return provider
