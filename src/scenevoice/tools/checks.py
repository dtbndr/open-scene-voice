"""The per-tool check registry behind `scenevoice tools`. A new tool adds one `ToolCheck` to `TOOL_CHECKS`."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from scenevoice.tools.local_http import (
    LOCAL_HTTP_ASR_TOOL,
    LOCAL_HTTP_TOOL,
    find_local_http,
    find_local_http_asr,
    normalize_local_http_url,
    probe_local_http,
)
from scenevoice.tools.local_starter import (
    LOCAL_STARTER_TOOL,
    find_local_starter,
    probe_local_starter,
)
from scenevoice.tools.settings import (
    LOCAL_HTTP_ASR_URL,
    LOCAL_HTTP_URL,
    resolve_setting,
)


@dataclass(frozen=True)
class ToolStatus:
    available: bool
    path: str | None = None
    message: str | None = None  # why it is not available
    speakers: tuple[str, ...] | None = None
    models: tuple[dict[str, object], ...] | None = None
    espeak_ready: bool | None = None
    asr_ready: bool | None = None
    custom_model: dict[str, object] | None = None
    custom_error: str | None = None


@dataclass(frozen=True)
class ToolCheck:
    """`presence` is cheap and runs nothing; `check` also probes and smokes. Both take the process
    environment, from which PATH and `resolve_setting` read."""

    name: str
    presence: Callable[[Mapping[str, str]], ToolStatus]
    check: Callable[[Mapping[str, str]], ToolStatus]


def _local_http_presence(environ: Mapping[str, str]) -> ToolStatus:
    found = find_local_http(environ)
    if not isinstance(found, str):
        return ToolStatus(True, found.base_url, None)
    url_setting = resolve_setting(LOCAL_HTTP_URL, environ)
    valid_url = normalize_local_http_url(url_setting.value) if url_setting.value is not None else None
    return ToolStatus(False, valid_url, found)


def _local_http_check(environ: Mapping[str, str]) -> ToolStatus:
    """Probe the local HTTP server (`GET /v1/models`, fallback `GET /health` on 404/405). Never synthesizes."""
    found = find_local_http(environ)
    if isinstance(found, str):
        return _local_http_presence(environ)
    problem = probe_local_http(found.base_url)
    if problem is not None:
        return ToolStatus(False, found.base_url, problem)
    return ToolStatus(True, found.base_url, None)


def _local_http_asr_presence(environ: Mapping[str, str]) -> ToolStatus:
    found = find_local_http_asr(environ)
    if not isinstance(found, str):
        return ToolStatus(True, found.base_url, None)
    asr_url = resolve_setting(LOCAL_HTTP_ASR_URL, environ)
    if asr_url.problem is not None:
        return ToolStatus(False, None, found)
    raw_url = asr_url.value if asr_url.value is not None else resolve_setting(LOCAL_HTTP_URL, environ).value
    valid_url = normalize_local_http_url(raw_url) if raw_url is not None else None
    return ToolStatus(False, valid_url, found)


def _local_http_asr_check(environ: Mapping[str, str]) -> ToolStatus:
    """Probe the local HTTP ASR server (`GET /v1/models`, fallback `GET /health` on 404/405). Never transcribes."""
    found = find_local_http_asr(environ)
    if isinstance(found, str):
        return _local_http_asr_presence(environ)
    problem = probe_local_http(found.base_url)
    if problem is not None:
        return ToolStatus(False, found.base_url, problem)
    return ToolStatus(True, found.base_url, None)


def _local_starter_presence(environ: Mapping[str, str]) -> ToolStatus:
    """Cheap PATH presence check only; runs nothing."""
    found = find_local_starter(environ)
    return ToolStatus(found.path is not None, found.path, found.problem)


def _local_starter_check(environ: Mapping[str, str]) -> ToolStatus:
    """Offline status probe for `scenevoice-local` with structured starter metadata."""
    probe = probe_local_starter(environ)
    return ToolStatus(
        available=probe.available,
        path=probe.binary_path,
        message=probe.message,
        models=tuple(m.to_wire_dict() for m in probe.models),
        espeak_ready=probe.espeak_ready,
        asr_ready=probe.asr_ready,
        custom_model=probe.custom_model.to_wire_dict() if probe.custom_model is not None else None,
        custom_error=probe.custom_error,
    )


TOOL_CHECKS: tuple[ToolCheck, ...] = (
    ToolCheck(LOCAL_STARTER_TOOL, _local_starter_presence, _local_starter_check),
    ToolCheck(LOCAL_HTTP_TOOL, _local_http_presence, _local_http_check),
    ToolCheck(LOCAL_HTTP_ASR_TOOL, _local_http_asr_presence, _local_http_asr_check),
)
