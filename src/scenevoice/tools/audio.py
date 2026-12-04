"""In-process WAV decoding, resampling, and -1 dBFS ceiling using numpy and scipy."""

import io
import math
import struct
import warnings

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly

_WHISPER_RATE = 16000
_LOCAL_RATE = 24000
# -1 dBFS as a linear peak: a scene peaking above it is scaled down to it, one at or under it is untouched.
CEILING = 10 ** (-1 / 20)


def _decode_mono_float32(wav: bytes) -> tuple[int, np.ndarray]:
    """Decode WAV bytes into (sample_rate, mono float32 samples in [-1, 1])."""
    if not wav:
        raise ValueError("audio is empty")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", wavfile.WavFileWarning)
            rate, data = wavfile.read(io.BytesIO(wav))
    except (ValueError, EOFError, OSError, struct.error) as exc:
        raise ValueError(f"audio is unreadable: {exc}") from exc
    if rate <= 0 or data.size == 0:
        raise ValueError("audio has no samples")
    if data.dtype == np.uint8:
        samples = (data.astype(np.float32) - np.float32(128.0)) / np.float32(128.0)
    elif data.dtype == np.int16:
        samples = data.astype(np.float32) / np.float32(32768.0)
    elif data.dtype == np.int32:
        samples = data.astype(np.float32) / np.float32(2147483648.0)
    elif data.dtype in (np.float32, np.float64):
        samples = data.astype(np.float32)
    else:
        raise ValueError(f"unsupported WAV sample format: {data.dtype}")
    if samples.ndim == 2:
        samples = np.mean(samples, axis=1, dtype=np.float32)
    elif samples.ndim != 1:
        raise ValueError(f"unsupported WAV channel layout: {samples.ndim}D")
    return int(rate), samples


def _resample(samples: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    if source_rate == target_rate:
        return samples
    divisor = math.gcd(target_rate, source_rate)
    return resample_poly(samples, target_rate // divisor, source_rate // divisor).astype(np.float32)


def wav_to_16k_mono(wav: bytes) -> bytes:
    """Decode WAV bytes, mix to mono, resample to 16 kHz, and return 16-bit PCM WAV bytes."""
    from scenevoice.synth.pcm_to_wav import pcm_to_wav

    rate, samples = _decode_mono_float32(wav)
    resampled = _resample(samples, rate, _WHISPER_RATE)
    pcm = np.rint(np.clip(resampled, -1.0, 1.0) * 32767).astype("<i2")
    return pcm_to_wav(pcm.tobytes(), sample_rate=_WHISPER_RATE)


def wav_to_24k_mono_ceiling(wav: bytes) -> bytes:
    """Decode WAV bytes, mix to mono, resample to 24 kHz, apply -1 dBFS ceiling, return 16-bit PCM WAV."""
    from scenevoice.synth.pcm_to_wav import pcm_to_wav

    rate, samples = _decode_mono_float32(wav)
    resampled = _resample(samples, rate, _LOCAL_RATE)
    data = np.asarray(resampled, dtype=np.float32).reshape(-1)
    peak = float(np.max(np.abs(data))) if data.size else 0.0
    if peak > CEILING:
        data = data * np.float32(CEILING / peak)
    pcm = np.rint(np.clip(data, -1.0, 1.0) * 32767).astype("<i2")
    return pcm_to_wav(pcm.tobytes())
