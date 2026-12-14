"""Offline P0 tests for phonemize, wav_codec encoding, and TtsEngine."""

from __future__ import annotations

import io
import math
import sys
import threading
import time
import types
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from scenevoice_local.discovery import DiscoveredTtsModel
from scenevoice_local.offline import ClientInputError
from scenevoice_local.phonemize import phonemize
from scenevoice_local.tts_engine import TtsEngine
from scenevoice_local.wav_codec import encode_wav_pcm16


def _make_model(
    tmp_path: Path,
    *,
    model_type: str = "kokoro",
    per_sentence: bool = False,
    max_token_len: int | None = None,
    n_speakers: int = 2,
    speakers: list[str] | None = None,
    speaker_map: dict[str, int] | None = None,
    sample_rate: int = 24000,
) -> DiscoveredTtsModel:
    model_dir = tmp_path / f"model-{model_type}"
    model_dir.mkdir(parents=True, exist_ok=True)
    onnx_path = model_dir / "model.onnx"
    tokens_path = model_dir / "tokens.txt"
    voices_path = model_dir / "voices.bin" if model_type in {"kokoro", "kitten-tts"} else None
    spks = speakers if speakers is not None else (["af_heart", "am_adam"] if n_speakers > 1 else ["default"])
    smap = speaker_map if speaker_map is not None else (
        {"af_heart": 0, "am_adam": 1} if n_speakers > 1 else {"default": 0, "0": 0}
    )
    return DiscoveredTtsModel(
        id=model_dir.name,
        pack=None,
        model_dir=model_dir,
        onnx_path=onnx_path,
        tokens_path=tokens_path,
        voices_path=voices_path,
        model_type=model_type,
        language="en-us",
        display_language="English",
        sample_rate=sample_rate,
        n_speakers=n_speakers,
        speakers=spks,
        speaker_map=smap,
        default_speaker=spks[0],
        max_token_len=max_token_len,
        per_sentence=per_sentence,
        metadata={"model_type": model_type, "sample_rate": str(sample_rate)},
    )


def _install_fake_sherpa(monkeypatch: pytest.MonkeyPatch, sample_rate: int = 24000) -> dict[str, Any]:
    recorded: dict[str, Any] = {
        "kokoro_cfg": None,
        "kitten_cfg": None,
        "vits_cfg": None,
        "model_cfg": None,
        "tts_cfg": None,
        "generate_calls": [],
    }

    class _Cfg:
        def __init__(self, kind: str, **kwargs: Any) -> None:
            self.kind = kind
            self.kwargs = kwargs

    class OfflineTtsKokoroModelConfig(_Cfg):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__("kokoro", **kwargs)
            recorded["kokoro_cfg"] = kwargs

    class OfflineTtsKittenModelConfig(_Cfg):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__("kitten-tts", **kwargs)
            recorded["kitten_cfg"] = kwargs

    class OfflineTtsVitsModelConfig(_Cfg):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__("vits", **kwargs)
            recorded["vits_cfg"] = kwargs

    class OfflineTtsModelConfig(_Cfg):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__("model", **kwargs)
            recorded["model_cfg"] = kwargs

    class OfflineTtsConfig(_Cfg):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__("tts", **kwargs)
            recorded["tts_cfg"] = kwargs

    class GenerationConfig:
        def __init__(self) -> None:
            self.sid: int = 0
            self.speed: float = 1.0
            self.phoneme_codepoints: list[list[int]] = []

    class FakeAudio:
        def __init__(self, samples: list[float], sr: int) -> None:
            self.samples = samples
            self.sample_rate = sr

    class OfflineTts:
        def __init__(self, config: Any) -> None:
            self.config = config
            recorded["offline_tts_init"] = config

        def generate(self, text: str, gen_config: GenerationConfig) -> FakeAudio:
            recorded["generate_calls"].append(
                {
                    "text": text,
                    "sid": gen_config.sid,
                    "speed": gen_config.speed,
                    "phoneme_codepoints": [list(batch) for batch in gen_config.phoneme_codepoints],
                }
            )
            call_idx = len(recorded["generate_calls"])
            samples = [0.25 * call_idx, -0.25 * call_idx]
            return FakeAudio(samples, sample_rate)

    mod = types.ModuleType("sherpa_onnx")
    mod.OfflineTtsKokoroModelConfig = OfflineTtsKokoroModelConfig  # type: ignore[attr-defined]
    mod.OfflineTtsKittenModelConfig = OfflineTtsKittenModelConfig  # type: ignore[attr-defined]
    mod.OfflineTtsVitsModelConfig = OfflineTtsVitsModelConfig  # type: ignore[attr-defined]
    mod.OfflineTtsModelConfig = OfflineTtsModelConfig  # type: ignore[attr-defined]
    mod.OfflineTtsConfig = OfflineTtsConfig  # type: ignore[attr-defined]
    mod.GenerationConfig = GenerationConfig  # type: ignore[attr-defined]
    mod.OfflineTts = OfflineTts  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sherpa_onnx", mod)
    return recorded


