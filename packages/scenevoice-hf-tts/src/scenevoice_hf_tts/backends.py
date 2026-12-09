"""Lazy runtime backend adapters for offline Hugging Face TTS models."""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import os
import sys
from collections.abc import Iterable, Iterator
from typing import Any, Protocol

from scenevoice_hf_tts.resolve import ModelSpec, has_spacy_model


class BadRequestError(ValueError):
    """Raised when a synthesis request contains invalid caller input (e.g. unknown voice)."""


class BackendError(RuntimeError):
    """Raised when an optional ML backend cannot be loaded or fails during synthesis."""


class TtsBackend(Protocol):
    def synthesize(self, text: str, voice: str, *, instructions: str | None = None) -> tuple[Any, int]: ...


def _single_line(message: str) -> str:
    return " ".join(str(message).splitlines()).strip()


def _enforce_offline_env() -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"


def _import_optional(module_name: str, package_label: str) -> Any:
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise BackendError(
            f"Missing optional dependency '{package_label}': {_single_line(str(exc))}"
        ) from exc


def _try_import_numpy() -> Any | None:
    try:
        return importlib.import_module("numpy")
    except ImportError:
        return None


def _flatten_floats(value: Any) -> list[float]:
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [float(value)]
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        out: list[float] = []
        for item in value:
            out.extend(_flatten_floats(item))
        return out
    raise BackendError(f"Unsupported audio sample value type: {type(value).__name__}")


def _to_1d_audio(raw: Any, np_mod: Any | None) -> Any:
    if np_mod is not None:
        arr = np_mod.asarray(raw, dtype=np_mod.float32)
        if arr.ndim == 0:
            return arr.reshape(1)
        if arr.ndim > 1:
            arr = np_mod.squeeze(arr)
            if arr.ndim == 0:
                return arr.reshape(1)
            if arr.ndim > 1:
                return arr.reshape(-1)
        return arr
    return _flatten_floats(raw)


def _match_speaker(voice: str, speakers: tuple[str, ...]) -> str:
    lookup = {s.strip().lower(): s for s in speakers}
    key = voice.strip().lower() if isinstance(voice, str) else ""
    if key in lookup:
        return lookup[key]
    raise BadRequestError(f"Unknown voice {voice!r}; available speakers: {', '.join(speakers)}")


def _require_non_blank_voice(voice: str) -> str:
    cleaned = voice.strip() if isinstance(voice, str) else ""
    if not cleaned:
        raise BadRequestError("Voice must not be blank")
    return cleaned


def _validate_sample_rate(sample_rate: Any, backend_label: str) -> int:
    if isinstance(sample_rate, int) and not isinstance(sample_rate, bool) and sample_rate > 0:
        return sample_rate
    raise BackendError(f"{backend_label} returned invalid sample_rate: {sample_rate!r}")


