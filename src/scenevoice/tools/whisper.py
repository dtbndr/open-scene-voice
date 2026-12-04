"""The user's `whisper-cli` (whisper.cpp): finding it with its model, and one transcription."""

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from scenevoice.tools.audio import wav_to_16k_mono
from scenevoice.tools.detect import find_command
from scenevoice.tools.run import run_tool
from scenevoice.tools.settings import resolve_setting

MODEL_SETTING = "SCENEVOICE_WHISPER_MODEL"


@dataclass(frozen=True)
class Whisper:
    """Absolute paths: the command and its model file."""

    command: str
    model: str


def find_whisper(environ: Mapping[str, str]) -> Whisper | str:
    """Presence only, runs nothing: the command and model paths, or what is missing."""
    command = find_command("whisper-cli", environ)
    if command.path is None:
        return str(command.problem)
    setting = resolve_setting(MODEL_SETTING, environ)
    if setting.value is None:
        return setting.problem or (
            f"{MODEL_SETTING} is not set. Run: scenevoice tools set {MODEL_SETTING} PATH"
        )
    if not os.path.isfile(setting.value):
        return f"the whisper model file {setting.value} was not found"
    return Whisper(command.path, setting.value)


def transcribe(
    whisper: Whisper, wav: bytes, folder: Path, *, environ: Mapping[str, str], timeout: float
) -> bytes | str:
    """Convert `wav` to 16 kHz mono and transcribe it word by word inside `folder` (absolute).

    Returns the bytes of the JSON file whisper-cli wrote, or the problem.
    """
    converted, prefix = folder / "audio16.wav", folder / "words"
    output = folder / "words.json"  # `-of` takes the path without its extension
    try:
        converted.write_bytes(wav_to_16k_mono(wav))
    except ValueError as exc:
        return str(exc)
    argv = [whisper.command, "-m", whisper.model, "-f", str(converted)]
    argv += ["-oj", "-ml", "1", "-sow", "-np", "-of", str(prefix)]
    result = run_tool(argv, environ=environ, cwd=folder, timeout=timeout, output=output)
    if not result.ok:
        return str(result.problem)
    return output.read_bytes()


def read_segments(raw: bytes) -> list[tuple[str, int]] | None:
    """(text, start in milliseconds) per entry of whisper's JSON; None when it is not that shape.

    Splitting by word may cut a multi-byte character in two, so bad UTF-8 is replaced, not refused.
    """
    try:
        entries = json.loads(raw.decode("utf-8", errors="replace"))["transcription"]
        segments = [(entry["text"], entry["offsets"]["from"]) for entry in entries]
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    for text, start in segments:
        if not isinstance(text, str) or type(start) is not int:
            return None
    return segments
