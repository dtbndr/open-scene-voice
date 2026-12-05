"""Kokoro BYOLI provider factory with fake `kokoro` executable and fake HF cache."""

import io
import math
import stat
import sys
import wave
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile

from scenevoice.synth import ProviderError, ProviderRequest, validate_audio
from scenevoice.synth.make_kokoro_provider import make_kokoro_provider
from scenevoice.tools.audio import CEILING

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX shebang execution is not supported on Windows"
)


def _make_wav(rate: int = 24000, peak: float = 0.5) -> bytes:
    t = np.arange(rate, dtype=np.float32) / float(rate)
    pcm = np.rint(peak * np.sin(2 * math.pi * 440.0 * t) * 32767).astype("<i2")
    buf = io.BytesIO()
    wavfile.write(buf, rate, pcm)
    return buf.getvalue()


def _setup_env(root: Path, *, wav_bytes: bytes | None = None, exit_code: int = 0) -> tuple[dict[str, str], Path]:
    hub = root / "hf" / "hub"
    snap = hub / "models--hexgrad--Kokoro-82M" / "snapshots" / "rev1"
    (snap / "voices").mkdir(parents=True)
    (hub / "models--hexgrad--Kokoro-82M" / "refs").mkdir(parents=True)
    (hub / "models--hexgrad--Kokoro-82M" / "refs" / "main").write_text("rev1\n", encoding="utf-8")
    (snap / "config.json").write_text("{}", encoding="utf-8")
    (snap / "kokoro-v1_0.pth").write_bytes(b"weights")
    (snap / "voices" / "af_heart.pt").write_bytes(b"voice")

    interp = root / "fake-python"
    interp.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if sys.argv[1:3] == ['-c', 'import en_core_web_sm']:\n"
        "    sys.exit(0)\n"
        "sys.argv = sys.argv[1:]\n"
        "exec(compile(open(sys.argv[0]).read(), sys.argv[0], 'exec'), {'__name__': '__main__'})\n",
        encoding="utf-8",
    )
    interp.chmod(interp.stat().st_mode | stat.S_IXUSR)

    user_bin = root / "user-bin"
    user_bin.mkdir()
    log = root / "kokoro.log"
    payload_path = root / "payload.wav"
    payload_path.write_bytes(_make_wav() if wav_bytes is None else wav_bytes)
    script = user_bin / "kokoro"
    script.write_text(
        f"#!/bin/sh\n'''exec' {interp} \"$0\" \"$@\"\n' '''\n"
        "import sys\n"
        f"open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '|' + sys.stdin.read() + '\\n')\n"
        "out = sys.argv[sys.argv.index('-o') + 1]\n"
        f"open(out, 'wb').write(open({str(payload_path)!r}, 'rb').read())\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return {"PATH": f"{user_bin}:/usr/bin:/bin", "HF_HUB_CACHE": str(hub)}, log


def _req(body: str = "hello", voice: str = "af_heart") -> ProviderRequest:
    return ProviderRequest(body, "before", "after", voice, None, None)


def test_p1_kokoro_provider_synthesizes_valid_wav_and_ignores_context(tmp_path):
    # P1: valid 24 kHz mono WAV <= -1 dBFS, passes validate_audio, context is ignored.
    env, log = _setup_env(tmp_path, wav_bytes=_make_wav(peak=1.0))
    proj = tmp_path / "proj"
    proj.mkdir()
    provider = make_kokoro_provider(env, "kokoro", directory=proj)
    audio = provider(_req("Hello world."))
    assert audio.mime_type == "audio/wav" and audio.alignment is None
    assert validate_audio(audio) is None
    with wave.open(io.BytesIO(audio.wav)) as reader:
        assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (1, 2, 24000)
        pcm = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
    assert int(np.abs(pcm).max()) <= round(CEILING * 32767) + 1
    logged = log.read_text(encoding="utf-8")
    assert "--voice af_heart|Hello world." in logged and "before" not in logged and "after" not in logged


@pytest.mark.parametrize(("body", "voice"), [("", "af_heart"), ("hello", "af_uncached")])
def test_p1_kokoro_provider_refuses_blank_text_and_uncached_voice(tmp_path, body, voice):
    # P1: blank text and uncached/unknown voices fail with invalid_input before running kokoro.
    env, log = _setup_env(tmp_path)
    provider = make_kokoro_provider(env, "kokoro", directory=tmp_path)
    with pytest.raises(ProviderError) as caught:
        provider(_req(body=body, voice=voice))
    assert caught.value.kind == "invalid_input"
    assert not log.exists()


def test_p1_kokoro_provider_maps_command_failure_to_plain_provider_error(tmp_path):
    # P1: non-zero exit becomes a plain ProviderError without a traceback.
    env, _ = _setup_env(tmp_path, exit_code=1)
    provider = make_kokoro_provider(env, "kokoro", directory=tmp_path)
    with pytest.raises(ProviderError, match="exit code 1"):
        provider(_req())
