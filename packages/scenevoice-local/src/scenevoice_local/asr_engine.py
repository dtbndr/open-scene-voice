"""Strict-offline faster-whisper ASR engine."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from scenevoice_local.discovery import asr_ready
from scenevoice_local.offline import enforce_offline_env
from scenevoice_local.paths import asr_models_dir
from scenevoice_local.wav_codec import decode_wav_to_16k_mono_float32


def _sanitize_time(value: Any, floor: float) -> float:
    """Return a finite float >= floor, replacing non-finite/invalid values with floor."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return floor
    val = float(value)
    if not math.isfinite(val):
        return floor
    return max(floor, val)


class AsrEngine:
    """Strict-offline faster-whisper ASR engine decoding WAV bytes via stdlib wave + numpy."""

    def __init__(
        self,
        data_dir: Path,
        *,
        model_name: str = "base.en",
        device: str = "cpu",
        compute_type: str = "int8",
    ) -> None:
        self.data_dir = Path(data_dir)
        asr_dir = asr_models_dir(self.data_dir)
        if not asr_ready(self.data_dir):
            raise FileNotFoundError(
                f"ASR model cache not ready under {asr_dir}; run 'scenevoice-local setup' first."
            )

        enforce_offline_env()
        import faster_whisper

        self._model = faster_whisper.WhisperModel(
            model_name,
            device=device,
            compute_type=compute_type,
            download_root=str(asr_dir),
            local_files_only=True,
        )

    def transcribe(self, wav_bytes: bytes) -> dict[str, Any]:
        """Transcribe WAV bytes and return OpenAI-compatible verbose JSON with monotonic timestamps."""
        audio_16k = decode_wav_to_16k_mono_float32(wav_bytes)
        raw_segments, _info = self._model.transcribe(audio_16k, word_timestamps=True)

        segments: list[dict[str, Any]] = []
        all_words: list[dict[str, Any]] = []
        text_parts: list[str] = []
        prev_word_start = 0.0

        for idx, seg in enumerate(raw_segments):
            raw_id = getattr(seg, "id", idx)
            seg_id = raw_id if isinstance(raw_id, int) and not isinstance(raw_id, bool) else idx
            seg_text = str(getattr(seg, "text", "") or "")
            seg_start = _sanitize_time(getattr(seg, "start", 0.0), 0.0)
            seg_end = _sanitize_time(getattr(seg, "end", seg_start), seg_start)

            seg_words: list[dict[str, Any]] = []
            raw_words = getattr(seg, "words", None)
            if raw_words is not None:
                for w in raw_words:
                    word_text = str(getattr(w, "word", "") or "")
                    w_start = _sanitize_time(getattr(w, "start", prev_word_start), prev_word_start)
                    w_end = _sanitize_time(getattr(w, "end", w_start), w_start)
                    prev_word_start = w_start
                    entry = {"word": word_text, "start": w_start, "end": w_end}
                    seg_words.append(entry)
                    all_words.append(dict(entry))

            segments.append(
                {
                    "id": seg_id,
                    "start": seg_start,
                    "end": seg_end,
                    "text": seg_text,
                    "words": seg_words,
                }
            )
            if seg_text.strip():
                text_parts.append(seg_text.strip())

        return {
            "text": " ".join(text_parts),
            "words": all_words,
            "segments": segments,
        }
