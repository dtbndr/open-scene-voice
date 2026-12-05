"""User-installed `kokoro` detection, spaCy shebang guard, HF cache voices, synthesis, and tool checks (WS60 slice E)."""

import io
import math
import os
import stat
import sys
import wave
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile
from tools_helper import fake_tool

from scenevoice.tools.audio import CEILING
from scenevoice.tools.checks import TOOL_CHECKS
from scenevoice.tools.kokoro import (
    Kokoro,
    find_kokoro,
    list_kokoro_voices,
    synthesize_kokoro,
)


def _make_wav(rate: int = 24000, peak: float = 1.0) -> bytes:
    t = np.arange(rate, dtype=np.float32) / float(rate)
    pcm = np.rint(peak * np.sin(2 * math.pi * 440.0 * t) * 32767).astype("<i2")
    buf = io.BytesIO()
    wavfile.write(buf, rate, pcm)
    return buf.getvalue()


def _header_only_wav() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(24000)
        writer.writeframes(b"")
    return buf.getvalue()


def _setup_hf_cache(
    hub_dir: Path,
    *,
    voices: tuple[str, ...] = ("af_heart",),
    with_config: bool = True,
    with_weights: bool = True,
    rev: str = "abc123",
) -> Path:
    snap = hub_dir / "models--hexgrad--Kokoro-82M" / "snapshots" / rev
    snap.mkdir(parents=True, exist_ok=True)
    if rev:
        refs = hub_dir / "models--hexgrad--Kokoro-82M" / "refs"
        refs.mkdir(parents=True, exist_ok=True)
        (refs / "main").write_text(rev + "\n", encoding="utf-8")
    if with_config:
        (snap / "config.json").write_text("{}", encoding="utf-8")
    if with_weights:
        (snap / "kokoro-v1_0.pth").write_bytes(b"weights")
    if voices:
        vdir = snap / "voices"
        vdir.mkdir(parents=True, exist_ok=True)
        for name in voices:
            (vdir / f"{name}.pt").write_bytes(b"voice")
    return hub_dir