class MlxAudioBackend:
    """Adapter for mlx_audio.tts.utils.load_model (qwen3_tts, chatterbox, and kokoro)."""

    def __init__(self, spec: ModelSpec, model: Any) -> None:
        self._spec = spec
        self._model = model

    @classmethod
    def load(cls, spec: ModelSpec) -> MlxAudioBackend:
        _enforce_offline_env()
        utils_mod = _import_optional("mlx_audio.tts.utils", "mlx_audio")
        load_model = getattr(utils_mod, "load_model", None)
        if not callable(load_model):
            raise BackendError("mlx_audio.tts.utils.load_model is unavailable")
        try:
            if spec.model_type == "kokoro":
                model = load_model(str(spec.snapshot_dir), model_type="kokoro")
            else:
                model = load_model(str(spec.snapshot_dir))
        except Exception as exc:
            raise BackendError(f"Failed to load mlx-audio model offline: {_single_line(str(exc))}") from exc
        return cls(spec, model)

    def synthesize(self, text: str, voice: str, *, instructions: str | None = None) -> tuple[Any, int]:
        lang_code: str | None = None
        if self._spec.model_type == "qwen3_tts":
            canonical = _match_speaker(voice, self._spec.speakers)
            instr = instructions.strip() if isinstance(instructions, str) else ""
            kwargs: dict[str, Any] = {"text": text, "voice": canonical}
            if instr:
                kwargs["instruct"] = instr
        elif self._spec.model_type == "kokoro":
            canonical = _match_speaker(voice, self._spec.speakers)
            lang_code = canonical[0]
            _check_kokoro_lang_deps(lang_code)
            voice_path = self._spec.snapshot_dir / "voices" / f"{canonical}.safetensors"
            if not voice_path.is_file():
                raise BackendError(f"Missing MLX Kokoro voice file: {voice_path}")
            kwargs = {"text": text, "voice": str(voice_path), "lang_code": lang_code}
        else:
            _require_non_blank_voice(voice)
            kwargs = {"text": text}

        guard: contextlib.AbstractContextManager[None] = (
            _guard_spacy_no_download()
            if self._spec.model_type == "kokoro" and lang_code in {"a", "b"}
            else contextlib.nullcontext()
        )

        np_mod = _try_import_numpy()
        parts: list[Any] = []
        sample_rate: int | None = None

        with guard:
            try:
                chunks = self._model.generate(**kwargs)
            except (BadRequestError, BackendError):
                raise
            except Exception as exc:
                raise BackendError(f"mlx-audio synthesis failed: {_single_line(str(exc))}") from exc

            try:
                for chunk in chunks:
                    raw_audio = getattr(chunk, "audio", None)
                    if raw_audio is None:
                        raise BackendError("mlx-audio chunk missing .audio attribute")
                    part = _to_1d_audio(raw_audio, np_mod)
                    if len(part) > 0:
                        parts.append(part)
                    chunk_sr = getattr(chunk, "sample_rate", None)
                    if isinstance(chunk_sr, int) and not isinstance(chunk_sr, bool) and chunk_sr > 0:
                        if sample_rate is None:
                            sample_rate = chunk_sr
                        elif sample_rate != chunk_sr:
                            raise BackendError(f"mlx-audio chunks changed sample_rate ({sample_rate} -> {chunk_sr})")
            except (BadRequestError, BackendError):
                raise
            except Exception as exc:
                raise BackendError(f"mlx-audio chunk iteration failed: {_single_line(str(exc))}") from exc

        if not parts:
            raise BackendError("mlx-audio returned no audio chunks")

        if sample_rate is None:
            sample_rate = _validate_sample_rate(getattr(self._model, "sample_rate", None), "mlx-audio")

        if np_mod is not None:
            audio: Any = parts[0] if len(parts) == 1 else np_mod.concatenate(parts)
        else:
            merged: list[float] = []
            for part in parts:
                merged.extend(part)
            audio = merged

        return audio, sample_rate


class QwenTtsBackend:
    """Adapter for qwen_tts.Qwen3TTSModel (non-Apple CPU/CUDA qwen3_tts)."""

    def __init__(self, spec: ModelSpec, model: Any) -> None:
        self._spec = spec
        self._model = model

    @classmethod
    def load(cls, spec: ModelSpec) -> QwenTtsBackend:
        _enforce_offline_env()
        qwen_mod = _import_optional("qwen_tts", "qwen_tts")
        model_cls = getattr(qwen_mod, "Qwen3TTSModel", None)
        if model_cls is None or not hasattr(model_cls, "from_pretrained"):
            raise BackendError("qwen_tts.Qwen3TTSModel.from_pretrained is unavailable")
        try:
            model = model_cls.from_pretrained(
                str(spec.snapshot_dir),
                local_files_only=True,
                trust_remote_code=False,
                use_safetensors=True,
            )
        except Exception as exc:
            raise BackendError(f"Failed to load qwen-tts model offline: {_single_line(str(exc))}") from exc
        return cls(spec, model)

    def synthesize(self, text: str, voice: str, *, instructions: str | None = None) -> tuple[Any, int]:
        canonical = _match_speaker(voice, self._spec.speakers)
        instr = instructions.strip() if isinstance(instructions, str) else ""
        kwargs: dict[str, Any] = {"text": text, "speaker": canonical}
        if instr:
            kwargs["instruct"] = instr

        try:
            result = self._model.generate_custom_voice(**kwargs)
        except (BadRequestError, BackendError):
            raise
        except Exception as exc:
            raise BackendError(f"qwen-tts synthesis failed: {_single_line(str(exc))}") from exc

        if not isinstance(result, (tuple, list)) or len(result) != 2:
            raise BackendError("qwen-tts generate_custom_voice must return (wavs, sample_rate)")

        wavs, raw_sr = result
        sample_rate = _validate_sample_rate(raw_sr, "qwen-tts")

        selected: Any
        ndim = getattr(wavs, "ndim", None)
        if isinstance(ndim, int):
            if ndim == 1:
                selected = wavs
            elif ndim >= 2:
                if len(wavs) == 0:
                    raise BackendError("qwen-tts returned empty wavs")
                selected = wavs[0]
            else:
                raise BackendError("qwen-tts returned scalar audio")
        elif isinstance(wavs, (list, tuple)):
            if len(wavs) == 0:
                raise BackendError("qwen-tts returned empty wavs")
            first = wavs[0]
            if isinstance(first, (int, float)) and not isinstance(first, bool):
                selected = wavs
            else:
                selected = first
        else:
            raise BackendError(f"qwen-tts returned unsupported wavs type: {type(wavs).__name__}")

        audio = _to_1d_audio(selected, _try_import_numpy())
        if len(audio) == 0:
            raise BackendError("qwen-tts returned empty audio waveform")
        return audio, sample_rate


