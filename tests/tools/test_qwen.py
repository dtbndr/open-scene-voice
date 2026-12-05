"""Tests for the user-installed `mlx_audio.tts.generate` (Qwen) adapter and tool check (WS60 slice F)."""

import io
import json
import os
import struct
import wave
from pathlib import Path

import numpy as np
import pytest
from tools_helper import fake_tool, tool_env

from scenevoice.tools.audio import CEILING
from scenevoice.tools.checks import TOOL_CHECKS
from scenevoice.tools.qwen import QWEN_COMMAND, find_qwen, synthesize_qwen
from scenevoice.tools.settings import QWEN_MODEL

_HEADER_ONLY_WAV = struct.pack(
    "<4sI4s4sIHHIIHH4sI", b"RIFF", 36, b"WAVE", b"fmt ", 16, 1, 1, 24000, 48000, 2, 16, b"data", 0
)


def _qwen_check():
    return {c.name: c for c in TOOL_CHECKS}[QWEN_COMMAND]


def _make_fake_qwen(user_bin: Path, record_path: Path, *, peak: float = 0.5, exit_code: int = 0) -> Path:
    body = f"""
import io, json, math, sys, wave
import numpy as np
from scipy.io import wavfile

argv = sys.argv[1:]
if argv == ["--help"]:
    print("usage: mlx_audio.tts.generate")
    raise SystemExit(0)

text = sys.stdin.read()
open({str(record_path)!r}, "w").write(json.dumps({{"argv": argv, "stdin": text}}))
if {exit_code} != 0:
    sys.stderr.write("generation failed\\n")
    raise SystemExit({exit_code})
out_dir = argv[argv.index("--output_path") + 1]
prefix = argv[argv.index("--file_prefix") + 1]
t = np.arange(2400, dtype=np.float32) / 24000.0
samples = ({peak} * np.sin(2 * math.pi * 440.0 * t)).astype(np.float32)
buf = io.BytesIO()
wavfile.write(buf, 24000, samples)
open(f"{{out_dir}}/{{prefix}}.wav", "wb").write(buf.getvalue())
"""
    return fake_tool(user_bin, QWEN_COMMAND, body)


def _cache_qwen_repo(hf_hub: Path, repo_id: str) -> Path:
    snap = hf_hub / f"models--{repo_id.replace('/', '--')}" / "snapshots" / "rev1"
    snap.mkdir(parents=True)
    (snap / "config.json").write_text("{}", encoding="utf-8")
    return snap


def test_p1_find_qwen_checks_command_and_folder_or_cached_repo_id(tmp_path: Path):
    # P1: presence requires command on PATH and SCENEVOICE_QWEN_MODEL as an existing folder or cached HF repo id.
    user_bin = tmp_path / "bin"
    user_bin.mkdir()
    hf_hub = tmp_path / "hf_hub"
    base_env = {"PATH": str(user_bin), "HF_HUB_CACHE": str(hf_hub)}

    assert isinstance(find_qwen(base_env), str)
    _make_fake_qwen(user_bin, tmp_path / "rec.json")
    assert isinstance(find_qwen(base_env), str)  # SCENEVOICE_QWEN_MODEL unset

    missing_dir = tmp_path / "no-such-model"
    assert isinstance(find_qwen({**base_env, QWEN_MODEL: str(missing_dir)}), str)

    model_dir = tmp_path / "qwen-folder"
    model_dir.mkdir()
    found_dir = find_qwen({**base_env, QWEN_MODEL: str(model_dir)})
    assert not isinstance(found_dir, str)
    assert found_dir.model == str(model_dir)

    repo_id = "mlx-community/Qwen3-TTS-CustomVoice"
    assert isinstance(find_qwen({**base_env, QWEN_MODEL: repo_id}), str)
    _cache_qwen_repo(hf_hub, repo_id)
    found_repo = find_qwen({**base_env, QWEN_MODEL: repo_id})
    assert not isinstance(found_repo, str)
    assert found_repo.model == repo_id


