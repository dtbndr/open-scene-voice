"""Offline P0 tests for wav_codec decoding and strict-offline AsrEngine."""

from __future__ import annotations

import importlib.abc
import io
import math
import os
import struct
import sys
import types
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from scenevoice.align.parse_transcription import parse_transcription
from scenevoice_local.asr_engine import AsrEngine
from scenevoice_local.discovery import ASR_MARKER_FILES, ASR_REPO_DIR_NAME
from scenevoice_local.offline import ClientInputError
from scenevoice_local.paths import asr_models_dir
from scenevoice_local.wav_codec import decode_wav_to_16k_mono_float32


def _make_asr_cache(data_dir: Path) -> Path:
    snapshot = asr_models_dir(data_dir) / ASR_REPO_DIR_NAME / "snapshots" / "rev123"
    snapshot.mkdir(parents=True, exist_ok=True)
    for marker in ASR_MARKER_FILES:
        (snapshot / marker).write_bytes(b"ok")
    return asr_models_dir(data_dir)


def _make_wav(
    samples: np.ndarray,
    *,
    sample_rate: int = 16000,
    nchannels: int = 1,
    sampwidth: int = 2,
) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(nchannels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def _make_crafted_wav_header(*, nchannels: int, sampwidth: int, framerate: int, nframes: int) -> bytes:
    data_size = nframes * nchannels * sampwidth
    riff_size = 36 + min(data_size, 0xFFFFFFFF - 36)
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        riff_size,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        nchannels,
        framerate,
        framerate * nchannels * sampwidth,
        nchannels * sampwidth,
        sampwidth * 8,
        b"data",
        min(data_size, 0xFFFFFFFF),
    )


def test_asr_engine_sets_offline_env_before_import_and_passes_local_files_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0 (strict offline serving): AsrEngine sets HF_HUB_OFFLINE=1 and TRANSFORMERS_OFFLINE=1 before importing faster_whisper and passes local_files_only=True."""
    data_dir = tmp_path / "data"
    asr_dir = _make_asr_cache(data_dir)
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    monkeypatch.delitem(sys.modules, "faster_whisper", raising=False)

    observed_at_import: dict[str, str | None] = {}
    whisper_inits: list[dict[str, Any]] = []

    class FakeWhisperModel:
        def __init__(self, model_size_or_path: str, **kwargs: Any) -> None:
            whisper_inits.append({"model": model_size_or_path, **kwargs})

    class _ImportObserver(importlib.abc.MetaPathFinder, importlib.abc.Loader):
        def find_spec(self, fullname: str, path: Any, target: Any = None) -> Any:
            if fullname == "faster_whisper":
                return importlib.machinery.ModuleSpec(fullname, self)
            return None

        def create_module(self, spec: Any) -> types.ModuleType:
            return types.ModuleType(spec.name)

        def exec_module(self, module: types.ModuleType) -> None:
            observed_at_import["HF_HUB_OFFLINE"] = os.environ.get("HF_HUB_OFFLINE")
            observed_at_import["TRANSFORMERS_OFFLINE"] = os.environ.get("TRANSFORMERS_OFFLINE")
            module.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]

    observer = _ImportObserver()
    monkeypatch.setattr(sys, "meta_path", [observer, *sys.meta_path])

    AsrEngine(data_dir)

    assert observed_at_import == {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    assert whisper_inits == [
        {
            "model": "base.en",
            "device": "cpu",
            "compute_type": "int8",
            "download_root": str(asr_dir),
            "local_files_only": True,
        }
    ]


def test_asr_engine_fails_clearly_when_asr_cache_missing(tmp_path: Path) -> None:
    """P0: AsrEngine raises FileNotFoundError when the offline ASR cache snapshot is missing."""
    with pytest.raises(FileNotFoundError):
        AsrEngine(tmp_path / "missing-data")


def test_decode_wav_mono_and_stereo_resamples_to_16k_without_av(monkeypatch: pytest.MonkeyPatch) -> None:
    """P0: decode_wav_to_16k_mono_float32 decodes mono/stereo PCM16, resamples to 16 kHz float32, without importing av."""
    monkeypatch.delitem(sys.modules, "av", raising=False)

    # 24 kHz mono ramp -> 16 kHz (240 frames -> 160 frames)
    mono_pcm = np.linspace(-16384, 16384, num=240, dtype=np.int16)
    mono_out = decode_wav_to_16k_mono_float32(_make_wav(mono_pcm, sample_rate=24000, nchannels=1))
    assert mono_out.dtype == np.float32
    assert mono_out.ndim == 1
    assert mono_out.shape == (160,)
    assert np.all(np.isfinite(mono_out))

    # 16 kHz stereo: left = +16384 (+0.5), right = -8192 (-0.25) -> mono avg = +0.125
    stereo_pcm = np.array([16384, -8192, 16384, -8192], dtype="<i2")
    stereo_out = decode_wav_to_16k_mono_float32(_make_wav(stereo_pcm, sample_rate=16000, nchannels=2))
    assert stereo_out.dtype == np.float32
    assert np.allclose(stereo_out, [0.125, 0.125], atol=1e-4)
    assert "av" not in sys.modules


@pytest.mark.parametrize(
    "bad_wav",
    [
        b"",
        b"not a wav",
        _make_crafted_wav_header(nchannels=3, sampwidth=2, framerate=16000, nframes=160),
        _make_crafted_wav_header(nchannels=1, sampwidth=1, framerate=16000, nframes=160),
        _make_crafted_wav_header(nchannels=1, sampwidth=2, framerate=7999, nframes=160),
        _make_crafted_wav_header(nchannels=1, sampwidth=2, framerate=192001, nframes=160),
        _make_crafted_wav_header(nchannels=1, sampwidth=2, framerate=24000, nframes=43_200_001),
    ],
)
def test_decode_wav_validates_header_bounds_before_readframes(
    bad_wav: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: decode_wav_to_16k_mono_float32 rejects invalid/unbounded WAV headers BEFORE calling readframes."""
    readframes_called = False
    orig_readframes = wave.Wave_read.readframes

    def spy_readframes(self: wave.Wave_read, nframes: int) -> bytes:
        nonlocal readframes_called
        readframes_called = True
        return orig_readframes(self, nframes)

    monkeypatch.setattr(wave.Wave_read, "readframes", spy_readframes)

    with pytest.raises(ClientInputError):
        decode_wav_to_16k_mono_float32(bad_wav)

    assert readframes_called is False