def _install_fake_phonemizer(
    monkeypatch: pytest.MonkeyPatch,
    *,
    lib_path: str = "/fake/libespeak-ng.so",
    phonemize_fn: Any = None,
) -> dict[str, Any]:
    recorded: dict[str, Any] = {"set_library": [], "set_data_path": [], "backend_inits": [], "phonemize_calls": []}

    espeak_loader = types.ModuleType("espeakng_loader")
    espeak_loader.get_library_path = lambda: lib_path  # type: ignore[attr-defined]

    class EspeakWrapper:
        @staticmethod
        def set_library(path: str) -> None:
            recorded["set_library"].append(path)

        @staticmethod
        def set_data_path(path: str) -> None:
            recorded["set_data_path"].append(path)

    class EspeakBackend:
        def __init__(self, **kwargs: Any) -> None:
            recorded["backend_inits"].append(kwargs)

        def phonemize(self, sentences: list[str], *, strip: bool = False) -> list[str]:
            recorded["phonemize_calls"].append({"sentences": list(sentences), "strip": strip})
            if phonemize_fn is not None:
                return phonemize_fn(sentences, strip)
            return [f"ipa:{s}" for s in sentences]

    phonemizer_mod = types.ModuleType("phonemizer")
    backend_mod = types.ModuleType("phonemizer.backend")
    espeak_mod = types.ModuleType("phonemizer.backend.espeak")
    wrapper_mod = types.ModuleType("phonemizer.backend.espeak.wrapper")
    backend_mod.EspeakBackend = EspeakBackend  # type: ignore[attr-defined]
    wrapper_mod.EspeakWrapper = EspeakWrapper  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "espeakng_loader", espeak_loader)
    monkeypatch.setitem(sys.modules, "phonemizer", phonemizer_mod)
    monkeypatch.setitem(sys.modules, "phonemizer.backend", backend_mod)
    monkeypatch.setitem(sys.modules, "phonemizer.backend.espeak", espeak_mod)
    monkeypatch.setitem(sys.modules, "phonemizer.backend.espeak.wrapper", wrapper_mod)
    return recorded


