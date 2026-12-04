"""Piper TTS provider factory: user-installed `piper` command, no key, no network."""

from collections.abc import Mapping
from pathlib import Path

from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.tools.piper import find_piper, synthesize_piper
from scenevoice.tools.run import run_folder, smoke_folder


def make_piper_provider(
    env: Mapping[str, str],
    model: str,
    *,
    directory: str | Path | None = None,
) -> Provider:
    found = find_piper(env)
    if isinstance(found, str):
        raise ProviderError(found)
    project_dir = Path(directory) if directory is not None else None

    def provider(request: ProviderRequest) -> ProviderAudio:
        if not request.body.strip():
            raise ProviderError("Piper text must not be blank", kind="invalid_input")
        model_path = found.voices.get(request.voice)
        if model_path is None:
            raise ProviderError(
                f"Piper voice {request.voice} was not found in {found.voices_dir}", kind="invalid_input"
            )
        folder_ctx = run_folder(project_dir) if project_dir is not None else smoke_folder()
        with folder_ctx as folder:
            result = synthesize_piper(found.command, model_path, request.body, folder, environ=env)
        if isinstance(result, str):
            kind = "invalid_input" if "could not be started" in result else "other"
            raise ProviderError(result, kind=kind)
        return ProviderAudio("audio/wav", result)

    return provider
