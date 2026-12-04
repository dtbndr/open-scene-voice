"""In-process WAV conversion tests (WS60 slice C1)."""

import io
import math
import struct
import wave

import numpy as np
import pytest
from scipy.io import wavfile

from scenevoice.tools.audio import CEILING, wav_to_16k_mono, wav_to_24k_mono_ceiling


def _make_wav(samples: np.ndarray, rate: int) -> bytes:
    buf = io.BytesIO()
    wavfile.write(buf, rate, samples)
    return buf.getvalue()


def _read_pcm16(wav: bytes) -> tuple[int, int, int, np.ndarray]:
    with wave.open(io.BytesIO(wav), "rb") as reader:
        channels = reader.getnchannels()
        width = reader.getsampwidth()
        rate = reader.getframerate()
        raw = reader.readframes(reader.getnframes())
    samples = np.frombuffer(raw, dtype="<i2")
    return rate, channels, width, samples


def test_p1_wav_to_16k_mono_resamples_24k_stereo_to_16k_mono_16bit():
    # P1: whisper-cli requires 16 kHz mono 16-bit WAV.
    t = np.arange(24000, dtype=np.float32) / 24000.0
    mono = 0.5 * np.sin(2 * math.pi * 440.0 * t)
    stereo_int16 = np.rint(np.column_stack([mono, mono]) * 32767).astype("<i2")
    out = wav_to_16k_mono(_make_wav(stereo_int16, 24000))
    rate, channels, width, samples = _read_pcm16(out)
    assert (rate, channels, width) == (16000, 1, 2)
    assert abs(len(samples) - 16000) <= 2


def test_p1_wav_to_24k_mono_ceiling_resamples_22050_and_clamps_to_minus_1_dbfs():
    # P1: every local WAV SceneVoice writes is 24 kHz mono 16-bit with peak at or under -1 dBFS.
    t = np.arange(22050, dtype=np.float32) / 22050.0
    loud = np.rint(np.sin(2 * math.pi * 440.0 * t) * 32767).astype("<i2")
    out = wav_to_24k_mono_ceiling(_make_wav(loud, 22050))
    rate, channels, width, samples = _read_pcm16(out)
    assert (rate, channels, width) == (24000, 1, 2)
    assert abs(len(samples) - 24000) <= 2
    peak = float(np.max(np.abs(samples))) / 32767.0
    assert peak <= CEILING + 1e-4
    assert peak >= CEILING * 0.98


def test_p1_wav_to_24k_mono_ceiling_accepts_float32_wav():
    # P1: float32 WAV inputs (e.g. from local engines) decode without clipping or error.
    t = np.arange(24000, dtype=np.float32) / 24000.0
    f32 = (0.25 * np.sin(2 * math.pi * 440.0 * t)).astype(np.float32)
    out = wav_to_24k_mono_ceiling(_make_wav(f32, 24000))
    rate, channels, width, samples = _read_pcm16(out)
    assert (rate, channels, width) == (24000, 1, 2)
    peak = float(np.max(np.abs(samples))) / 32767.0
    assert 0.20 <= peak <= 0.30


@pytest.mark.parametrize(
    "bad_wav",
    [
        b"",
        b"not a wav file",
        # Truncated RIFF/WAV header (triggers struct.error in scipy.io.wavfile.read)
        b"RIFF\x24\x00\x00\x00WAVEfmt ",
        # Valid 44-byte WAV header with 0 data bytes
        struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36, b"WAVE", b"fmt ", 16, 1, 1, 24000, 48000, 2, 16, b"data", 0),
    ],
)
def test_p1_audio_conversion_refuses_empty_or_corrupt_wav(bad_wav: bytes):
    # P1: empty or corrupt audio is refused rather than writing silent or broken output.
    with pytest.raises(ValueError):
        wav_to_16k_mono(bad_wav)
    with pytest.raises(ValueError):
        wav_to_24k_mono_ceiling(bad_wav)
