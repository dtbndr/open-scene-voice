"""Reference WAV input validation and 24 kHz mono -1 dBFS ceiling normalization."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import struct
import warnings
import wave
from dataclasses import dataclass
from pathlib import Path

from scenevoice.tools.audio import wav_to_24k_mono_ceiling
from scenevoice.voices.paths import require_regular_file
from scenevoice.voices.schema import VoiceAudioError, VoiceLibraryError

MAX_WAV_BYTES = 25 * 1024 * 1024  # 25 MiB
MIN_SAMPLE_RATE = 8000
MAX_SAMPLE_RATE = 192000
MIN_CHANNELS = 1
MAX_CHANNELS = 2
MIN_DURATION_S = 1.5
MAX_DURATION_S = 30.0
MIN_PEAK = 1e-4
TARGET_SAMPLE_RATE = 24000


@dataclass(frozen=True)
class NormalizedWav:
    """Validated and normalized 24 kHz mono 16-bit PCM WAV output."""

    wav_bytes: bytes
    duration_s: float
    sha256: str


def read_wav_file_bytes(
    path: Path | str,
    *,
    label: str = "input WAV",
    error_cls: type[VoiceLibraryError] = VoiceAudioError,
) -> bytes:
    """Safely read a regular, non-symlink WAV file (<= 25 MiB, non-empty) using O_NOFOLLOW."""
    wav_path = Path(path)
    st = require_regular_file(wav_path, label=label, error_cls=error_cls)
    if st.st_size == 0:
        raise error_cls(f"{label} is empty: {wav_path}")
    if st.st_size > MAX_WAV_BYTES:
        raise error_cls(
            f"{label} exceeds {MAX_WAV_BYTES} byte limit ({st.st_size} bytes): {wav_path}"
        )

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(wav_path, flags)
    except OSError as exc:
        raise error_cls(f"could not open {label} {wav_path}: {exc}") from exc
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise error_cls(f"{label} must be a regular file: {wav_path}")
        if fst.st_size > MAX_WAV_BYTES:
            raise error_cls(
                f"{label} exceeds {MAX_WAV_BYTES} byte limit ({fst.st_size} bytes): {wav_path}"
            )
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_WAV_BYTES + 1)
    except OSError as exc:
        raise error_cls(f"could not read {label} {wav_path}: {exc}") from exc
    finally:
        if fd >= 0:
            os.close(fd)

    if not raw:
        raise error_cls(f"{label} is empty: {wav_path}")
    if len(raw) > MAX_WAV_BYTES:
        raise error_cls(f"{label} exceeds {MAX_WAV_BYTES} byte limit: {wav_path}")
    return raw


def normalize_wav_file(path: Path | str) -> NormalizedWav:
    """Validate a regular, non-symlink WAV file (<= 25 MiB) and normalize it."""
    raw = read_wav_file_bytes(path, label="input WAV", error_cls=VoiceAudioError)
    return normalize_wav_bytes(raw)


def verify_normalized_wav_bytes(raw: bytes) -> NormalizedWav:
    """Verify already-normalized 24 kHz mono 16-bit PCM WAV bytes without re-quantizing."""
    import numpy as np

    if not raw:
        raise VoiceAudioError("WAV input is empty")
    if len(raw) > MAX_WAV_BYTES:
        raise VoiceAudioError(f"WAV input exceeds {MAX_WAV_BYTES} byte limit ({len(raw)} bytes)")
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise VoiceAudioError("input is not a RIFF/WAVE file")

    try:
        with wave.open(io.BytesIO(raw), "rb") as reader:
            if reader.getcomptype() != "NONE":
                raise VoiceAudioError(f"unsupported WAV compression type: {reader.getcomptype()!r}")
            out_rate = reader.getframerate()
            out_channels = reader.getnchannels()
            out_width = reader.getsampwidth()
            out_frames = reader.getnframes()
            if (out_rate, out_channels, out_width) != (TARGET_SAMPLE_RATE, 1, 2):
                raise VoiceAudioError(
                    f"unexpected normalized WAV format: rate={out_rate}, channels={out_channels}, width={out_width}"
                )
            # Check duration bounds BEFORE readframes() to prevent inflated-nframes allocation.
            out_duration_s = out_frames / float(TARGET_SAMPLE_RATE)
            if out_duration_s < MIN_DURATION_S or out_duration_s > MAX_DURATION_S:
                raise VoiceAudioError(
                    f"normalized WAV duration {out_duration_s:.3f}s out of allowed range {MIN_DURATION_S}..{MAX_DURATION_S}s"
                )
            pcm_bytes = reader.readframes(out_frames)
    except (wave.Error, EOFError, OSError, struct.error) as exc:
        raise VoiceAudioError(f"normalized WAV verification failed: {exc}") from exc

    if len(pcm_bytes) != out_frames * out_width:
        raise VoiceAudioError(
            f"normalized WAV is truncated: expected {out_frames * out_width} PCM bytes, got {len(pcm_bytes)}"
        )

    pcm = np.frombuffer(pcm_bytes, dtype="<i2")
    out_peak = float(np.max(np.abs(pcm.astype(np.int32)))) / 32768.0 if pcm.size else 0.0
    if out_peak < MIN_PEAK:
        raise VoiceAudioError(
            f"normalized 16-bit PCM WAV is too quiet after quantization (peak {out_peak:.6g} < {MIN_PEAK})"
        )

    return NormalizedWav(
        wav_bytes=raw,
        duration_s=round(out_duration_s, 3),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def normalize_wav_bytes(raw: bytes) -> NormalizedWav:
    """Validate raw WAV bytes and normalize to 24 kHz mono 16-bit PCM with -1 dBFS ceiling."""
    import numpy as np
    from scipy.io import wavfile

    if not raw:
        raise VoiceAudioError("WAV input is empty")
    if len(raw) > MAX_WAV_BYTES:
        raise VoiceAudioError(f"WAV input exceeds {MAX_WAV_BYTES} byte limit ({len(raw)} bytes)")
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise VoiceAudioError("input is not a RIFF/WAVE file")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", wavfile.WavFileWarning)
            rate, data = wavfile.read(io.BytesIO(raw))
    except (ValueError, EOFError, OSError, struct.error) as exc:
        raise VoiceAudioError(f"WAV input is unreadable: {exc}") from exc

    if rate < MIN_SAMPLE_RATE or rate > MAX_SAMPLE_RATE:
        raise VoiceAudioError(
            f"WAV sample rate {rate} Hz out of allowed range {MIN_SAMPLE_RATE}..{MAX_SAMPLE_RATE} Hz"
        )

    if data.ndim == 1:
        channels = 1
        n_frames = int(data.shape[0])
    elif data.ndim == 2:
        channels = int(data.shape[1])
        n_frames = int(data.shape[0])
    else:
        raise VoiceAudioError(f"unsupported WAV channel layout: {data.ndim}D")

    if channels < MIN_CHANNELS or channels > MAX_CHANNELS:
        raise VoiceAudioError(
            f"WAV channel count {channels} out of allowed range {MIN_CHANNELS}..{MAX_CHANNELS}"
        )
    if n_frames <= 0:
        raise VoiceAudioError("WAV input has no audio frames")

    raw_duration_s = n_frames / float(rate)
    if raw_duration_s < MIN_DURATION_S or raw_duration_s > MAX_DURATION_S:
        raise VoiceAudioError(
            f"WAV duration {raw_duration_s:.3f}s out of allowed range {MIN_DURATION_S}..{MAX_DURATION_S}s"
        )

    if data.dtype == np.uint8:
        samples = (data.astype(np.float32) - np.float32(128.0)) / np.float32(128.0)
    elif data.dtype == np.int16:
        samples = data.astype(np.float32) / np.float32(32768.0)
    elif data.dtype == np.int32:
        samples = data.astype(np.float32) / np.float32(2147483648.0)
    elif data.dtype in (np.float32, np.float64):
        if not bool(np.all(np.isfinite(data))):
            raise VoiceAudioError("WAV input contains non-finite (NaN or Inf) samples")
        samples = data.astype(np.float32)
    else:
        raise VoiceAudioError(f"unsupported WAV sample format: {data.dtype}")

    if not bool(np.all(np.isfinite(samples))):
        raise VoiceAudioError("WAV input contains non-finite samples")

    raw_peak = float(np.max(np.abs(samples)))
    if raw_peak < MIN_PEAK:
        raise VoiceAudioError(
            f"WAV input is too quiet (peak {raw_peak:.6g} < {MIN_PEAK})"
        )

    try:
        normalized = wav_to_24k_mono_ceiling(raw)
    except ValueError as exc:
        raise VoiceAudioError(f"WAV normalization failed: {exc}") from exc

    return verify_normalized_wav_bytes(normalized)
