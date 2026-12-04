"""Qwen3-TTS CustomVoice provider factory: user-installed `mlx_audio.tts.generate`, no key, no network."""

from collections.abc import Mapping
from pathlib import Path

from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.tools.qwen import find_qwen, synthesize_qwen
from scenevoice.tools.run import run_folder, smoke_folder


def make_qwen_provider(
    env: Mapping[str, str],
    model: str,
    *,
    directory: str | Path | None = None,
) -> Provider:
    found = find_qwen(env)
    if isinstance(found, str):
        raise ProviderError(found)
    project_dir = Path(directory) if directory is not None else None

    def provider(request: ProviderRequest) -> ProviderAudio:
        if not request.body.strip():
            raise ProviderError("Qwen text must not be blank", kind="invalid_input")
        folder_ctx = run_folder(project_dir) if project_dir is not None else smoke_folder()
        with folder_ctx as folder:
            result = synthesize_qwen(found.command, found.model, request.voice, request.body, folder, environ=env)
        if isinstance(result, str):
            kind = "invalid_input" if "could not be started" in result else "other"
            raise ProviderError(result, kind=kind)
        return ProviderAudio("audio/wav", result)

    return provider
