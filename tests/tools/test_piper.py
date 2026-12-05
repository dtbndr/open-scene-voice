"""User-installed `piper` detection, synthesis via wav_to_24k_mono_ceiling, and tool checks (WS60 slice D)."""

import io
import math
import os
import sys
import wave
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile
from tools_helper import fake_tool, tool_env

from scenevoice.tools.audio import CEILING
from scenevoice.tools.checks import TOOL_CHECKS
from scenevoice.tools.piper import Piper, find_piper, synthesize_piper


def _make_wav_22k(peak: float = 1.0) -> bytes:
    t = np.arange(22050, dtype=np.float32) / 22050.0
    pcm = np.rint(peak * np.sin(2 * math.pi * 440.0 * t) * 32767).astype("<i2")
    buf = io.BytesIO()
    wavfile.write(buf, 22050, pcm)
    return buf.getvalue()


def _setup_voices(voices_dir: Path, *names: str) -> Path:
    voices_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        (voices_dir / f"{name}.onnx").write_bytes(b"onnx")
        (voices_dir / f"{name}.onnx.json").write_text("{}", encoding="utf-8")
    return voices_dir


def _fake_piper_bin(root: Path, *, wav_bytes: bytes | None = None, exit_code: int = 0) -> tuple[Path, Path, str]:
    user_bin = root / "user-bin"
    log = root / "piper_calls.log"
    payload = _make_wav_22k() if wav_bytes is None else wav_bytes
    payload_path = root / "payload.wav"
    payload_path.write_bytes(payload)
    tool_path = fake_tool(
        user_bin,
        "piper",
        f"open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '|' + sys.stdin.read() + '\\n')\n"
        "if '--help' in sys.argv:\n"
        "    print('usage: piper'); sys.exit(0)\n"
        "out = sys.argv[sys.argv.index('-f') + 1]\n"
        f"open(out, 'wb').write(open({str(payload_path)!r}, 'rb').read())\n"
        f"sys.exit({exit_code})\n",
    )
    return user_bin, log, tool_path


def test_p1_find_piper_refuses_own_bin_unset_setting_and_empty_voices_dir(tmp_path):
    # P1: .venv/bin/piper is never detected; unset/missing voices dir or missing allowlisted voice is refused.
    own_bin = tmp_path / "own-bin"
    fake_tool(own_bin, "piper", "sys.exit(0)")
    tools_file = tmp_path / "tools.env"

    res_own = find_piper({"PATH": str(own_bin), "SCENEVOICE_TOOLS_FILE": str(tools_file)}, own_bin=own_bin)
    assert isinstance(res_own, str) and "own environment" in res_own

    user_bin = tmp_path / "user-bin"
    fake_tool(user_bin, "piper", "sys.exit(0)")
    res_unset = find_piper({"PATH": str(user_bin), "SCENEVOICE_TOOLS_FILE": str(tools_file)}, own_bin=own_bin)
    assert isinstance(res_unset, str) and "SCENEVOICE_PIPER_VOICES_DIR" in res_unset

    voices_dir = _setup_voices(tmp_path / "voices", "unlisted-voice")
    res_no_voice = find_piper(
        {
            "PATH": str(user_bin),
            "SCENEVOICE_PIPER_VOICES_DIR": str(voices_dir),
            "SCENEVOICE_TOOLS_FILE": str(tools_file),
        },
        own_bin=own_bin,
    )
    assert isinstance(res_no_voice, str) and "no English Piper voice" in res_no_voice


