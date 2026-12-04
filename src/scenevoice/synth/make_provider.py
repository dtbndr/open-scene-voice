from pathlib import Path

from scenevoice.synth.provider import Provider, ProviderError
from scenevoice.synth.provider_registry import provider_for_model


def make_provider(env: dict[str, str], model: str, *, directory: str | Path | None = None) -> Provider:
    """Dispatch to the factory of the provider that owns `model`; `directory` is for keyless providers only."""
    spec = provider_for_model(model)
    if spec is None:
        raise ProviderError(f"no provider for model {model}")
    if directory is None:
        return spec.factory(env, model)
    return spec.factory(env, model, directory=directory)