def _fake_python(root: Path, *, has_spacy: bool = True, name: str = "fake-python") -> tuple[Path, Path]:
    log = root / f"{name}_calls.log"
    interp = root / name
    body = (
        f"#!{sys.executable}\n"
        "import os, sys\n"
        f"open({str(log)!r}, 'a').write(os.getcwd() + '|' + repr(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[1:3] == ['-c', 'import en_core_web_sm']:\n"
    )
    if has_spacy:
        body += "    sys.exit(0)\n"
    else:
        body += "    sys.stderr.write('ModuleNotFoundError: en_core_web_sm\\n'); sys.exit(1)\n"
    body += (
        "if len(sys.argv) > 1 and sys.argv[1] != '-c':\n"
        "    sys.argv = sys.argv[1:]\n"
        "    exec(compile(open(sys.argv[0]).read(), sys.argv[0], 'exec'), {'__name__': '__main__'})\n"
    )
    interp.write_text(body, encoding="utf-8")
    interp.chmod(interp.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return interp, log


def _fake_kokoro(
    user_bin: Path,
    shebang: str,
    root: Path,
    *,
    wav_bytes: bytes | None = None,
    exit_code: int = 0,
    stdout_banner: str = "Press Ctrl+D (or Ctrl+Z on Windows) to finish...",
) -> tuple[Path, Path]:
    user_bin.mkdir(parents=True, exist_ok=True)
    log = root / "kokoro_calls.log"
    payload = _make_wav() if wav_bytes is None else wav_bytes
    payload_path = root / "payload.wav"
    payload_path.write_bytes(payload)
    script = user_bin / "kokoro"
    script.write_text(
        f"{shebang}\n"
        "import sys\n"
        f"open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '|' + sys.stdin.read() + '\\n')\n"
        f"print({stdout_banner!r})\n"
        "out = sys.argv[sys.argv.index('-o') + 1]\n"
        f"open(out, 'wb').write(open({str(payload_path)!r}, 'rb').read())\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return script, log


_SKIP_WIN32_SHEBANG = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX shebang execution is not supported on Windows"
)


@_SKIP_WIN32_SHEBANG
def test_p0_kokoro_never_runs_when_spacy_fails_or_cannot_be_checked(tmp_path, monkeypatch):
    # P0-class by effect: kokoro must NEVER run when en_core_web_sm is missing or its interpreter cannot be checked
    # (otherwise kokoro downloads & pip-installs en_core_web_sm even with HF_HUB_OFFLINE=1).
    user_bin = tmp_path / "user-bin"
    hub = _setup_hf_cache(tmp_path / "hf" / "hub", voices=("af_heart",))
    own_bin = tmp_path / "own-bin"

    # Case 1: interpreter reports en_core_web_sm missing
    interp_fail, _ = _fake_python(tmp_path, has_spacy=False, name="py-fail")
    _, kokoro_log = _fake_kokoro(user_bin, f"#!{interp_fail}", tmp_path)
    env = {"PATH": str(user_bin), "HF_HUB_CACHE": str(hub)}
    assert isinstance(find_kokoro(env, own_bin=own_bin), str)
    res = synthesize_kokoro(str(user_bin / "kokoro"), "af_heart", "Hello.", tmp_path, environ=env)
    assert isinstance(res, str) and "en_core_web_sm" in res
    assert not kokoro_log.exists()

    # Case 2: binary/no-shebang executable -> cannot determine interpreter -> refused, kokoro never runs
    bin_kokoro = user_bin / "kokoro"
    bin_kokoro.write_bytes(b"\xcf\xfa\xed\xfe\x00\x00\x00\x00")
    bin_kokoro.chmod(bin_kokoro.stat().st_mode | stat.S_IXUSR)
    assert isinstance(find_kokoro(env, own_bin=own_bin), str)
    res_bin = synthesize_kokoro(str(bin_kokoro), "af_heart", "Hello.", tmp_path, environ=env)
    assert isinstance(res_bin, str)
    assert not kokoro_log.exists()

    # Case 3: cwd has an en_core_web_sm.py decoy; check must run from an empty cwd, not caller's cwd
    decoy_dir = tmp_path / "decoy"
    decoy_dir.mkdir()
    (decoy_dir / "en_core_web_sm.py").write_text("# decoy\n", encoding="utf-8")
    monkeypatch.chdir(decoy_dir)
    interp_ok, interp_log = _fake_python(tmp_path, has_spacy=True, name="py-ok")
    _fake_kokoro(user_bin, f"#!/bin/sh\n'''exec' {interp_ok} \"$0\" \"$@\"\n' '''", tmp_path)
    found = find_kokoro(env, own_bin=own_bin)
    assert isinstance(found, Kokoro)
    recorded_cwd = interp_log.read_text(encoding="utf-8").splitlines()[0].split("|", 1)[0]
    assert Path(recorded_cwd) != decoy_dir


@_SKIP_WIN32_SHEBANG
def test_p1_shebang_sh_exec_and_env_forms_are_supported(tmp_path):
    # P1: pip/uv sh-exec wrapper shebangs and `#!/usr/bin/env` shebangs resolve to the real interpreter.
    hub = _setup_hf_cache(tmp_path / "hf" / "hub", voices=("af_heart",))
    own_bin = tmp_path / "own-bin"
    interp, _ = _fake_python(tmp_path, has_spacy=True)

    # sh exec form
    user_bin = tmp_path / "sh-bin"
    _fake_kokoro(user_bin, f"#!/bin/sh\n'''exec' {interp} \"$0\" \"$@\"\n' '''", tmp_path)
    found_sh = find_kokoro({"PATH": str(user_bin), "HF_HUB_CACHE": str(hub)}, own_bin=own_bin)
    assert isinstance(found_sh, Kokoro) and found_sh.interpreter == str(interp)

    # /usr/bin/env form
    env_bin = tmp_path / "env-bin"
    _fake_kokoro(env_bin, f"#!/usr/bin/env {interp.name}", tmp_path)
    found_env = find_kokoro(
        {"PATH": f"{env_bin}:{tmp_path}", "HF_HUB_CACHE": str(hub)}, own_bin=own_bin
    )
    assert isinstance(found_env, Kokoro) and found_env.interpreter == str(interp)


def test_p1_list_kokoro_voices_respects_hf_env_precedence_and_filters_english(tmp_path):
    # P1 (read outside workspace): HF_HUB_CACHE > HF_HOME > XDG_CACHE_HOME; only af_/am_/bf_/bm_ .pt voices.
    hf_hub = _setup_hf_cache(tmp_path / "hub1", voices=("af_heart", "bf_emma", "jf_alpha", "zf_xiaoxiao"))
    hf_home = _setup_hf_cache(tmp_path / "hf_home" / "hub", voices=("am_adam",)).parent
    xdg = _setup_hf_cache(tmp_path / "xdg" / "huggingface" / "hub", voices=("bm_lewis",)).parent.parent

    assert list_kokoro_voices({"HF_HUB_CACHE": str(hf_hub), "HF_HOME": str(hf_home)}) == ("af_heart", "bf_emma")
    assert list_kokoro_voices({"HF_HOME": str(hf_home), "XDG_CACHE_HOME": str(xdg)}) == ("am_adam",)
    assert list_kokoro_voices({"XDG_CACHE_HOME": str(xdg)}) == ("bm_lewis",)
    # Missing weights or config -> no voices usable
    no_weights = _setup_hf_cache(tmp_path / "no_weights", voices=("af_heart",), with_weights=False)
    assert list_kokoro_voices({"HF_HUB_CACHE": str(no_weights)}) == ()


@_SKIP_WIN32_SHEBANG
def test_p1_find_kokoro_refuses_own_bin_missing_weights_and_empty_voices(tmp_path):
    # P1: own_bin is never used; missing weights/config or no English voices give plain messages.
    own_bin = tmp_path / "own-bin"
    interp, _ = _fake_python(tmp_path, has_spacy=True)
    _fake_kokoro(own_bin, f"#!{interp}", tmp_path)
    assert "own environment" in str(find_kokoro({"PATH": str(own_bin)}, own_bin=own_bin))

    user_bin = tmp_path / "user-bin"
    _fake_kokoro(user_bin, f"#!/bin/sh\n'''exec' {interp} \"$0\" \"$@\"\n' '''", tmp_path)
    empty_hub = tmp_path / "empty_hub"
    assert "hexgrad/Kokoro-82M" in str(
        find_kokoro({"PATH": str(user_bin), "HF_HUB_CACHE": str(empty_hub)}, own_bin=own_bin)
    )

    non_en_hub = _setup_hf_cache(tmp_path / "non_en", voices=("jf_alpha",))
    assert "no cached English Kokoro voice" in str(
        find_kokoro({"PATH": str(user_bin), "HF_HUB_CACHE": str(non_en_hub)}, own_bin=own_bin)
    )


@_SKIP_WIN32_SHEBANG
def test_p1_synthesize_kokoro_runs_command_resamples_and_rejects_blank_or_empty_wav(tmp_path):
    # P1: runs `-o OUT.wav --voice NAME` with stdin, captures stdout banner, scales to <= -1 dBFS,
    # and rejects blank text and 44-byte header-only WAVs.
    user_bin = tmp_path / "user-bin"
    hub = _setup_hf_cache(tmp_path / "hf" / "hub", voices=("af_heart",))
    interp, _ = _fake_python(tmp_path, has_spacy=True)
    script, log = _fake_kokoro(
        user_bin, f"#!/bin/sh\n'''exec' {interp} \"$0\" \"$@\"\n' '''", tmp_path, wav_bytes=_make_wav(24000, peak=1.0)
    )
    env = {"PATH": str(user_bin), "HF_HUB_CACHE": str(hub)}
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    wav = synthesize_kokoro(str(script), "af_heart", "Hello world.", run_dir, environ=env)
    assert isinstance(wav, bytes)
    assert f"-o {run_dir / 'out.wav'} --voice af_heart|Hello world." in log.read_text(encoding="utf-8")
    with wave.open(io.BytesIO(wav)) as reader:
        assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (1, 2, 24000)
        pcm = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
    assert int(np.abs(pcm).max()) <= round(CEILING * 32767) + 1

    # Blank text refused before running kokoro
    before = log.read_text(encoding="utf-8")
    assert isinstance(synthesize_kokoro(str(script), "af_heart", "   ", run_dir, environ=env), str)
    assert log.read_text(encoding="utf-8") == before

    # 44-byte header-only WAV (empty output) is refused
    script_empty, _ = _fake_kokoro(
        user_bin, f"#!/bin/sh\n'''exec' {interp} \"$0\" \"$@\"\n' '''", tmp_path, wav_bytes=_header_only_wav(), exit_code=0
    )
    res_empty = synthesize_kokoro(str(script_empty), "af_heart", "Hello.", run_dir, environ=env)
    assert isinstance(res_empty, str) and "unreadable audio" in res_empty


@_SKIP_WIN32_SHEBANG
def test_p1_kokoro_tool_check_presence_and_smoke(tmp_path):
    # P1: TOOL_CHECKS registers `kokoro`; check runs smoke only after spaCy and cache checks pass.
    check = next(c for c in TOOL_CHECKS if c.name == "kokoro")
    user_bin = tmp_path / "user-bin"
    hub = _setup_hf_cache(tmp_path / "hf" / "hub", voices=("af_heart",))
    interp, _ = _fake_python(tmp_path, has_spacy=True)
    _fake_kokoro(user_bin, f"#!/bin/sh\n'''exec' {interp} \"$0\" \"$@\"\n' '''", tmp_path)
    env = {"PATH": f"{user_bin}:/usr/bin:/bin", "HF_HUB_CACHE": str(hub)}

    assert check.presence(env).available
    assert check.check(env).available

    # When spaCy fails, check fails without running kokoro
    interp_bad, _ = _fake_python(tmp_path, has_spacy=False, name="py-bad")
    _, log_bad = _fake_kokoro(user_bin, f"#!{interp_bad}", tmp_path)
    log_bad.unlink()
    res = check.check(env)
    assert not res.available
    assert not log_bad.exists()


def _build_pe_with_uv_python_path(python_path: str) -> bytes:
    """Build a minimal valid PE32+ binary with an RT_RCDATA 'UV_PYTHON_PATH' resource."""
    import struct

    data_bytes = python_path.encode("utf-8")
    rsrc_rva = 0x2000
    rsrc_raw = 0x200

    # Layout inside .rsrc section:
    # 0x00: Root dir (16B) + 1 entry (8B) = 24B -> Type 10 (RT_RCDATA) -> subdir at 0x18
    # 0x18: Type dir (16B) + 1 entry (8B) = 24B -> Name string at 0x58 -> subdir at 0x30
    # 0x30: Name dir (16B) + 1 entry (8B) = 24B -> Lang 0 -> data entry at 0x48
    # 0x48: IMAGE_RESOURCE_DATA_ENTRY (16B): OffsetToData (RVA), Size, CodePage, Reserved
    # 0x58: Unicode string: uint16 len + UTF-16LE "UV_PYTHON_PATH" (2 + 28 = 30B -> 0x76, pad to 0x78)
    # 0x78: payload bytes
    name_utf16 = "UV_PYTHON_PATH".encode("utf-16-le")
    name_off = 0x58
    data_off = (name_off + 2 + len(name_utf16) + 3) & ~3

    root_dir = struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 10, 0x80000000 | 0x18)
    type_dir = struct.pack("<IIHHHH", 0, 0, 0, 0, 1, 0) + struct.pack("<II", 0x80000000 | name_off, 0x80000000 | 0x30)
    name_dir = struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 0, 0x48)
    data_entry = struct.pack("<IIII", rsrc_rva + data_off, len(data_bytes), 0, 0)
    name_struct = struct.pack("<H", len("UV_PYTHON_PATH")) + name_utf16
    rsrc = root_dir + type_dir + name_dir + data_entry + name_struct
    rsrc += b"\x00" * (data_off - len(rsrc)) + data_bytes
    rsrc_padded = rsrc + b"\x00" * ((0x200 - len(rsrc) % 0x200) % 0x200)

    # DOS header (0x40 bytes): MZ + e_lfanew = 0x80
    dos = bytearray(0x80)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x80)

    # PE signature + COFF header (20B) + Optional header PE32+ (240B) + 1 section header (40B)
    pe_sig = b"PE\x00\x00"
    coff = struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, 240, 0x0022)
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x020B)  # PE32+
    struct.pack_into("<I", opt, 108, 16)  # NumberOfRvaAndSizes
    # DataDirectory[2] (Resource Table) starts at opt offset 112 + 2*8 = 128
    struct.pack_into("<II", opt, 128, rsrc_rva, len(rsrc))
    sec = struct.pack(
        "<8sIIIIIIHHI",
        b".rsrc\x00\x00\x00",
        len(rsrc),
        rsrc_rva,
        len(rsrc_padded),
        rsrc_raw,
        0,
        0,
        0,
        0,
        0x40000040,
    )
    header = bytes(dos) + pe_sig + coff + bytes(opt) + sec
    header += b"\x00" * (rsrc_raw - len(header))
    return header + rsrc_padded


