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
    if model.model_type == "pocket":
        if model.pocket_files is None:
            raise ValueError(f"pocket model missing pocket_files: {model.id}")
        pf = model.pocket_files
        inner = sherpa_onnx.OfflineTtsPocketModelConfig(
            lm_flow=str(pf.lm_flow),
            lm_main=str(pf.lm_main),
            encoder=str(pf.encoder),
            decoder=str(pf.decoder),
            text_conditioner=str(pf.text_conditioner),
            vocab_json=str(pf.vocab_json),
            token_scores_json=str(pf.token_scores_json),
            voice_embedding_cache_capacity=50,
        )
        model_cfg = sherpa_onnx.OfflineTtsModelConfig(pocket=inner, num_threads=num_threads, debug=False)
    elif model.model_type == "kokoro":
        if model.onnx_path is None or model.tokens_path is None or model.voices_path is None:
            raise ValueError(f"kokoro model missing required paths: {model.id}")
        inner = sherpa_onnx.OfflineTtsKokoroModelConfig(
            model=str(model.onnx_path),
            voices=str(model.voices_path),
            tokens=str(model.tokens_path),
        )
        model_cfg = sherpa_onnx.OfflineTtsModelConfig(kokoro=inner, num_threads=num_threads, debug=False)
    elif model.model_type == "kitten-tts":
        if model.onnx_path is None or model.tokens_path is None or model.voices_path is None:
            raise ValueError(f"kitten-tts model missing required paths: {model.id}")
        inner = sherpa_onnx.OfflineTtsKittenModelConfig(
            model=str(model.onnx_path),
            voices=str(model.voices_path),
            tokens=str(model.tokens_path),
        )
        model_cfg = sherpa_onnx.OfflineTtsModelConfig(kitten=inner, num_threads=num_threads, debug=False)
    elif model.model_type == "vits":
        if model.onnx_path is None or model.tokens_path is None:
            raise ValueError(f"vits model missing required paths: {model.id}")
        inner = sherpa_onnx.OfflineTtsVitsModelConfig(
            model=str(model.onnx_path),
            tokens=str(model.tokens_path),
        )
        model_cfg = sherpa_onnx.OfflineTtsModelConfig(vits=inner, num_threads=num_threads, debug=False)
    else:
        raise ValueError(f"Unsupported TTS model_type: {model.model_type!r}")

    return sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model_cfg))


class TtsEngine:
    """Unified offline sherpa-onnx TTS engine for Kokoro, Kitten-TTS, VITS/Piper, and Pocket."""

    def __init__(
        self,
        model: DiscoveredTtsModel,
        espeak_data_dir: Path | None = None,
        *,
        num_threads: int = 2,
    ) -> None:
        self.model = model
        if model.requires_espeak and espeak_data_dir is None:
            raise ValueError(f"Model {model.id!r} requires espeak_data_dir")
        self.espeak_data_dir = Path(espeak_data_dir) if espeak_data_dir is not None else None
        self.num_threads = num_threads

        import sherpa_onnx

        self._sherpa_onnx = sherpa_onnx
        self._tts = _build_sherpa_tts(sherpa_onnx, model, num_threads)

    def resolve_speaker_id(self, voice: str | None) -> int:
        """Resolve a voice name to an integer speaker id for this model."""
        if voice is None:
            if self.model.default_speaker is None:
                raise ClientInputError(f"Model {self.model.id!r} has no default speaker")
            return self.model.speaker_map[self.model.default_speaker]
        if voice in self.model.speaker_map:
            return self.model.speaker_map[voice]
        if self.model.n_speakers == 1 and voice in ("default", "0"):
            if self.model.default_speaker is not None:
                return self.model.speaker_map.get(self.model.default_speaker, 0)
            return 0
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
        reference_audio: Any = None,
        reference_sample_rate: int | None = None,
        reference_text: str | None = None,
    ) -> bytes:
        """Synthesize text to 16-bit mono PCM WAV bytes."""
        if not isinstance(text, str):
            raise ClientInputError("Text input must be a string")
        stripped = text.strip()
        if not stripped:
            raise ClientInputError("Text input must not be empty")

        validated_speed = _validate_speed(speed)

        if self.model.model_type == "pocket":
            _ = reference_text
            if reference_audio is None or reference_sample_rate is None:
                raise ClientInputError("Pocket TTS requires reference_audio and reference_sample_rate")
            if isinstance(reference_sample_rate, bool) or not isinstance(reference_sample_rate, int) or reference_sample_rate <= 0:
                raise ClientInputError(f"Invalid reference_sample_rate: {reference_sample_rate!r}")
            ref_arr = np.asarray(reference_audio, dtype=np.float32).reshape(-1)
            if ref_arr.size == 0 or not np.all(np.isfinite(ref_arr)):
                raise ClientInputError("reference_audio must be non-empty finite float samples")
            gen_config = self._sherpa_onnx.GenerationConfig()
            gen_config.speed = validated_speed
            gen_config.num_steps = 4
            gen_config.reference_audio = [float(x) for x in ref_arr.tolist()]
            gen_config.reference_sample_rate = reference_sample_rate
            audio = self._tts.generate(stripped, gen_config)
            samples = np.asarray(audio.samples, dtype=np.float32).reshape(-1)
            sample_rate = int(getattr(audio, "sample_rate", self.model.sample_rate) or self.model.sample_rate)
            return encode_wav_pcm16(samples, sample_rate)

        sentences = split_sentences(text)
        if not sentences:
            raise ClientInputError("Text input must not be empty")

        sid = self.resolve_speaker_id(voice)
        if self.espeak_data_dir is None:
            raise ValueError(f"Model {self.model.id!r} requires espeak_data_dir")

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
