"""The user's `piper` command: finding it with its voices directory, and one synthesis."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from scenevoice.tools.audio import wav_to_24k_mono_ceiling
from scenevoice.tools.detect import find_command
from scenevoice.tools.run import run_tool
from scenevoice.tools.settings import resolve_setting

VOICES_DIR_SETTING = "SCENEVOICE_PIPER_VOICES_DIR"
PIPER_TIMEOUT = 120.0


@dataclass(frozen=True)
class Piper:
    """Absolute paths: the command, its voices directory, and allowed voice .onnx files."""

    command: str
    voices_dir: Path
    voices: dict[str, Path]


def _scan_piper_voices(voices_dir: Path) -> dict[str, Path]:
    """Sorted `{name: onnx_path}` for every English (`en_`) `NAME.onnx` with `NAME.onnx.json` in `voices_dir`."""
    found: list[tuple[str, Path]] = []
    for entry in voices_dir.iterdir():
        if not entry.name.endswith(".onnx") or not entry.is_file():
            continue
        name = entry.name[:-5]
        if name.startswith("en_") and (voices_dir / f"{name}.onnx.json").is_file():
            found.append((name, entry))
    found.sort(key=lambda item: item[0])
    return dict(found)


def list_piper_voices(environ: Mapping[str, str]) -> tuple[str, ...]:
    """English Piper voices in `SCENEVOICE_PIPER_VOICES_DIR`, or `()` when unset/missing/unreadable."""
    setting = resolve_setting(VOICES_DIR_SETTING, environ)
    if setting.value is None:
        return ()
    voices_dir = Path(setting.value)
    if not voices_dir.is_dir():
        return ()
    try:
        return tuple(_scan_piper_voices(voices_dir))
    except OSError:
        return ()


def find_piper(environ: Mapping[str, str], *, own_bin: Path | None = None) -> Piper | str:
    """Presence only, runs nothing: the command and voices, or what is missing."""
    command = find_command("piper", environ, own_bin=own_bin)
    if command.path is None:
        return str(command.problem)
    setting = resolve_setting(VOICES_DIR_SETTING, environ)
    if setting.value is None:
        return setting.problem or (
            f"{VOICES_DIR_SETTING} is not set. Run: scenevoice tools set {VOICES_DIR_SETTING} PATH"
        )
    voices_dir = Path(setting.value)
    if not voices_dir.is_dir():
        return f"the Piper voices folder {voices_dir} was not found"
    try:
        voices = _scan_piper_voices(voices_dir)
    except OSError:
        return f"could not read the Piper voices folder {voices_dir}"
    if not voices:
        return f"no English Piper voice (.onnx and .onnx.json) was found in {voices_dir}"
    return Piper(command.path, voices_dir, voices)


def synthesize_piper(
    command: str,
    model: Path,
    text: str,
    folder: Path,
    *,
    environ: Mapping[str, str],
    timeout: float = PIPER_TIMEOUT,
) -> bytes | str:
    """Run `piper` on `text` inside `folder` and return 24 kHz mono 16-bit WAV bytes or the problem."""
    if not text.strip():
        return "Piper text must not be blank"
    output = folder / "out.wav"
    argv = [command, "-m", str(model), "-f", str(output)]
    result = run_tool(argv, environ=environ, cwd=folder, timeout=timeout, stdin=text, output=output)
    if not result.ok:
        return str(result.problem)
    try:
        return wav_to_24k_mono_ceiling(output.read_bytes())
    except ValueError as exc:
        return f"Piper produced unreadable audio: {exc}"