class TransformersWaveformBackend:
    """Adapter for transformers AutoModelForTextToWaveform (e.g. VitsModel)."""

    def __init__(self, spec: ModelSpec, tokenizer: Any, model: Any, torch_mod: Any) -> None:
        self._spec = spec
        self._tokenizer = tokenizer
        self._model = model
        self._torch = torch_mod

    @classmethod
    def load(cls, spec: ModelSpec) -> TransformersWaveformBackend:
        _enforce_offline_env()
        tf_mod = _import_optional("transformers", "transformers")
        torch_mod = _import_optional("torch", "torch")
        tok_cls = getattr(tf_mod, "AutoTokenizer", None)
        model_cls = getattr(tf_mod, "AutoModelForTextToWaveform", None)
        if tok_cls is None or model_cls is None:
            raise BackendError("transformers AutoTokenizer / AutoModelForTextToWaveform unavailable")
        try:
            tokenizer = tok_cls.from_pretrained(
                str(spec.snapshot_dir),
                local_files_only=True,
                trust_remote_code=False,
            )
            model = model_cls.from_pretrained(
                str(spec.snapshot_dir),
                local_files_only=True,
                trust_remote_code=False,
                use_safetensors=True,
            )
        except Exception as exc:
            raise BackendError(f"Failed to load transformers model offline: {_single_line(str(exc))}") from exc
        return cls(spec, tokenizer, model, torch_mod)

    def _resolve_speaker_id(self, voice: str) -> int | None:
        speaker_map = self._spec.speaker_map
        if speaker_map is None:
            _require_non_blank_voice(voice)
            return None
        key = voice.strip().lower() if isinstance(voice, str) else ""
        lower_map = {k.strip().lower(): v for k, v in speaker_map.items()}
        if key in lower_map:
            return lower_map[key]
        if key.isdigit():
            idx = int(key)
            if 0 <= idx < len(self._spec.speakers):
                return idx
        raise BadRequestError(
            f"Unknown voice {voice!r}; available speakers: {', '.join(self._spec.speakers)}"
        )

    def synthesize(self, text: str, voice: str, *, instructions: str | None = None) -> tuple[Any, int]:
        speaker_id = self._resolve_speaker_id(voice)
        try:
            inputs = self._tokenizer(text, return_tensors="pt")
            with self._torch.no_grad():
                if speaker_id is not None:
                    out = self._model(**inputs, speaker_id=speaker_id)
                else:
                    out = self._model(**inputs)
            waveform = getattr(out, "waveform", None)
            if waveform is None:
                waveform = out[0]
            arr = waveform.detach().cpu().float().numpy()
        except (BadRequestError, BackendError):
            raise
        except Exception as exc:
            raise BackendError(f"transformers synthesis failed: {_single_line(str(exc))}") from exc

        if getattr(arr, "ndim", 0) == 2 and arr.shape[0] == 1:
            arr = arr[0]
        elif getattr(arr, "ndim", 0) > 1:
            arr = _to_1d_audio(arr, _try_import_numpy())

        if len(arr) == 0:
            raise BackendError("transformers returned empty audio waveform")

        config = getattr(self._model, "config", None)
        raw_sr = int(getattr(config, "sampling_rate", 0)) if config is not None else 0
        sample_rate = _validate_sample_rate(raw_sr, "transformers")
        return arr, sample_rate


