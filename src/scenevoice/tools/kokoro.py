"""The user's `kokoro` command: spaCy check, HF cache voice listing, and one synthesis."""

import os
import shlex
import shutil
import struct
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


_UV_TRAILERS = (b"UVSC", b"UVPY", b"UVUV")
_PE_RT_RCDATA = 10


def _strip_outer_quotes(token: str) -> str:
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ('"', "'"):
        return token[1:-1]
    return token


def _split_tokens(text: str, *, posix: bool | None = None) -> list[str]:
    use_posix = (os.name != "nt") if posix is None else posix
    try:
        tokens = shlex.split(text, posix=use_posix)
    except ValueError:
        tokens = text.split()
    if not use_posix:
        return [_strip_outer_quotes(tok) for tok in tokens]
    return tokens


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
        if tokens and Path(tokens[0]).is_absolute():
            return tokens[0]
    return None


def _resolve_launcher_target(raw_path: str, command_path: Path) -> str | None:
    cleaned = raw_path.strip("\x00\r\n ")
    if not cleaned:
        return None
    candidate = Path(cleaned)
    if not candidate.is_absolute():
        candidate = Path(os.path.normpath(str(command_path.parent / candidate)))
    try:
        if candidate.is_file():
            return str(candidate)
    except OSError:
        return None
    return None


def _pe_rsrc_uv_python_path(data: bytes) -> str | None:
    """Read PE RT_RCDATA resource 'UV_PYTHON_PATH' without executing the binary."""
    if len(data) < 0x40 or not data.startswith(b"MZ"):
        return None
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if pe_off + 24 > len(data) or data[pe_off : pe_off + 4] != b"PE\x00\x00":
        return None
    num_sections = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    if opt_off + opt_size > len(data) or opt_size < 112:
        return None
    magic = struct.unpack_from("<H", data, opt_off)[0]
    if magic == 0x10B:  # PE32
        dd_off = opt_off + 96
    elif magic == 0x20B:  # PE32+
        dd_off = opt_off + 112
    else:
        return None
    rsrc_dd_off = dd_off + 2 * 8
    if rsrc_dd_off + 8 > opt_off + opt_size:
        return None
    rsrc_rva, rsrc_size = struct.unpack_from("<II", data, rsrc_dd_off)
    if rsrc_rva == 0 or rsrc_size == 0:
        return None

    sections: list[tuple[int, int, int]] = []
    sec_off = opt_off + opt_size
    for i in range(num_sections):
        off = sec_off + i * 40
        if off + 40 > len(data):
            break
        vsize, vaddr, raw_size, raw_ptr = struct.unpack_from("<IIII", data, off + 8)
        sections.append((vaddr, max(vsize, raw_size), raw_ptr))

    def rva_to_off(rva: int) -> int | None:
        for vaddr, span, raw_ptr in sections:
            if vaddr <= rva < vaddr + span:
                file_off = raw_ptr + (rva - vaddr)
                return file_off if 0 <= file_off < len(data) else None
        return None

    rsrc_base = rva_to_off(rsrc_rva)
    if rsrc_base is None:
        return None

    def iter_dir(dir_off: int) -> list[tuple[int, int]]:
        if dir_off < 0 or dir_off + 16 > len(data):
            return []
        num_named, num_id = struct.unpack_from("<HH", data, dir_off + 12)
        total = num_named + num_id
        entries: list[tuple[int, int]] = []
        for idx in range(total):
            e_off = dir_off + 16 + idx * 8
            if e_off + 8 > len(data):
                break
            entries.append(struct.unpack_from("<II", data, e_off))
        return entries

    def read_rsrc_name(name_id: int) -> str | None:
        if not (name_id & 0x80000000):
            return None
        str_off = rsrc_base + (name_id & 0x7FFFFFFF)
        if str_off + 2 > len(data):
            return None
        char_len = struct.unpack_from("<H", data, str_off)[0]
        raw_str = data[str_off + 2 : str_off + 2 + char_len * 2]
        if len(raw_str) != char_len * 2:
            return None
        return raw_str.decode("utf-16-le", errors="replace")

    for type_id, type_data in iter_dir(rsrc_base):
        if type_id != _PE_RT_RCDATA or not (type_data & 0x80000000):
            continue
        for name_id, name_data in iter_dir(rsrc_base + (type_data & 0x7FFFFFFF)):
            if read_rsrc_name(name_id) != "UV_PYTHON_PATH" or not (name_data & 0x80000000):
                continue
            for _lang_id, lang_data in iter_dir(rsrc_base + (name_data & 0x7FFFFFFF)):
                if lang_data & 0x80000000:
                    continue
                entry_off = rsrc_base + lang_data
                if entry_off + 16 > len(data):
                    continue
                data_rva, data_len = struct.unpack_from("<II", data, entry_off)
                payload_off = rva_to_off(data_rva)
                if payload_off is None or payload_off + data_len > len(data):
                    continue
                try:
                    return data[payload_off : payload_off + data_len].decode("utf-8")
                except UnicodeDecodeError:
                    return None
    return None


