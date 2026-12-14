"""Standalone stdlib-wave + numpy PCM WAV encoder and 16 kHz ASR decoder."""

from __future__ import annotations

import io
import wave
from collections.abc import Sequence

import numpy as np

from scenevoice_local.offline import ClientInputError

MIN_WAV_SAMPLE_RATE: int = 8000
MAX_WAV_SAMPLE_RATE: int = 192000
MAX_WAV_24K_EQUIV_FRAMES: int = 43_200_000  # 30 minutes at 24 kHz (1800 s)
ASR_SAMPLE_RATE: int = 16000


def encode_wav_pcm16(samples: np.ndarray | Sequence[float], sample_rate: int) -> bytes:
    """Encode float samples to 16-bit mono PCM WAV bytes, rejecting NaN/Inf before clamping."""
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise ValueError(f"sample_rate must be a positive integer, got {sample_rate!r}")

    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        raise ValueError("Cannot encode empty audio samples")
    if not np.all(np.isfinite(arr)):
        raise ValueError("Audio samples contain non-finite values (NaN or Inf)")

    clipped = np.clip(arr, -1.0, 1.0)
    pcm = np.rint(clipped * 32767.0).astype("<i2")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def decode_wav_to_16k_mono_float32(wav_bytes: bytes) -> np.ndarray:
    """Decode 16-bit PCM WAV bytes to a 16 kHz mono float32 ndarray without PyAV."""
    if not wav_bytes:
        raise ClientInputError("Audio input is empty")

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()

            if nchannels not in (1, 2):
                raise ClientInputError(f"Unsupported WAV channel count: {nchannels} (expected 1 or 2)")
            if sampwidth != 2:
                raise ClientInputError(f"Unsupported WAV sample width: {sampwidth} bytes (expected 16-bit PCM)")
            if framerate < MIN_WAV_SAMPLE_RATE or framerate > MAX_WAV_SAMPLE_RATE:
                raise ClientInputError(
                    f"Unsupported WAV sample rate: {framerate} Hz (expected {MIN_WAV_SAMPLE_RATE}..{MAX_WAV_SAMPLE_RATE})"
                )
            if nframes <= 0:
                raise ClientInputError("WAV audio contains zero frames")
            if nframes * 24_000 > MAX_WAV_24K_EQUIV_FRAMES * framerate:
                raise ClientInputError("WAV audio exceeds maximum allowed duration (30 minutes)")

            raw = wf.readframes(nframes)
    except ClientInputError:
        raise
    except (wave.Error, EOFError, OSError) as exc:
        raise ClientInputError(f"Invalid or corrupt WAV audio: {exc}") from exc

    frame_bytes = 2 * nchannels
    if len(raw) < frame_bytes or len(raw) % frame_bytes != 0:
        raise ClientInputError("WAV audio payload is truncated or misaligned")

    pcm = np.frombuffer(raw, dtype="<i2")
    if nchannels == 2:
        mono = pcm.reshape(-1, 2).astype(np.float32).mean(axis=1) / 32768.0
    else:
        mono = pcm.astype(np.float32) / 32768.0

    if framerate == ASR_SAMPLE_RATE:
        return mono

    out_len = max(1, int(round(mono.size * ASR_SAMPLE_RATE / framerate)))
    x_old = np.arange(mono.size, dtype=np.float64)
    x_new = np.arange(out_len, dtype=np.float64) * (framerate / ASR_SAMPLE_RATE)
    return np.interp(x_new, x_old, mono).astype(np.float32)
