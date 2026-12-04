"""The user's `mlx_audio.tts.generate` command (Qwen): finding it with its model, and one synthesis."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from scenevoice.tools.audio import wav_to_24k_mono_ceiling
from scenevoice.tools.detect import find_command
from scenevoice.tools.hf_cache import find_hf_snapshot
from scenevoice.tools.run import run_tool
from scenevoice.tools.settings import QWEN_MODEL, resolve_setting

QWEN_COMMAND = "mlx_audio.tts.generate"
QWEN_LANGUAGE = "english"
QWEN_TIMEOUT = 300.0


@dataclass(frozen=True)
class Qwen:
    """Absolute command path and resolved model argument (local folder or cached HF repo id)."""

    command: str
    model: str


def _has_config(snapshot: Path) -> bool:
    return (snapshot / "config.json").is_file()


def find_qwen(environ: Mapping[str, str], *, own_bin: Path | None = None) -> Qwen | str:
    """Presence only, runs nothing: the command and model folder or cached HF repo id, or what is missing."""
    command = find_command(QWEN_COMMAND, environ, own_bin=own_bin)
    if command.path is None:
        return str(command.problem)
    setting = resolve_setting(QWEN_MODEL, environ)
    if setting.value is None:
        return setting.problem or (
            f"{QWEN_MODEL} is not set. Run: scenevoice tools set {QWEN_MODEL} PATH"
        )
    if os.path.isabs(setting.value):
        if not Path(setting.value).is_dir():
            return f"the Qwen model folder {setting.value} was not found"
        return Qwen(command.path, setting.value)
    try:
        snapshot = find_hf_snapshot(environ, setting.value, is_valid=_has_config)
    except OSError:
        snapshot = None
    if snapshot is None:
        return f"Qwen model {setting.value} is not cached in the Hugging Face cache"
    return Qwen(command.path, setting.value)


def synthesize_qwen(
    command: str,
    model: str,
    voice: str,
    text: str,
    folder: Path,
    *,
    environ: Mapping[str, str],
    timeout: float = QWEN_TIMEOUT,
) -> bytes | str:
    """Run `mlx_audio.tts.generate` on `text` inside `folder` and return 24 kHz mono 16-bit WAV bytes or the problem."""
    if not text.strip():
        return "Qwen text must not be blank"
    output = folder / "take.wav"
    argv = [
        command,
        "--model",
        model,
        "--voice",
        voice,
        "--lang_code",
        QWEN_LANGUAGE,
        "--output_path",
        str(folder),
        "--file_prefix",
        "take",
        "--join_audio",
    ]
    result = run_tool(argv, environ=environ, cwd=folder, timeout=timeout, stdin=text, output=output)
    if not result.ok:
        return str(result.problem)
    try:
        return wav_to_24k_mono_ceiling(output.read_bytes())
    except ValueError as exc:
        return f"Qwen produced unreadable audio: {exc}"