def test_phonemize_configures_espeak_and_calls_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P0: phonemize sets espeak library + data path and calls EspeakBackend with exact flags."""
    recorded = _install_fake_phonemizer(monkeypatch)
    espeak_dir = tmp_path / "espeak-ng-data"

    result = phonemize(["Hello world."], "en-us", espeak_data_dir=espeak_dir)

    assert result == ["ipa:Hello world."]
    assert recorded["set_library"] == ["/fake/libespeak-ng.so"]
    assert recorded["set_data_path"] == [str(espeak_dir)]
    assert recorded["backend_inits"] == [
        {
            "language": "en-us",
            "preserve_punctuation": True,
            "with_stress": True,
            "language_switch": "remove-flags",
        }
    ]
    assert recorded["phonemize_calls"] == [{"sentences": ["Hello world."], "strip": True}]


def test_phonemize_serializes_concurrent_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P0: phonemize serializes concurrent calls with a thread lock."""
    state = {"active": 0, "max_active": 0, "completed": 0}
    counter_lock = threading.Lock()

    def slow_phonemize(sentences: list[str], _strip: bool) -> list[str]:
        with counter_lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        time.sleep(0.05)
        with counter_lock:
            state["active"] -= 1
            state["completed"] += 1
        return [f"p:{s}" for s in sentences]

    _install_fake_phonemizer(monkeypatch, phonemize_fn=slow_phonemize)
    results: list[list[str]] = []

    def worker(text: str) -> None:
        results.append(phonemize([text], "en-us", espeak_data_dir=tmp_path / "espeak-ng-data"))

    t1 = threading.Thread(target=worker, args=("one",))
    t2 = threading.Thread(target=worker, args=("two",))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert state["completed"] == 2
    assert state["max_active"] == 1
    assert sorted(r[0] for r in results) == ["p:one", "p:two"]


@pytest.mark.parametrize(
    ("model_type", "cfg_key", "has_voices"),
    [
        ("kokoro", "kokoro_cfg", True),
        ("kitten-tts", "kitten_cfg", True),
        ("vits", "vits_cfg", False),
    ],
)
def test_tts_engine_builds_exact_sherpa_config_per_model_type(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    model_type: str,
    cfg_key: str,
    has_voices: bool,
) -> None:
    """P0: TtsEngine builds exact OfflineTts*ModelConfig -> OfflineTtsModelConfig -> OfflineTtsConfig -> OfflineTts."""
    recorded = _install_fake_sherpa(monkeypatch)
    model = _make_model(tmp_path, model_type=model_type)

    TtsEngine(model, tmp_path / "espeak-ng-data", num_threads=3)

    expected_inner = {"model": str(model.onnx_path), "tokens": str(model.tokens_path)}
    if has_voices:
        expected_inner["voices"] = str(model.voices_path)
    assert recorded[cfg_key] == expected_inner
    assert recorded["model_cfg"]["num_threads"] == 3
    assert recorded["model_cfg"]["debug"] is False
    assert recorded["tts_cfg"]["model"].kind == "model"
    assert recorded["offline_tts_init"].kind == "tts"