def test_p1_shebang_interpreter_env_uses_case_insensitive_path_and_per_dir_which(tmp_path, monkeypatch):
    # P1: #!/usr/bin/env resolves via case-insensitive PATH and never picks up a decoy in cwd.
    from scenevoice.tools.kokoro import shebang_interpreter

    user_bin = tmp_path / "user-bin"
    cwd_dir = tmp_path / "cwd"
    user_bin.mkdir()
    cwd_dir.mkdir()
    real_py = fake_tool(user_bin, "fake-py", "pass")
    fake_tool(cwd_dir, "fake-py", "pass")
    script = user_bin / "kokoro"
    script.write_text("#!/usr/bin/env fake-py\n", encoding="utf-8")
    monkeypatch.chdir(cwd_dir)
    found_py = shebang_interpreter(str(script), {"Path": str(user_bin)})
    assert found_py is not None and os.path.normcase(found_py) == os.path.normcase(real_py)


def test_p1_shebang_interpreter_windows_exe_precedence_and_fallbacks(tmp_path):
    # P1: Windows .exe launcher resolves in strict order:
    # (1a) PE RT_RCDATA UV_PYTHON_PATH, (1b) legacy uv EOF trailer, (2) full-file distlib #!, (3) sibling python.exe.
    import struct

    from scenevoice.tools.kokoro import shebang_interpreter

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sibling_py = bin_dir / "python.exe"
    sibling_py.write_bytes(b"MZ")
    spaced_dir = tmp_path / "Python 312"
    spaced_dir.mkdir()
    distlib_py = spaced_dir / "python.exe"
    distlib_py.write_bytes(b"MZ")
    uv_py = tmp_path / "uv-env" / "python.exe"
    uv_py.parent.mkdir()
    uv_py.write_bytes(b"MZ")
    rsrc_py = tmp_path / "rsrc-env" / "python.exe"
    rsrc_py.parent.mkdir()
    rsrc_py.write_bytes(b"MZ")

    # (1a) PE RT_RCDATA UV_PYTHON_PATH (relative path) wins over legacy trailer, #!, and sibling
    exe_rsrc = bin_dir / "kokoro_rsrc.exe"
    rel_rsrc = "../rsrc-env/python.exe"
    pe_bytes = _build_pe_with_uv_python_path(rel_rsrc)
    legacy_tail = str(uv_py).encode("utf-8") + struct.pack("<I", len(str(uv_py).encode("utf-8"))) + b"UVSC"
    exe_rsrc.write_bytes(pe_bytes + f'#!"{distlib_py}"\r\nPK\x03\x04'.encode() + legacy_tail)
    assert shebang_interpreter(str(exe_rsrc), {}) == str(rsrc_py)

    # (1b) Legacy uv EOF trailer wins over embedded #! and sibling
    exe_uv = bin_dir / "kokoro_uv.exe"
    rel_uv = b"../uv-env/python.exe"
    exe_uv.write_bytes(b"MZ" + b"\x00" * 5000 + f'#!"{distlib_py}"\r\nPK\x03\x04'.encode() + rel_uv + struct.pack("<I", len(rel_uv)) + b"UVSC")
    assert shebang_interpreter(str(exe_uv), {}) == str(uv_py)

    # (2) Full-file distlib #! (>4096 bytes, no preceding newline, quoted path with spaces) wins over sibling
    exe_dist = bin_dir / "kokoro_dist.exe"
    exe_dist.write_bytes(b"MZ" + b"\x00" * 5000 + f'#!"{distlib_py}"\r\nPK\x03\x04'.encode())
    assert shebang_interpreter(str(exe_dist), {}) == str(distlib_py)

    # (3) Sibling python.exe fallback when no metadata is present
    exe_sib = bin_dir / "kokoro_sib.exe"
    exe_sib.write_bytes(b"MZ" + b"\x00" * 128)
    assert shebang_interpreter(str(exe_sib), {}) == str(sibling_py)


def test_p1_hf_cache_falls_back_to_userprofile_and_rejects_colon_or_backslash_ref(tmp_path):
    # P1 + read outside workspace: HF cache falls back to USERPROFILE when HOME is absent,
    # and refs/main rejects ':' and '\\' so Windows drive-relative refs cannot escape snapshots/.
    from scenevoice.tools.hf_cache import find_hf_snapshot, hf_hub_cache

    assert hf_hub_cache({"USERPROFILE": str(tmp_path)}) == tmp_path / ".cache" / "huggingface" / "hub"

    hub = _setup_hf_cache(tmp_path / "hf" / "hub", voices=("af_heart",), rev="goodrev")
    refs_main = hub / "models--hexgrad--Kokoro-82M" / "refs" / "main"
    for bad_ref in ("D:evil", r"..\evil"):
        refs_main.write_text(bad_ref + "\n", encoding="utf-8")
        snap = find_hf_snapshot({"HF_HUB_CACHE": str(hub)}, "hexgrad/Kokoro-82M", is_valid=lambda p: (p / "config.json").is_file())
        assert snap is not None and snap.name == "goodrev"
