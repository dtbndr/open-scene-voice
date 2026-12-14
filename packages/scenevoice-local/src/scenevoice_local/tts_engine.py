"""Strict-offline sherpa-onnx>=2.0 TTS engine using phoneme_codepoints."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from scenevoice_local.discovery import DiscoveredTtsModel
from scenevoice_local.offline import ClientInputError
from scenevoice_local.phonemize import phonemize
from scenevoice_local.wav_codec import encode_wav_pcm16

MIN_SPEED: float = 0.5
MAX_SPEED: float = 2.0
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def split_sentences(text: str) -> list[str]:
    """Split text into non-empty sentence chunks without external NLP dependencies."""
    stripped = text.strip()
    if not stripped:
        return []
    return [part.strip() for part in _SENTENCE_SPLIT_RE.split(stripped) if part.strip()]


def _validate_speed(speed: float) -> float:
    if isinstance(speed, bool) or not isinstance(speed, (int, float)):
        raise ClientInputError(f"Invalid speed {speed!r}: must be a number in [{MIN_SPEED}, {MAX_SPEED}]")
    value = float(speed)
    if not math.isfinite(value) or value < MIN_SPEED or value > MAX_SPEED:
        raise ClientInputError(f"Invalid speed {speed!r}: must be finite and in [{MIN_SPEED}, {MAX_SPEED}]")
    return value


def _build_sherpa_tts(sherpa_onnx: Any, model: DiscoveredTtsModel, num_threads: int) -> Any:
    if model.model_type == "kokoro":
        if model.voices_path is None:
            raise ValueError(f"kokoro model missing voices_path: {model.id}")
        inner = sherpa_onnx.OfflineTtsKokoroModelConfig(
            model=str(model.onnx_path),
            voices=str(model.voices_path),
            tokens=str(model.tokens_path),
        )
        model_cfg = sherpa_onnx.OfflineTtsModelConfig(kokoro=inner, num_threads=num_threads, debug=False)
    elif model.model_type == "kitten-tts":
        if model.voices_path is None:
            raise ValueError(f"kitten-tts model missing voices_path: {model.id}")
        inner = sherpa_onnx.OfflineTtsKittenModelConfig(
            model=str(model.onnx_path),
            voices=str(model.voices_path),
            tokens=str(model.tokens_path),
        )
        model_cfg = sherpa_onnx.OfflineTtsModelConfig(kitten=inner, num_threads=num_threads, debug=False)
    elif model.model_type == "vits":
        inner = sherpa_onnx.OfflineTtsVitsModelConfig(
            model=str(model.onnx_path),
            tokens=str(model.tokens_path),
        )
        model_cfg = sherpa_onnx.OfflineTtsModelConfig(vits=inner, num_threads=num_threads, debug=False)
    else:
        raise ValueError(f"Unsupported TTS model_type: {model.model_type!r}")

    return sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model_cfg))


class TtsEngine:
    """Unified offline sherpa-onnx TTS engine for Kokoro, Kitten-TTS, and VITS/Piper."""

    def __init__(
        self,
        model: DiscoveredTtsModel,
        espeak_data_dir: Path,
        *,
        num_threads: int = 2,
    ) -> None:
        self.model = model
        self.espeak_data_dir = Path(espeak_data_dir)
        self.num_threads = num_threads

        import sherpa_onnx

        self._sherpa_onnx = sherpa_onnx
        self._tts = _build_sherpa_tts(sherpa_onnx, model, num_threads)

    def resolve_speaker_id(self, voice: str | None) -> int:
        """Resolve a voice name to an integer speaker id for this model."""
        if voice is None:
            return self.model.speaker_map[self.model.default_speaker]
        if voice in self.model.speaker_map:
            return self.model.speaker_map[voice]
        if self.model.n_speakers == 1 and voice in ("default", "0"):
            return self.model.speaker_map.get(self.model.default_speaker, 0)
        raise ClientInputError(f"Unknown voice {voice!r} for model {self.model.id!r}")

    def _generate_batch(
        self,
        codepoint_batches: list[list[int]],
        *,
        sid: int,
        speed: float,
    ) -> tuple[np.ndarray, int]:
        gen_config = self._sherpa_onnx.GenerationConfig()
        gen_config.sid = sid
        gen_config.speed = speed
        gen_config.phoneme_codepoints = codepoint_batches
        audio = self._tts.generate("", gen_config)
        samples = np.asarray(audio.samples, dtype=np.float32).reshape(-1)
        sample_rate = int(getattr(audio, "sample_rate", self.model.sample_rate) or self.model.sample_rate)
        return samples, sample_rate

    def synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        speed: float = 1.0,
    ) -> bytes:
        """Synthesize text to 16-bit mono PCM WAV bytes."""
        if not isinstance(text, str):
            raise ClientInputError("Text input must be a string")
        sentences = split_sentences(text)
        if not sentences:
            raise ClientInputError("Text input must not be empty")

        sid = self.resolve_speaker_id(voice)
        validated_speed = _validate_speed(speed)

        ipa_sentences = phonemize(sentences, self.model.language, espeak_data_dir=self.espeak_data_dir)
        codepoint_batches = [[ord(ch) for ch in cleaned] for ipa in ipa_sentences if (cleaned := ipa.strip())]
        if not codepoint_batches:
            raise ClientInputError("Input text produced no speakable phonemes")

        if self.model.per_sentence:
            chunks: list[np.ndarray] = []
            sample_rate = self.model.sample_rate
            for batch in codepoint_batches:
                chunk, sample_rate = self._generate_batch([batch], sid=sid, speed=validated_speed)
                chunks.append(chunk)
            samples = np.concatenate(chunks)
        else:
            samples, sample_rate = self._generate_batch(codepoint_batches, sid=sid, speed=validated_speed)

        return encode_wav_pcm16(samples, sample_rate)
