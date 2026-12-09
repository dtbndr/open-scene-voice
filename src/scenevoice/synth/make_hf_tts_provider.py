"""Hugging Face TTS provider factory: on-demand loopback `scenevoice-hf-tts` wrapper, no key."""

from collections.abc import Mapping
from pathlib import Path

from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
)
from scenevoice.tools.hf_tts import HfTtsProcess, find_hf_tts
from scenevoice.tools.local_http import LocalHttpError


class _HfTtsProvider:
    """Callable closeable provider backed by one warm `HfTtsProcess`."""

    def __init__(self, proc: HfTtsProcess) -> None:
        self._proc = proc

    def __call__(self, request: ProviderRequest) -> ProviderAudio:
        if not request.body.strip():
            raise ProviderError("Hugging Face TTS text must not be blank", kind="invalid_input")
        result = self._proc.synthesize(
            request.voice,
            request.body,
            instruction=request.instruction,
        )
        if isinstance(result, LocalHttpError):
            raise ProviderError(result.message, status=result.status, kind=result.kind)
        return ProviderAudio("audio/wav", result)

    def close(self) -> None:
        self._proc.close()


def make_hf_tts_provider(
    env: Mapping[str, str],
    model: str,
    *,
    directory: str | Path | None = None,
) -> Provider:
    found = find_hf_tts(env, allow_tools_file=False)
    if isinstance(found, str):
        raise ProviderError(found, kind="invalid_input")
    try:
        proc = HfTtsProcess(found.command, found.model, environ=env)
    except (RuntimeError, OSError, ValueError) as exc:
        raise ProviderError(str(exc), kind="provider_down") from exc
    return _HfTtsProvider(proc)
