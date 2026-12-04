"""Kokoro TTS provider factory: user-installed `kokoro` command, no key, no network."""

from collections.abc import Mapping
from pathlib import Path

from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.tools.kokoro import find_kokoro, synthesize_kokoro
from scenevoice.tools.run import run_folder, smoke_folder


def make_kokoro_provider(
    env: Mapping[str, str],
    model: str,
    *,
    directory: str | Path | None = None,
) -> Provider:
    found = find_kokoro(env)
    if isinstance(found, str):
        raise ProviderError(found)
    project_dir = Path(directory) if directory is not None else None

    def provider(request: ProviderRequest) -> ProviderAudio:
        if not request.body.strip():
            raise ProviderError("Kokoro text must not be blank", kind="invalid_input")
        if request.voice not in found.voices:
            raise ProviderError(
                f"Kokoro voice {request.voice} was not found in the Hugging Face cache", kind="invalid_input"
            )
        folder_ctx = run_folder(project_dir) if project_dir is not None else smoke_folder()
        with folder_ctx as folder:
            result = synthesize_kokoro(found.command, request.voice, request.body, folder, environ=env)
        if isinstance(result, str):
            kind = "invalid_input" if "could not be started" in result else "other"
            raise ProviderError(result, kind=kind)
        return ProviderAudio("audio/wav", result)

    return provider
