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
MIN_REF_WAV_SECONDS: float = 1.5
MAX_REF_WAV_SECONDS: float = 30.0
MIN_REF_WAV_PEAK: float = 1e-4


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


def decode_reference_wav_float32(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    """Decode in-memory 8/16/24/32-bit PCM WAV bytes to mono float32 samples and sample rate."""
    if not isinstance(wav_bytes, (bytes, bytearray)):
        raise ClientInputError("Reference audio must be raw WAV bytes")
    if not wav_bytes:
        raise ClientInputError("Reference audio is empty")

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()

            if nchannels not in (1, 2):
                raise ClientInputError(f"Unsupported reference WAV channel count: {nchannels} (expected 1 or 2)")
            if sampwidth not in (1, 2, 3, 4):
                raise ClientInputError(
                    f"Unsupported reference WAV sample width: {sampwidth} bytes (expected 1, 2, 3, or 4)"
                )
            if framerate < MIN_WAV_SAMPLE_RATE or framerate > MAX_WAV_SAMPLE_RATE:
                raise ClientInputError(
                    f"Unsupported reference WAV sample rate: {framerate} Hz "
                    f"(expected {MIN_WAV_SAMPLE_RATE}..{MAX_WAV_SAMPLE_RATE})"
                )
            if nframes <= 0:
                raise ClientInputError("Reference WAV audio contains zero frames")
            if nframes * 2 < 3 * framerate or nframes > 30 * framerate:
                duration_s = nframes / framerate
                raise ClientInputError(
                    f"Reference WAV duration {duration_s:.2f}s out of bounds "
                    f"(expected {MIN_REF_WAV_SECONDS}..{MAX_REF_WAV_SECONDS}s)"
                )

            raw = wf.readframes(nframes)
    except ClientInputError:
        raise
    except (wave.Error, EOFError, OSError) as exc:
        raise ClientInputError(f"Invalid or corrupt reference WAV audio: {exc}") from exc

    frame_bytes = sampwidth * nchannels
    expected_bytes = nframes * frame_bytes
    if len(raw) < frame_bytes or len(raw) % frame_bytes != 0 or len(raw) != expected_bytes:
        raise ClientInputError("Reference WAV audio payload is truncated or misaligned")

    if sampwidth == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sampwidth == 3:
        raw_u8 = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        pcm24 = (
            raw_u8[:, 0].astype(np.int32)
            | (raw_u8[:, 1].astype(np.int32) << 8)
            | (raw_u8[:, 2].astype(np.int8).astype(np.int32) << 16)
        )
        samples = (pcm24.astype(np.float64) / 8388608.0).astype(np.float32)
    else:
        samples = (np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0).astype(np.float32)

    if nchannels == 2:
        mono = samples.reshape(-1, 2).mean(axis=1, dtype=np.float32)
    else:
        mono = samples.astype(np.float32, copy=False)

    if not np.all(np.isfinite(mono)):
        raise ClientInputError("Reference WAV audio contains non-finite samples")
    if float(np.max(np.abs(mono))) < MIN_REF_WAV_PEAK:
        raise ClientInputError("Reference WAV audio is silent or below minimum amplitude")

    return mono, framerate