def test_p1_synthesize_qwen_refuses_blank_text_before_calling_tool(tmp_path: Path):
    # P1: empty/blank stdin makes mlx_audio.tts.generate invent ~11 s of audio; refuse before calling it.
    user_bin = tmp_path / "bin"
    user_bin.mkdir()
    ran = tmp_path / "ran.json"
    cmd = _make_fake_qwen(user_bin, ran)
    folder = tmp_path / "run"
    folder.mkdir()

    result = synthesize_qwen(str(cmd), "/model", "ryan", "   \n  ", folder, environ=tool_env({"PATH": str(user_bin)}))
    assert isinstance(result, str)
    assert not ran.exists()


def test_p1_synthesize_qwen_passes_expected_flags_and_clamps_to_ceiling(tmp_path: Path):
    # P1: --model, --voice, --lang_code english, --output_path, --file_prefix take, --join_audio; no --instruct; -1 dBFS ceiling.
    user_bin = tmp_path / "bin"
    user_bin.mkdir()
    ran = tmp_path / "rec.json"
    cmd = _make_fake_qwen(user_bin, ran, peak=1.0)
    folder = tmp_path / "run"
    folder.mkdir()

    wav = synthesize_qwen(str(cmd), "/my/qwen", "ryan", "Hello world.", folder, environ=tool_env({"PATH": str(user_bin)}))
    assert isinstance(wav, bytes)
    recorded = json.loads(ran.read_text(encoding="utf-8"))
    argv = recorded["argv"]
    assert recorded["stdin"] == "Hello world."
    assert argv[argv.index("--model") + 1] == "/my/qwen"
    assert argv[argv.index("--voice") + 1] == "ryan"
    assert argv[argv.index("--lang_code") + 1] == "english"
    assert argv[argv.index("--output_path") + 1] == str(folder)
    assert argv[argv.index("--file_prefix") + 1] == "take"
    assert "--join_audio" in argv
    assert "--instruct" not in argv

    with wave.open(io.BytesIO(wav), "rb") as reader:
        assert (reader.getframerate(), reader.getnchannels(), reader.getsampwidth()) == (24000, 1, 2)
        samples = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
    peak = float(np.max(np.abs(samples))) / 32767.0
    assert peak <= CEILING + 1e-4


@pytest.mark.parametrize(
    ("exit_code", "wav_bytes"),
    [
        (1, b"ignored"),
        (0, b""),
        (0, _HEADER_ONLY_WAV),
    ],
)
def test_p1_synthesize_qwen_requires_exit_0_and_non_empty_audio(tmp_path: Path, exit_code: int, wav_bytes: bytes):
    # P1: both exit code 0 AND non-empty valid audio are required.
    user_bin = tmp_path / "bin"
    user_bin.mkdir()
    body = f"""
import sys
if {wav_bytes!r}:
    open("take.wav", "wb").write({wav_bytes!r})
raise SystemExit({exit_code})
"""
    cmd = fake_tool(user_bin, QWEN_COMMAND, body)
    folder = tmp_path / "run"
    folder.mkdir()

    result = synthesize_qwen(str(cmd), "/my/qwen", "ryan", "Hello.", folder, environ=tool_env({"PATH": str(user_bin)}))
    assert isinstance(result, str)


def test_p1_qwen_tool_check_probes_help_and_model_without_synthesizing(tmp_path: Path):
    # P1: TOOL_CHECKS probes --help and model presence only (no 15 GB / 4.5 GB smoke synthesis).
    user_bin = tmp_path / "bin"
    user_bin.mkdir()
    ran = tmp_path / "ran.json"
    cmd = _make_fake_qwen(user_bin, ran)
    model_dir = tmp_path / "qwen-model"
    model_dir.mkdir()
    env = tool_env({"PATH": str(user_bin), QWEN_MODEL: str(model_dir), "HF_HUB_CACHE": str(tmp_path / "hf")})

    check = _qwen_check()
    assert check.presence(env).available is True
    assert not ran.exists()

    status = check.check(env)
    assert status.available is True and status.path is not None and os.path.normcase(status.path) == os.path.normcase(str(cmd))
    assert not ran.exists()  # only --help ran, never synthesis
