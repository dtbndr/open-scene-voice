from collections.abc import Mapping

from scenevoice.tools.detect import find_command
from scenevoice.tools.local_http import LOCAL_HTTP_ASR_TOOL, find_local_http_asr
from scenevoice.tools.local_starter import LOCAL_STARTER_TOOL

from .tools_cache import ToolsCache


def aligner_ready(environ: Mapping[str, str], tools_cache: ToolsCache | None = None) -> bool:
    """True when `scenevoice-local` ASR is ready in `tools_cache`, or `scenevoice-local` is on PATH when no cache is supplied."""
    if tools_cache is not None:
        return tools_cache.starter_asr_ready()
    return find_command(LOCAL_STARTER_TOOL, environ).path is not None


def aligner_checking(tools_cache: ToolsCache | None) -> bool:
    """True while `tools_cache` is running a background check for `scenevoice-local`."""
    return tools_cache is not None and tools_cache.tool_state(LOCAL_STARTER_TOOL) == "checking"


def local_http_aligner_ready(environ: Mapping[str, str], tools_cache: ToolsCache | None = None) -> bool:
    """True when local-http ASR is ready in `tools_cache`, or configured in `environ` when no cache is supplied."""
    if tools_cache is not None:
        return tools_cache.tool_state(LOCAL_HTTP_ASR_TOOL) == "ready"
    return not isinstance(find_local_http_asr(environ), str)


def local_http_aligner_checking(tools_cache: ToolsCache | None) -> bool:
    """True while `tools_cache` is running a background check for local-http ASR."""
    return tools_cache is not None and tools_cache.tool_state(LOCAL_HTTP_ASR_TOOL) == "checking"