def test_p1_find_piper_discovers_english_pairs_and_ignores_non_english_or_incomplete(tmp_path):
    # P1 (read outside workspace): any en_*.onnx with en_*.onnx.json in SCENEVOICE_PIPER_VOICES_DIR is discovered;
    # non-English voices, incomplete pairs, and traversal names are never resolved.
    user_bin = tmp_path / "user-bin"
    fake_tool(user_bin, "piper", "sys.exit(0)")
    voices_dir = _setup_voices(
        tmp_path / "voices",
        "en_US-amy-medium",
        "en_GB-alba-medium",
        "de_DE-thorsten-medium",
        "../escape",
    )
    (voices_dir / "en_GB-alan-medium.onnx").write_bytes(b"onnx-only-no-json")
    found = find_piper(
        {
            "PATH": str(user_bin),
            "SCENEVOICE_PIPER_VOICES_DIR": str(voices_dir),
            "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        },
        own_bin=tmp_path / "own-bin",
    )
    assert isinstance(found, Piper)
    assert list(found.voices) == ["en_GB-alba-medium", "en_US-amy-medium"]
    assert found.voices["en_US-amy-medium"] == voices_dir / "en_US-amy-medium.onnx"
    assert "../escape" not in found.voices
    assert "de_DE-thorsten-medium" not in found.voices


def test_p1_synthesize_piper_refuses_blank_text_before_calling_command_and_converts_valid_wav(tmp_path):
    # P1: blank text is refused before calling piper; non-blank text calls piper -m MODEL -f OUT and returns 24 kHz <= -1 dBFS WAV.
    _, log, tool_path = _fake_piper_bin(tmp_path)
    voices_dir = _setup_voices(tmp_path / "voices", "en_US-lessac-medium")
    model = voices_dir / "en_US-lessac-medium.onnx"
    work = tmp_path / "work"
    work.mkdir()

    blank_err = synthesize_piper(tool_path, model, "   \n\t ", work, environ=tool_env({}))
    assert isinstance(blank_err, str) and "blank" in blank_err
    assert not log.exists()

    wav_out = synthesize_piper(tool_path, model, "Line one.\nLine two.", work, environ=tool_env({}))
    assert isinstance(wav_out, bytes)
    call_text = log.read_text(encoding="utf-8")
    assert f"-m {model} -f " in call_text and "-c " not in call_text
    assert "Line one.\nLine two." in call_text

    with wave.open(io.BytesIO(wav_out), "rb") as reader:
        assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (1, 2, 24000)
        samples = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
    assert float(np.max(np.abs(samples))) / 32767.0 <= CEILING + 1e-4


@pytest.mark.parametrize(
    ("wav_bytes", "exit_code"),
    [
        (b"", 0),
        (b"not-a-wav", 0),
        (_make_wav_22k(), 1),
    ],
    ids=["empty", "corrupt", "nonzero-exit"],
)
def test_p1_synthesize_piper_rejects_empty_corrupt_or_nonzero_exit(tmp_path, wav_bytes, exit_code):
    # P1: empty output, corrupt WAV, or non-zero exit is never accepted as voiced audio.
    _, _, tool_path = _fake_piper_bin(tmp_path, wav_bytes=wav_bytes, exit_code=exit_code)
    voices_dir = _setup_voices(tmp_path / "voices", "en_US-lessac-medium")
    work = tmp_path / "work"
    work.mkdir()
    res = synthesize_piper(
        tool_path, voices_dir / "en_US-lessac-medium.onnx", "Hello.", work, environ=tool_env({})
    )
    assert isinstance(res, str)


def test_p1_tool_checks_piper_presence_and_smoke(tmp_path, monkeypatch):
    # P1: `piper` is registered in TOOL_CHECKS; presence runs nothing, check runs --help and one short line.
    by_name = {c.name: c for c in TOOL_CHECKS}
    assert "piper" in by_name
    user_bin, log, tool_path = _fake_piper_bin(tmp_path)
    voices_dir = _setup_voices(tmp_path / "voices", "en_US-lessac-medium")
    env = tool_env({
        "PATH": str(user_bin),
        "SCENEVOICE_PIPER_VOICES_DIR": str(voices_dir),
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    })
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "venv"))

    status = by_name["piper"].presence(env)
    assert status.available and status.path is not None and os.path.normcase(status.path) == os.path.normcase(tool_path)
    assert not log.exists()

    smoke = by_name["piper"].check(env)
    assert smoke.available and smoke.path is not None and os.path.normcase(smoke.path) == os.path.normcase(tool_path)
    lines = log.read_text(encoding="utf-8").splitlines()
    assert any("--help" in line for line in lines)
    assert any("-m " in line and "-f " in line for line in lines)
