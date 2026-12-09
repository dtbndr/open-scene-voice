"""Local HTTP TTS provider factory: loopback-only OpenAI-compatible HTTP server, no key."""

from collections.abc import Mapping
from pathlib import Path

from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.tools.local_http import (
    LocalHttpError,
    find_local_http,
    synthesize_local_http,
)


def make_local_http_provider(
    env: Mapping[str, str],
    model: str,
    *,
    directory: str | Path | None = None,
) -> Provider:
    found = find_local_http(env)
    if isinstance(found, str):
        raise ProviderError(found, kind="invalid_input")

    def provider(request: ProviderRequest) -> ProviderAudio:
        if not request.body.strip():
            raise ProviderError("Local HTTP text must not be blank", kind="invalid_input")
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
