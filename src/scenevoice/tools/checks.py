"""The per-tool check registry behind `scenevoice tools`. A new tool adds one `ToolCheck` to `TOOL_CHECKS`."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from scenevoice.tools.detect import find_command
from scenevoice.tools.hf_tts import HF_TTS_COMMAND, check_hf_tts, find_hf_tts
from scenevoice.tools.local_http import (
    LOCAL_HTTP_TOOL,
    find_local_http,
    normalize_local_http_url,
    probe_local_http,
)
from scenevoice.tools.piper import find_piper, synthesize_piper
from scenevoice.tools.run import run_tool, smoke_folder
from scenevoice.tools.settings import LOCAL_HTTP_URL, resolve_setting
from scenevoice.tools.whisper import find_whisper, read_segments, transcribe

SMOKE_TIMEOUT = 60.0


@dataclass(frozen=True)
class ToolStatus:
    available: bool
    path: str | None = None
    message: str | None = None  # why it is not available
    speakers: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ToolCheck:
    """`presence` is cheap and runs nothing; `check` also probes and smokes. Both take the process
    environment, from which PATH and `resolve_setting` read."""

    name: str
    presence: Callable[[Mapping[str, str]], ToolStatus]
    check: Callable[[Mapping[str, str]], ToolStatus]


def _whisper_presence(environ: Mapping[str, str]) -> ToolStatus:
    found = find_whisper(environ)
    path = find_command("whisper-cli", environ).path
    if isinstance(found, str):
        return ToolStatus(False, path, found)
    return ToolStatus(True, path, None)


def _whisper_check(environ: Mapping[str, str]) -> ToolStatus:
    """Transcribe a generated silent clip: pass is exit 0 and readable JSON, whatever was heard."""
    from scenevoice.synth.pcm_to_wav import (
        pcm_to_wav,  # imported here: the synth package uses this module
    )

    found = find_whisper(environ)
    if isinstance(found, str):
        return _whisper_presence(environ)
    with smoke_folder() as folder:
        clip = pcm_to_wav(bytes(4 * 48000))  # 4 s of silence
        raw = transcribe(found, clip, folder, environ=environ, timeout=SMOKE_TIMEOUT)
    if isinstance(raw, str):
        return ToolStatus(False, found.command, raw)
    if read_segments(raw) is None:
        return ToolStatus(False, found.command, "`whisper-cli` wrote output SceneVoice cannot read")
    return ToolStatus(True, found.command, None)


def _piper_presence(environ: Mapping[str, str]) -> ToolStatus:
    found = find_piper(environ)
    path = find_command("piper", environ).path
    if isinstance(found, str):
        return ToolStatus(False, path, found)
    return ToolStatus(True, path, None)


def _piper_check(environ: Mapping[str, str]) -> ToolStatus:
    """Run `piper --help` and synthesize one short line when a voice is present."""
    command = find_command("piper", environ)
    if command.path is None:
        return ToolStatus(False, None, str(command.problem))
    with smoke_folder() as folder:
        help_result = run_tool([command.path, "--help"], environ=environ, cwd=folder, timeout=SMOKE_TIMEOUT)
        if not help_result.ok:
            return ToolStatus(False, command.path, str(help_result.problem))
        found = find_piper(environ)
        if isinstance(found, str):
            return ToolStatus(False, command.path, found)
        model_path = next(iter(found.voices.values()))
        wav = synthesize_piper(found.command, model_path, "Hello.", folder, environ=environ, timeout=SMOKE_TIMEOUT)
    if isinstance(wav, str):
        return ToolStatus(False, found.command, wav)
    return ToolStatus(True, found.command, None)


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


def _hf_tts_presence(environ: Mapping[str, str]) -> ToolStatus:
    found = find_hf_tts(environ)
    path = find_command(HF_TTS_COMMAND, environ).path
    if isinstance(found, str):
        return ToolStatus(False, path, found)
    return ToolStatus(True, path, None)


def _hf_tts_check(environ: Mapping[str, str]) -> ToolStatus:
    return check_hf_tts(environ)


TOOL_CHECKS: tuple[ToolCheck, ...] = (
    ToolCheck("whisper-cli", _whisper_presence, _whisper_check),
    ToolCheck("piper", _piper_presence, _piper_check),
    ToolCheck(LOCAL_HTTP_TOOL, _local_http_presence, _local_http_check),
    ToolCheck(HF_TTS_COMMAND, _hf_tts_presence, _hf_tts_check),
)
