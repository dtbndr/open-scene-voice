import os
from collections.abc import Mapping

from scenevoice.synth import DEFAULT_LANGUAGE, PROVIDERS, ProviderSpec

from .json_response import json_response
from .request import Request
from .response import Response
from .route_table import Handler
from .tools_cache import PROVIDER_TOOLS, ToolsCache


def _installed(spec: ProviderSpec, environ: Mapping[str, str], tools_cache: ToolsCache | None) -> dict[str, bool] | None:
    """None for a hosted provider; for a local one, per model: from cached smoke check when available, else presence."""
    if spec.check_ready is None:
        return None
    if tools_cache is not None and spec.id in PROVIDER_TOOLS:
        ready = tools_cache.tool_state(PROVIDER_TOOLS[spec.id]) == "ready"
        return dict.fromkeys(spec.models, ready)
    return {model: spec.check_ready(environ, model) is None for model in spec.models}


def _checking(spec: ProviderSpec, tools_cache: ToolsCache | None) -> bool:
    if tools_cache is None or spec.id not in PROVIDER_TOOLS:
        return False
    return tools_cache.tool_state(PROVIDER_TOOLS[spec.id]) == "checking"


def _voices(spec: ProviderSpec, environ: Mapping[str, str], tools_cache: ToolsCache | None) -> list[str] | None:
    static = spec.voices_for(environ)
    if static is not None:
        return list(static)
    if tools_cache is not None and spec.id in PROVIDER_TOOLS:
        discovered = tools_cache.tool_speakers(PROVIDER_TOOLS[spec.id])
        if discovered:
            return list(discovered)
    return None


def get_catalog(
    environ: Mapping[str, str] | None = None,
    *,
    tools_cache: ToolsCache | None = None,
) -> dict[str, dict[str, Handler]]:
    """GET /api/catalog: per provider id its models, env names, voices (None when the voice is a pasted ID), capabilities and, for a local provider, whether it is installed/checking."""
    env = os.environ if environ is None else environ

    def handle(request: Request) -> Response:
        providers = {
            spec.id: {
                "id": spec.id,
                "models": list(spec.models),
                "env_names": list(spec.env_names),
                "voices": _voices(spec, env, tools_cache),
                "accepts_language": spec.accepts_language,
                "accepts_instruction": spec.accepts_instruction,
                "installed": _installed(spec, env, tools_cache),
                "checking": _checking(spec, tools_cache),
            }
            for spec in PROVIDERS
        }
        aligner_checking = tools_cache is not None and tools_cache.tool_state("whisper-cli") == "checking"
        return json_response(
            200,
            {"providers": providers, "default_language": DEFAULT_LANGUAGE, "aligner_checking": aligner_checking},
        )

    return {"/api/catalog": {"GET": handle}}
