"""The user's `kokoro` command: spaCy check, HF cache voice listing, and one synthesis."""

import os
import shlex
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from scenevoice.tools.audio import wav_to_24k_mono_ceiling
from scenevoice.tools.detect import find_command
from scenevoice.tools.hf_cache import find_hf_snapshot
from scenevoice.tools.run import run_tool, smoke_folder

KOKORO_TIMEOUT = 120.0
SPACY_TIMEOUT = 30.0
_REPO_ID = "hexgrad/Kokoro-82M"
_ENGLISH_PREFIXES = ("af_", "am_", "bf_", "bm_")
_SHELLS = frozenset({"sh", "bash", "dash", "zsh"})


@dataclass(frozen=True)
class Kokoro:
    """Absolute command path, its shebang Python interpreter, and cached English voice names."""

    command: str
    interpreter: str
    voices: tuple[str, ...]


def _has_weights_and_config(snapshot: Path) -> bool:
    if not (snapshot / "config.json").is_file():
        return False
    if (snapshot / "kokoro-v1_0.pth").is_file():
        return True
    return any(p.is_file() for p in snapshot.glob("*.pth"))


def _find_kokoro_snapshot(environ: Mapping[str, str]) -> Path | None:
    return find_hf_snapshot(environ, _REPO_ID, is_valid=_has_weights_and_config)


def _scan_kokoro_voices(snapshot: Path) -> tuple[str, ...]:
    voices_dir = snapshot / "voices"
    if not voices_dir.is_dir():
        return ()
    found = [
        entry.stem
        for entry in voices_dir.iterdir()
        if entry.name.endswith(".pt") and entry.is_file() and entry.stem.startswith(_ENGLISH_PREFIXES)
    ]
    found.sort()
    return tuple(found)


def list_kokoro_voices(environ: Mapping[str, str]) -> tuple[str, ...]:
    """English Kokoro voices cached for `hexgrad/Kokoro-82M`, or `()` when missing/unreadable."""
    try:
        snapshot = _find_kokoro_snapshot(environ)
        if snapshot is None:
            return ()
        return _scan_kokoro_voices(snapshot)
    except OSError:
        return ()


def _split_tokens(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _sh_exec_interpreter(lines: list[str]) -> str | None:
    for line in lines[1:10]:
        stripped = line.strip()
        if "'''exec'" in stripped:
            rest = stripped.split("'''exec'", 1)[1]
        elif stripped.startswith("exec "):
            rest = stripped[5:]
        else:
            continue
        tokens = _split_tokens(rest)
        if tokens and os.path.isabs(tokens[0]):
            return tokens[0]
    return None


def shebang_interpreter(command: str, environ: Mapping[str, str]) -> str | None:
    """Return the absolute Python interpreter path from `command`'s shebang, or None if indeterminable."""
    try:
        with open(command, "rb") as reader:
            head = reader.read(4096)
    except OSError:
        return None
    if not head.startswith(b"#!"):
        return None
    lines = head.decode("utf-8", errors="replace").splitlines()
    if not lines:
        return None
    parts = _split_tokens(lines[0][2:].strip())
    if not parts:
        return None
    prog = parts[0]
    if os.path.basename(prog) == "env":
        rest = [tok for tok in parts[1:] if not tok.startswith("-")]
        if not rest:
            return None
        target = rest[0]
        if os.path.basename(target) in _SHELLS:
            return _sh_exec_interpreter(lines)
        if os.path.isabs(target):
            return target
        return shutil.which(target, path=environ.get("PATH", ""))
    if os.path.basename(prog) in _SHELLS:
        return _sh_exec_interpreter(lines)
    return prog if os.path.isabs(prog) else None


def check_kokoro_spacy(command: str, environ: Mapping[str, str], *, timeout: float = SPACY_TIMEOUT) -> str | None:
    """Verify `en_core_web_sm` is importable by `command`'s interpreter from an empty cwd."""
    interpreter = shebang_interpreter(command, environ)
    if interpreter is None:
        return "could not determine Python interpreter for `kokoro` (needed to check `en_core_web_sm`)"
    with smoke_folder() as folder:
        result = run_tool([interpreter, "-c", "import en_core_web_sm"], environ=environ, cwd=folder, timeout=timeout)
    if not result.ok:
        return "`kokoro` needs the spaCy model `en_core_web_sm` in its Python environment"
    return None


def find_kokoro(environ: Mapping[str, str], *, own_bin: Path | None = None) -> Kokoro | str:
    """Presence + spaCy check: never runs `kokoro`, returns `Kokoro` or what is missing."""
    command = find_command("kokoro", environ, own_bin=own_bin)
    if command.path is None:
        return str(command.problem)
    spacy_problem = check_kokoro_spacy(command.path, environ)
    if spacy_problem is not None:
        return spacy_problem
    interpreter = shebang_interpreter(command.path, environ)
    if interpreter is None:
        return "could not determine Python interpreter for `kokoro` (needed to check `en_core_web_sm`)"
    try:
        snapshot = _find_kokoro_snapshot(environ)
    except OSError:
        snapshot = None
    if snapshot is None:
        return (
            "Kokoro model weights and config for `hexgrad/Kokoro-82M` were not found in the Hugging Face cache. "
            "Run `kokoro` once online with an English voice, then come back here."
        )
    try:
        voices = _scan_kokoro_voices(snapshot)
    except OSError:
        return "could not read Kokoro voices in the Hugging Face cache"
    if not voices:
        return "no cached English Kokoro voice (`af_*`, `am_*`, `bf_*`, `bm_*`) was found in the Hugging Face cache"
    return Kokoro(command.path, interpreter, voices)


def synthesize_kokoro(
    command: str,
    voice: str,
    text: str,
    folder: Path,
    *,
    environ: Mapping[str, str],
    timeout: float = KOKORO_TIMEOUT,
) -> bytes | str:
    """Run `kokoro` on `text` inside `folder` and return 24 kHz mono 16-bit WAV bytes or the problem."""
    if not text.strip():
        return "Kokoro text must not be blank"
    spacy_problem = check_kokoro_spacy(command, environ)
    if spacy_problem is not None:
        return spacy_problem
    output = folder / "out.wav"
    argv = [command, "-o", str(output), "--voice", voice]
    result = run_tool(argv, environ=environ, cwd=folder, timeout=timeout, stdin=text, output=output)
    if not result.ok:
        return str(result.problem)
    try:
        return wav_to_24k_mono_ceiling(output.read_bytes())
    except ValueError as exc:
        return f"Kokoro produced unreadable audio: {exc}"
