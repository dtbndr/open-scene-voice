"""Qwen provider factory with a fake `mlx_audio.tts.generate` executable (WS60 slice F)."""

import io
import os
import sys
import wave
from pathlib import Path

import numpy as np
import pytest
from run_synth_helper import Recorder, run
from tools_helper import fake_tool, tool_env

from scenevoice.synth import ProviderError, ProviderRequest, validate_audio
from scenevoice.synth.make_qwen_provider import make_qwen_provider
from scenevoice.tools.audio import CEILING
from scenevoice.tools.qwen import QWEN_COMMAND
from scenevoice.tools.settings import QWEN_MODEL

MODEL = "qwen3-tts-customvoice"
SENTINEL = "sk-or-SENTINEL-must-never-be-read"


def _ready_env(tmp_path: Path, body: str) -> dict[str, str]:
    user_bin = tmp_path / "user-bin"
    user_bin.mkdir(exist_ok=True)
    fake_tool(user_bin, QWEN_COMMAND, body)
    model_dir = tmp_path / "qwen-model"
    model_dir.mkdir(exist_ok=True)
    return tool_env({"PATH": str(user_bin), QWEN_MODEL: str(model_dir)})


def _wav_tool_body(*, peak: float = 0.5) -> str:
    return f"""
import io, math, sys
import numpy as np
from scipy.io import wavfile
argv = sys.argv[1:]
out_dir = argv[argv.index("--output_path") + 1]
prefix = argv[argv.index("--file_prefix") + 1]
t = np.arange(2400, dtype=np.float32) / 24000.0
samples = ({peak} * np.sin(2 * math.pi * 440.0 * t)).astype(np.float32)
buf = io.BytesIO()
wavfile.write(buf, 24000, samples)
open(f"{{out_dir}}/{{prefix}}.wav", "wb").write(buf.getvalue())
"""


def test_p1_make_qwen_provider_returns_valid_24k_mono_wav_under_ceiling(tmp_path: Path):
    # P1: output contract: 24 kHz mono 16-bit, loud audio scaled to -1 dBFS, WAV validates.
    env = _ready_env(tmp_path, _wav_tool_body(peak=1.0))
    provider = make_qwen_provider(env, MODEL, directory=tmp_path)
    audio = provider(ProviderRequest("Hello there.", "before", "after", "ryan", None, None))
    assert validate_audio(audio) is None
    with wave.open(io.BytesIO(audio.wav)) as reader:
        assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (1, 2, 24000)
        samples = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
    assert int(np.abs(samples).max()) == round(CEILING * 32767)


def test_p1_make_qwen_provider_refuses_blank_text_and_maps_missing_exec_to_invalid_input(tmp_path: Path):
    # P1: blank text is refused before calling the tool; unreadable exec maps to invalid_input.
    env = _ready_env(tmp_path, "raise SystemExit(0)")
    provider = make_qwen_provider(env, MODEL, directory=tmp_path)
    with pytest.raises(ProviderError) as blank_exc:
        provider(ProviderRequest("   ", "before", "after", "ryan", None, None))
    assert blank_exc.value.kind == "invalid_input"

    Path(env["PATH"], QWEN_COMMAND + (".cmd" if sys.platform == "win32" else "")).unlink()
    with pytest.raises(ProviderError) as missing_exc:
        provider(ProviderRequest("Hello.", "before", "after", "ryan", None, None))
    assert missing_exc.value.kind == "invalid_input"


def test_keyless_run_reads_no_env_or_key_file_and_hands_the_factory_only_tool_settings(tmp_path: Path):
    # Key-leak criterion: a keyless Qwen synth never opens .env or the key file, even a broken one.
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"OPENROUTER_API_KEY={SENTINEL}\n")
    keys = tmp_path / "keys.env"
    keys.write_text("this is not a key file\x00\xff")
    env = _ready_env(tmp_path, _wav_tool_body())
    seen: list[dict[str, str]] = []

    def factory(factory_env, model, *, directory):
        seen.append(dict(factory_env))
        return make_qwen_provider(factory_env, model, directory=directory)

    rec = Recorder()
    rec.factory = factory  # type: ignore[method-assign]
    xdg = tmp_path / "xdg"
    code, err = run(
        tmp_path, rec, env={**env, "XDG_CONFIG_HOME": str(xdg), "HOME": str(tmp_path), "OPENROUTER_API_KEY": SENTINEL},
        model=MODEL, voice="ryan", language=None, dotenv_path=dotenv, key_file_path=keys,
    )  # fmt: skip
    assert code == 0, err
    assert SENTINEL not in err and len(seen) == 1
    assert SENTINEL not in seen[0].values() and "OPENROUTER_API_KEY" not in seen[0]
    expected = {"PATH", "HOME", "XDG_CONFIG_HOME", QWEN_MODEL}
    if sys.platform == "win32":
        expected |= {k for k in ("COMSPEC", "SYSTEMROOT") if k in os.environ}
    assert set(seen[0]) == expected
