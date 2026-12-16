from pathlib import Path
from typing import Any

from scenevoice.synth.provider import Provider, ProviderError
from scenevoice.synth.provider_registry import provider_for_model
from scenevoice.synth.resolved_custom_voice import ResolvedCustomVoice


def make_provider(
    env: dict[str, str],
    model: str,
    *,
    directory: str | Path | None = None,
    custom_voice: ResolvedCustomVoice | None = None,
) -> Provider:
    """Dispatch to the factory of the provider that owns `model`; `directory` is for keyless providers only."""
    spec = provider_for_model(model)
    if spec is None:
        raise ProviderError(f"no provider for model {model}")
    kwargs: dict[str, Any] = {}
    if directory is not None:
        kwargs["directory"] = directory
    if custom_voice is not None:
        kwargs["custom_voice"] = custom_voice
    return spec.factory(env, model, **kwargs)