def test_asr_engine_transcribe_passes_16k_audio_and_normalizes_timestamps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: AsrEngine.transcribe passes 16 kHz float32 audio to model.transcribe and emits finite monotonic timestamps accepted by parse_transcription."""
    data_dir = tmp_path / "data"
    _make_asr_cache(data_dir)
    transcribe_calls: list[dict[str, Any]] = []

    class FakeWhisperModel:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def transcribe(self, audio: np.ndarray, *, word_timestamps: bool = False) -> tuple[list[Any], Any]:
            transcribe_calls.append({"audio": audio, "word_timestamps": word_timestamps})
            segments = [
                SimpleNamespace(
                    id=0,
                    start=-0.5,
                    end=1.2,
                    text="Hello world",
                    words=[
                        SimpleNamespace(word="Hello", start=-0.2, end=0.4),
                        SimpleNamespace(word="world", start=0.2, end=0.1),  # non-monotonic? wait: 0.2 > 0.0
                        SimpleNamespace(word="back", start=0.1, end=0.5),  # out-of-order < 0.2
                        SimpleNamespace(word="nanword", start=math.nan, end=math.inf),
                    ],
                ),
                SimpleNamespace(
                    id=1,
                    start=math.nan,
                    end=math.inf,
                    text="silent",
                    words=None,
                ),
            ]
            return segments, SimpleNamespace(language="en")

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)

    engine = AsrEngine(data_dir)
    wav_bytes = _make_wav(np.zeros(240, dtype="<i2"), sample_rate=24000, nchannels=1)
    result = engine.transcribe(wav_bytes)

    assert len(transcribe_calls) == 1
    assert transcribe_calls[0]["word_timestamps"] is True
    assert isinstance(transcribe_calls[0]["audio"], np.ndarray)
    assert transcribe_calls[0]["audio"].dtype == np.float32
    assert transcribe_calls[0]["audio"].shape == (160,)

    assert result["text"] == "Hello world silent"
    assert len(result["segments"]) == 2
    assert result["segments"][1]["words"] == []

    starts = [w["start"] for w in result["words"]]
    assert starts == [0.0, 0.2, 0.2, 0.2]
    assert all(math.isfinite(w["start"]) and math.isfinite(w["end"]) and w["end"] >= w["start"] for w in result["words"])
    assert [w["start"] for w in result["segments"][0]["words"]] == starts

    import json

    parsed = parse_transcription(json.dumps(result).encode("utf-8"), allow_segment_words=True)
    assert isinstance(parsed, list)
    assert [tok for tok, _ in parsed] == ["hello", "world", "back", "nanword"]