def _uv_eof_trailer_python_path(data: bytes) -> str | None:
    """Read legacy uv EOF trailer `<utf8 path><u32_le_len><magic>`."""
    if len(data) < 8 or data[-4:] not in _UV_TRAILERS:
        return None
    path_len = struct.unpack_from("<I", data, len(data) - 8)[0]
    if path_len == 0 or path_len > len(data) - 8:
        return None
    raw = data[len(data) - 8 - path_len : len(data) - 8]
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _distlib_shebang_python_path(data: bytes) -> str | None:
    """Scan full `.exe` bytes for an embedded distlib/pip `#!` shebang targeting an existing file."""
    pos = 0
    while True:
        idx = data.find(b"#!", pos)
        if idx == -1:
            return None
        pos = idx + 2
        end = len(data)
        for sep in (b"\r", b"\n"):
            found = data.find(sep, pos)
            if found != -1 and found < end:
                end = found
        raw_line = data[pos:end]
        if not raw_line or b"\x00" in raw_line:
            continue
        try:
            line = raw_line.decode("utf-8").strip()
        except UnicodeDecodeError:
            continue
        tokens = _split_tokens(line, posix=False)
        if not tokens:
            continue
        candidate = Path(tokens[0])
        try:
            if candidate.is_absolute() and candidate.is_file():
                return str(candidate)
        except OSError:
            continue


def _windows_exe_interpreter(command: str) -> str | None:
    """Resolve Python interpreter from a Windows `.exe` launcher in strict precedence order."""
    cmd_path = Path(command)
    try:
        data = cmd_path.read_bytes()
    except OSError:
        return None
    rsrc_path = _pe_rsrc_uv_python_path(data)
    if rsrc_path is not None:
        resolved = _resolve_launcher_target(rsrc_path, cmd_path)
        if resolved is not None:
            return resolved
    trailer_path = _uv_eof_trailer_python_path(data)
    if trailer_path is not None:
        resolved = _resolve_launcher_target(trailer_path, cmd_path)
        if resolved is not None:
            return resolved
    distlib_path = _distlib_shebang_python_path(data)
    if distlib_path is not None:
        return distlib_path
    sibling = cmd_path.parent / "python.exe"
    try:
        if sibling.is_file():
            return str(sibling)
    except OSError:
        return None
    return None


def _which_in_env_path(target: str, environ: Mapping[str, str]) -> str | None:
    path_value = environ["PATH"] if "PATH" in environ else next((v for k, v in environ.items() if k.upper() == "PATH"), "")
    for entry in path_value.split(os.pathsep):
        if not entry or not Path(entry).is_absolute():
            continue
        found = shutil.which(os.path.join(entry, target))
        if found is not None:
            return found
    return None


def shebang_interpreter(command: str, environ: Mapping[str, str]) -> str | None:
    """Return the absolute Python interpreter path from `command`'s shebang or `.exe` launcher, or None."""
    try:
        with open(command, "rb") as reader:
            head = reader.read(4096)
    except OSError:
        return None
    if head.startswith(b"MZ") or command.lower().endswith(".exe"):
        return _windows_exe_interpreter(command)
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
        if Path(target).is_absolute():
            return target
        return _which_in_env_path(target, environ)
    if os.path.basename(prog) in _SHELLS:
        return _sh_exec_interpreter(lines)
    return prog if Path(prog).is_absolute() else None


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