def test_tts_engine_batch_mode_and_wav_encoding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P0: TtsEngine runs batch mode for Kokoro/Piper, sets GenerationConfig attrs, and outputs valid 16-bit mono WAV."""
    recorded = _install_fake_sherpa(monkeypatch, sample_rate=24000)
    _install_fake_phonemizer(monkeypatch, phonemize_fn=lambda sents, _strip: [f"ab{i}" for i in range(len(sents))])
    model = _make_model(tmp_path, model_type="kokoro", per_sentence=False)
    engine = TtsEngine(model, tmp_path / "espeak-ng-data")

    wav_bytes = engine.synthesize("First sentence. Second sentence!", voice="am_adam", speed=1.25)

    assert len(recorded["generate_calls"]) == 1
    call = recorded["generate_calls"][0]
    assert call["text"] == ""
    assert call["sid"] == 1
    assert call["speed"] == 1.25
    assert call["phoneme_codepoints"] == [[ord("a"), ord("b"), ord("0")], [ord("a"), ord("b"), ord("1")]]

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000
        assert wf.getnframes() == 2


@pytest.mark.parametrize(
    ("model_type", "max_token_len"),
    [
        ("kitten-tts", None),
        ("vits", 256),
    ],
)
def test_tts_engine_per_sentence_mode_concatenates_waveforms(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    model_type: str,
    max_token_len: int | None,
) -> None:
    """P0: TtsEngine runs per-sentence generation and concatenates waveforms for kitten-tts or max_token_len."""
    recorded = _install_fake_sherpa(monkeypatch, sample_rate=22050)
    _install_fake_phonemizer(monkeypatch, phonemize_fn=lambda sents, _strip: ["aa", "bb"])
    model = _make_model(
        tmp_path,
        model_type=model_type,
        per_sentence=True,
        max_token_len=max_token_len,
        sample_rate=22050,
    )
    engine = TtsEngine(model, tmp_path / "espeak-ng-data")

    wav_bytes = engine.synthesize("One. Two.")

    assert len(recorded["generate_calls"]) == 2
    assert recorded["generate_calls"][0]["phoneme_codepoints"] == [[ord("a"), ord("a")]]
    assert recorded["generate_calls"][1]["phoneme_codepoints"] == [[ord("b"), ord("b")]]

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnframes() == 4  # 2 samples per sentence concatenated


def test_tts_engine_speaker_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P0: TtsEngine resolves named speakers, None default, 'default'/'0' on single-speaker, and rejects unknown."""
    recorded = _install_fake_sherpa(monkeypatch)
    _install_fake_phonemizer(monkeypatch, phonemize_fn=lambda sents, _strip: ["hi"])

    single = _make_model(
        tmp_path,
        model_type="vits",
        n_speakers=1,
        speakers=["lessac"],
        speaker_map={"lessac": 0},
    )
    engine = TtsEngine(single, tmp_path / "espeak-ng-data")

    engine.synthesize("Hi", voice=None)
    engine.synthesize("Hi", voice="default")
    engine.synthesize("Hi", voice="0")
    assert [c["sid"] for c in recorded["generate_calls"]] == [0, 0, 0]

    with pytest.raises(ClientInputError):
        engine.synthesize("Hi", voice="nonexistent")


@pytest.mark.parametrize("bad_speed", [True, False, float("nan"), float("inf"), 0.49, 2.01])
def test_tts_engine_speed_validation_rejects_invalid_and_accepts_bounds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_speed: Any,
) -> None:
    """P0: TtsEngine rejects bool, non-finite, or out-of-[0.5, 2.0] speed with ClientInputError."""
    _install_fake_sherpa(monkeypatch)
    _install_fake_phonemizer(monkeypatch, phonemize_fn=lambda sents, _strip: ["ok"])
    engine = TtsEngine(_make_model(tmp_path), tmp_path / "espeak-ng-data")

    with pytest.raises(ClientInputError):
        engine.synthesize("Hello", speed=bad_speed)

    # Positive control at exact boundaries
    assert len(engine.synthesize("Hello", speed=0.5)) > 44
    assert len(engine.synthesize("Hello", speed=2.0)) > 44


def test_tts_engine_empty_phonemes_raises_client_input_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P0: Punctuation-only input producing zero phoneme codepoints raises ClientInputError without calling generate."""
    recorded = _install_fake_sherpa(monkeypatch)
    _install_fake_phonemizer(monkeypatch, phonemize_fn=lambda sents, _strip: ["" for _ in sents])
    engine = TtsEngine(_make_model(tmp_path), tmp_path / "espeak-ng-data")

    with pytest.raises(ClientInputError):
        engine.synthesize("...")

    assert recorded["generate_calls"] == []


@pytest.mark.parametrize("bad_samples", [[0.0, math.nan], [0.0, math.inf], [0.0, -math.inf]])
def test_encode_wav_pcm16_rejects_non_finite_before_clamping(bad_samples: list[float]) -> None:
    """P0: encode_wav_pcm16 rejects NaN/Inf samples before clamping to [-1.0, 1.0]."""
    with pytest.raises(ValueError):
        encode_wav_pcm16(np.array(bad_samples, dtype=np.float32), 24000)

    # Positive control: finite out-of-range values clamp cleanly
    wav_bytes = encode_wav_pcm16(np.array([-2.0, 2.0], dtype=np.float32), 24000)
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2")
    assert pcm.tolist() == [-32767, 32767]
