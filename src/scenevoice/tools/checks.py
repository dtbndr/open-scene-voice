"""The per-tool check registry behind `scenevoice tools`. A new tool adds one `ToolCheck` to `TOOL_CHECKS`."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from scenevoice.tools.detect import find_command
from scenevoice.tools.kokoro import find_kokoro, synthesize_kokoro
from scenevoice.tools.piper import find_piper, synthesize_piper
from scenevoice.tools.qwen import QWEN_COMMAND, find_qwen
from scenevoice.tools.run import run_tool, smoke_folder
from scenevoice.tools.whisper import find_whisper, read_segments, transcribe

SMOKE_TIMEOUT = 60.0


@dataclass(frozen=True)
class ToolStatus:
    available: bool
    path: str | None = None
    message: str | None = None  # why it is not available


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


def _kokoro_presence(environ: Mapping[str, str]) -> ToolStatus:
    found = find_kokoro(environ)
    path = find_command("kokoro", environ).path
    if isinstance(found, str):
        return ToolStatus(False, path, found)
    return ToolStatus(True, path, None)


def _kokoro_check(environ: Mapping[str, str]) -> ToolStatus:
    """Run `kokoro` on one short line with a cached English voice, only after the spaCy check passes."""
    found = find_kokoro(environ)
    if isinstance(found, str):
        return _kokoro_presence(environ)
    with smoke_folder() as folder:
        wav = synthesize_kokoro(found.command, found.voices[0], "Hello.", folder, environ=environ, timeout=SMOKE_TIMEOUT)
    if isinstance(wav, str):
        return ToolStatus(False, found.command, wav)
    return ToolStatus(True, found.command, None)


def _qwen_presence(environ: Mapping[str, str]) -> ToolStatus:
    found = find_qwen(environ)
    path = find_command(QWEN_COMMAND, environ).path
    if isinstance(found, str):
        return ToolStatus(False, path, found)
    return ToolStatus(True, path, None)


def _qwen_check(environ: Mapping[str, str]) -> ToolStatus:
    """Probe `mlx_audio.tts.generate --help` and model presence only (no multi-GB smoke synthesis)."""
    command = find_command(QWEN_COMMAND, environ)
    if command.path is None:
        return ToolStatus(False, None, str(command.problem))
    with smoke_folder() as folder:
        help_result = run_tool([command.path, "--help"], environ=environ, cwd=folder, timeout=SMOKE_TIMEOUT)
        if not help_result.ok:
            return ToolStatus(False, command.path, str(help_result.problem))
    found = find_qwen(environ)
    if isinstance(found, str):
        return ToolStatus(False, command.path, found)
    return ToolStatus(True, found.command, None)


TOOL_CHECKS: tuple[ToolCheck, ...] = (
    ToolCheck("whisper-cli", _whisper_presence, _whisper_check),
    ToolCheck("piper", _piper_presence, _piper_check),
    ToolCheck("kokoro", _kokoro_presence, _kokoro_check),
    ToolCheck(QWEN_COMMAND, _qwen_presence, _qwen_check),
)