def _check_kokoro_lang_deps(lang_code: str) -> None:
    if lang_code in {"a", "b"} and not has_spacy_model("en_core_web_sm"):
        raise BackendError(
            "Missing spaCy English model 'en_core_web_sm' required for Kokoro English voices"
        )


@contextlib.contextmanager
def _guard_spacy_no_download() -> Iterator[None]:
    spacy_cli = sys.modules.get("spacy.cli")
    if spacy_cli is None:
        try:
            spacy_spec = importlib.util.find_spec("spacy")
        except (ImportError, ValueError):
            spacy_spec = None
        if spacy_spec is not None:
            try:
                spacy_cli = importlib.import_module("spacy.cli")
            except Exception:
                spacy_cli = None
    if spacy_cli is None:
        yield
        return

    had_download = hasattr(spacy_cli, "download")
    orig_download = getattr(spacy_cli, "download", None)

    def _blocked_spacy_download(*args: Any, **kwargs: Any) -> Any:
        raise BackendError("Blocked runtime spacy.cli.download in offline mode")

    spacy_cli.download = _blocked_spacy_download  # type: ignore[attr-defined]
    try:
        yield
    finally:
        if had_download:
            spacy_cli.download = orig_download  # type: ignore[attr-defined]
        elif hasattr(spacy_cli, "download"):
            delattr(spacy_cli, "download")


@contextlib.contextmanager
def _guard_torch_load_weights_only(torch_mod: Any) -> Iterator[None]:
    orig_load = getattr(torch_mod, "load", None)
    if not callable(orig_load):
        raise BackendError("torch.load is unavailable")

    def _guarded_load(*args: Any, **kwargs: Any) -> Any:
        if "weights_only" in kwargs and not kwargs["weights_only"]:
            raise BackendError("Refusing torch.load with weights_only=False")
        kwargs["weights_only"] = True
        if len(args) < 2 and "map_location" not in kwargs:
            kwargs["map_location"] = "cpu"
        return orig_load(*args, **kwargs)

    torch_mod.load = _guarded_load
    try:
        yield
    finally:
        torch_mod.load = orig_load


def _normalize_tensor_chunk(raw_audio: Any, np_mod: Any | None) -> Any:
    if hasattr(raw_audio, "detach"):
        tensor = raw_audio.detach()
        if hasattr(tensor, "cpu"):
            tensor = tensor.cpu()
        if hasattr(tensor, "float"):
            tensor = tensor.float()
        if np_mod is not None and hasattr(tensor, "numpy"):
            return tensor.numpy()
        if hasattr(tensor, "tolist"):
            return tensor.tolist()
        return tensor
    if np_mod is None and hasattr(raw_audio, "tolist"):
        return raw_audio.tolist()
    return raw_audio


class KokoroBackend:
    """Adapter for PyTorch kokoro.KModel + KPipeline (offline weights_only=True)."""

    def __init__(self, spec: ModelSpec, model: Any, pipeline_cls: Any, torch_mod: Any) -> None:
        self._spec = spec
        self._model = model
        self._pipeline_cls = pipeline_cls
        self._torch = torch_mod
        self._pipelines: dict[str, Any] = {}
        self._voices: dict[str, Any] = {}

    @classmethod
    def load(cls, spec: ModelSpec) -> KokoroBackend:
        _enforce_offline_env()
        kokoro_mod = _import_optional("kokoro", "kokoro")
        torch_mod = _import_optional("torch", "torch")
        kmodel_cls = getattr(kokoro_mod, "KModel", None)
        kpipeline_cls = getattr(kokoro_mod, "KPipeline", None)
        if kmodel_cls is None or kpipeline_cls is None:
            raise BackendError("kokoro.KModel / kokoro.KPipeline unavailable")
        if not spec.weight_file:
            raise BackendError(f"Kokoro ModelSpec is missing weight_file for {spec.snapshot_dir}")

        weight_path = spec.snapshot_dir / spec.weight_file
        config_path = spec.snapshot_dir / "config.json"
        cuda_mod = getattr(torch_mod, "cuda", None)
        is_available = getattr(cuda_mod, "is_available", None)
        is_cuda = bool(callable(is_available) and is_available())
        device = "cuda" if is_cuda else "cpu"

        try:
            with _guard_torch_load_weights_only(torch_mod):
                model = kmodel_cls(
                    repo_id=spec.model_id,
                    config=str(config_path),
                    model=str(weight_path),
                )
            model = model.to(device).eval()
        except BackendError:
            raise
        except Exception as exc:
            raise BackendError(f"Failed to load kokoro model offline: {_single_line(str(exc))}") from exc
        return cls(spec, model, kpipeline_cls, torch_mod)

    def _get_pipeline(self, lang_code: str) -> Any:
        if lang_code in self._pipelines:
            return self._pipelines[lang_code]
        guard: contextlib.AbstractContextManager[None] = (
            _guard_spacy_no_download() if lang_code in {"a", "b"} else contextlib.nullcontext()
        )
        try:
            with guard:
                pipeline = self._pipeline_cls(
                    lang_code=lang_code,
                    repo_id=self._spec.model_id,
                    model=self._model,
                )
        except (BadRequestError, BackendError):
            raise
        except Exception as exc:
            raise BackendError(
                f"Failed to initialize kokoro pipeline ({lang_code!r}): {_single_line(str(exc))}"
            ) from exc
        self._pipelines[lang_code] = pipeline
        return pipeline

    def _load_voice(self, canonical: str) -> Any:
        if canonical in self._voices:
            return self._voices[canonical]
        voice_path = self._spec.snapshot_dir / "voices" / f"{canonical}.pt"
        if not voice_path.is_file():
            raise BackendError(f"Missing Kokoro voice tensor: {voice_path}")
        try:
            pack = self._torch.load(str(voice_path), map_location="cpu", weights_only=True)
        except (BadRequestError, BackendError):
            raise
        except Exception as exc:
            raise BackendError(
                f"Failed to load Kokoro voice tensor {canonical!r}: {_single_line(str(exc))}"
            ) from exc
        self._voices[canonical] = pack
        return pack

    def synthesize(self, text: str, voice: str, *, instructions: str | None = None) -> tuple[Any, int]:
        canonical = _match_speaker(voice, self._spec.speakers)
        lang_code = canonical[0]
        _check_kokoro_lang_deps(lang_code)
        pipeline = self._get_pipeline(lang_code)
        pack = self._load_voice(canonical)

        np_mod = _try_import_numpy()
        parts: list[Any] = []
        try:
            results = pipeline(text, voice=pack, split_pattern=r"\n+")
            for item in results:
                if hasattr(item, "audio"):
                    raw_audio = item.audio
                elif isinstance(item, tuple) and len(item) == 3:
                    raw_audio = item[2]
                else:
                    raise BackendError(f"kokoro pipeline yielded unsupported chunk type: {type(item).__name__}")
                if raw_audio is None:
                    continue
                normalized = _normalize_tensor_chunk(raw_audio, np_mod)
                part = _to_1d_audio(normalized, np_mod)
                if len(part) > 0:
                    parts.append(part)
        except (BadRequestError, BackendError):
            raise
        except Exception as exc:
            raise BackendError(f"kokoro synthesis failed: {_single_line(str(exc))}") from exc

        if not parts:
            raise BackendError("kokoro returned no audio chunks")

        if np_mod is not None:
            audio: Any = parts[0] if len(parts) == 1 else np_mod.concatenate(parts)
        else:
            merged: list[float] = []
            for part in parts:
                merged.extend(part)
            audio = merged

        return audio, 24000


def load_backend(spec: ModelSpec) -> TtsBackend:
    """Enforce offline env vars, isolate Python stdout -> stderr, and load the requested backend."""
    _enforce_offline_env()
    with contextlib.redirect_stdout(sys.stderr):
        if spec.backend == "kokoro":
            return KokoroBackend.load(spec)
        if spec.backend == "mlx-audio":
            return MlxAudioBackend.load(spec)
        if spec.backend == "qwen-tts":
            return QwenTtsBackend.load(spec)
        if spec.backend == "transformers":
            return TransformersWaveformBackend.load(spec)
        raise BackendError(f"Unsupported backend: {spec.backend!r}")
