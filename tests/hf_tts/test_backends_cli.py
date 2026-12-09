"""Tests for scenevoice_hf_tts.backends and scenevoice_hf_tts.cli (P0/P1 & named security)."""

from __future__ import annotations

import builtins
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
import signal
import subprocess
import sys
import threading
import types
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scenevoice_hf_tts import backends, cli
from scenevoice_hf_tts.backends import (
    BackendError,
    BadRequestError,
    KokoroBackend,
    MlxAudioBackend,
    QwenTtsBackend,
    TransformersWaveformBackend,
    load_backend,
)
from scenevoice_hf_tts.resolve import ModelSpec


def _make_snapshot(snap_dir: Path, config: dict[str, Any], *, files: tuple[str, ...] = ("model.safetensors",)) -> Path:
    snap_dir.mkdir(parents=True, exist_ok=True)
    (snap_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
    for rel in files:
        target = snap_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"stub")
    return snap_dir


def _qwen_spec(tmp_path: Path, *, backend: str = "mlx-audio") -> ModelSpec:
    snap = _make_snapshot(
        tmp_path / "qwen-snap",
        {
            "model_type": "qwen3_tts",
            "tts_model_type": "custom_voice",
            "talker_config": {"spk_id": {"Ryan": 0, "Aiden": 1}},
        },
    )
    return ModelSpec(
        model_id="org/qwen3-custom",
        snapshot_dir=snap,
        backend=backend,  # type: ignore[arg-type]
        model_type="qwen3_tts",
        speakers=("aiden", "ryan"),
        speaker_map=None,
        supports_instructions=True,
    )


def _chatterbox_spec(tmp_path: Path) -> ModelSpec:
    snap = _make_snapshot(
        tmp_path / "chatterbox-snap",
        {"model_type": "chatterbox"},
        files=("model.safetensors", "conds.safetensors"),
    )
    return ModelSpec(
        model_id="org/chatterbox",
        snapshot_dir=snap,
        backend="mlx-audio",
        model_type="chatterbox",
        speakers=("default",),
        speaker_map=None,
        supports_instructions=False,
    )


def _vits_spec(
    tmp_path: Path,
    *,
    speakers: tuple[str, ...] = ("default",),
    speaker_map: dict[str, int] | None = None,
) -> ModelSpec:
    snap = _make_snapshot(tmp_path / "vits-snap", {"model_type": "vits", "architectures": ["VitsModel"]})
    return ModelSpec(
        model_id="org/vits-tts",
        snapshot_dir=snap,
        backend="transformers",
        model_type="vits",
        speakers=speakers,
        speaker_map=speaker_map,
        supports_instructions=False,
    )


class _RecordingFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Meta-path finder that records env vars at exact module-import time."""

    def __init__(self, modules: dict[str, Any], import_env: dict[str, tuple[str | None, str | None]]) -> None:
        self._modules = modules
        self._import_env = import_env

    def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> importlib.machinery.ModuleSpec | None:
        if fullname in self._modules:
            return importlib.machinery.ModuleSpec(fullname, self)
        return None

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> types.ModuleType:
        self._import_env[spec.name] = (
            os.environ.get("HF_HUB_OFFLINE"),
            os.environ.get("TRANSFORMERS_OFFLINE"),
        )
        mod = types.ModuleType(spec.name)
        mod.__dict__.update(self._modules[spec.name])
        return mod

    def exec_module(self, module: types.ModuleType) -> None:
        return None


# ---------------------------------------------------------------------------
# Offline lock & security invariants (P0 / P2 security)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("backend_name", ["mlx-audio", "qwen-tts", "transformers"])
def test_load_backend_sets_offline_env_before_import_and_passes_snapshot_dir(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    backend_name: str,
) -> None:
    """P0: HF_HUB_OFFLINE=1 and TRANSFORMERS_OFFLINE=1 must be set before importing any ML backend, and only snapshot_dir is passed."""
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)

    loader_paths: list[str] = []
    import_env: dict[str, tuple[str | None, str | None]] = {}

    class _FakeQwenModel:
        @classmethod
        def from_pretrained(cls, path: str, **kwargs: Any) -> Any:
            loader_paths.append(path)
            return object()

    class _FakeTokenizer:
        @classmethod
        def from_pretrained(cls, path: str, **kwargs: Any) -> Any:
            loader_paths.append(path)
            return object()

    class _FakeTfModel:
        @classmethod
        def from_pretrained(cls, path: str, **kwargs: Any) -> Any:
            loader_paths.append(path)
            return types.SimpleNamespace(config=types.SimpleNamespace(sampling_rate=16000))

    def _fake_mlx_load(path: str) -> Any:
        loader_paths.append(path)
        return object()

    fake_modules: dict[str, dict[str, Any]] = {
        "mlx_audio": {"__path__": []},
        "mlx_audio.tts": {"__path__": []},
        "mlx_audio.tts.utils": {"load_model": _fake_mlx_load},
        "qwen_tts": {"Qwen3TTSModel": _FakeQwenModel},
        "transformers": {"AutoTokenizer": _FakeTokenizer, "AutoModelForTextToWaveform": _FakeTfModel},
        "torch": {"no_grad": lambda: types.SimpleNamespace(__enter__=lambda s: None, __exit__=lambda *a: None)},
    }
    for name in list(fake_modules):
        monkeypatch.delitem(sys.modules, name, raising=False)

    finder = _RecordingFinder(fake_modules, import_env)
    monkeypatch.setattr(sys, "meta_path", [finder, *sys.meta_path])

    if backend_name == "mlx-audio":
        spec = _qwen_spec(tmp_path, backend="mlx-audio")
        expected_mod = "mlx_audio.tts.utils"
    elif backend_name == "qwen-tts":
        spec = _qwen_spec(tmp_path, backend="qwen-tts")
        expected_mod = "qwen_tts"
    else:
        spec = _vits_spec(tmp_path)
        expected_mod = "transformers"

    try:
        backend = load_backend(spec)
    finally:
        for name in fake_modules:
            sys.modules.pop(name, None)

    assert isinstance(backend, (MlxAudioBackend, QwenTtsBackend, TransformersWaveformBackend))
    assert import_env.get(expected_mod) == ("1", "1")
    assert loader_paths
    assert all(p == str(spec.snapshot_dir) for p in loader_paths)


def test_mlx_audio_never_imports_mlx_audio_server(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """P0: MlxAudioBackend imports mlx_audio.tts.utils directly and never imports mlx_audio.server."""
    imported_server = False

    class _ServerTrap(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname: str, path: Any = None, target: Any = None) -> Any:
            nonlocal imported_server
            if fullname == "mlx_audio.server":
                imported_server = True
                raise AssertionError("mlx_audio.server must never be imported")
            return None

    fake_utils = types.ModuleType("mlx_audio.tts.utils")
    fake_utils.load_model = lambda path: types.SimpleNamespace(sample_rate=24000)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mlx_audio", types.ModuleType("mlx_audio"))
    monkeypatch.setitem(sys.modules, "mlx_audio.tts", types.ModuleType("mlx_audio.tts"))
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", fake_utils)
    monkeypatch.delitem(sys.modules, "mlx_audio.server", raising=False)
    monkeypatch.setattr(sys, "meta_path", [_ServerTrap(), *sys.meta_path])

    backend = load_backend(_qwen_spec(tmp_path, backend="mlx-audio"))
    assert isinstance(backend, MlxAudioBackend)
    assert imported_server is False


def test_qwen_tts_enforces_local_trust_and_safetensors_flags(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """P2 security (trust_remote_code=False, safetensors-only): QwenTtsBackend enforces local_files_only, trust_remote_code=False, use_safetensors=True."""
    recorded: dict[str, Any] = {}

    class _FakeQwen:
        @classmethod
        def from_pretrained(cls, path: str, **kwargs: Any) -> Any:
            recorded["path"] = path
            recorded["kwargs"] = kwargs
            return object()

    fake_mod = types.ModuleType("qwen_tts")
    fake_mod.Qwen3TTSModel = _FakeQwen  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "qwen_tts", fake_mod)

    spec = _qwen_spec(tmp_path, backend="qwen-tts")
    backend = load_backend(spec)
    assert isinstance(backend, QwenTtsBackend)
    assert recorded == {
        "path": str(spec.snapshot_dir),
        "kwargs": {
            "local_files_only": True,
            "trust_remote_code": False,
            "use_safetensors": True,
        },
    }


def test_transformers_enforces_local_trust_and_safetensors_flags(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """P2 security (trust_remote_code=False, safetensors-only): TransformersWaveformBackend enforces local_files_only, trust_remote_code=False, use_safetensors=True."""
    tok_call: dict[str, Any] = {}
    mod_call: dict[str, Any] = {}

    class _FakeTok:
        @classmethod
        def from_pretrained(cls, path: str, **kwargs: Any) -> Any:
            tok_call["path"] = path
            tok_call["kwargs"] = kwargs
            return object()

    class _FakeModel:
        @classmethod
        def from_pretrained(cls, path: str, **kwargs: Any) -> Any:
            mod_call["path"] = path
            mod_call["kwargs"] = kwargs
            return types.SimpleNamespace(config=types.SimpleNamespace(sampling_rate=16000))

    fake_tf = types.ModuleType("transformers")
    fake_tf.AutoTokenizer = _FakeTok  # type: ignore[attr-defined]
    fake_tf.AutoModelForTextToWaveform = _FakeModel  # type: ignore[attr-defined]
    fake_torch = types.ModuleType("torch")
    monkeypatch.setitem(sys.modules, "transformers", fake_tf)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    spec = _vits_spec(tmp_path)
    backend = load_backend(spec)
    assert isinstance(backend, TransformersWaveformBackend)
    assert tok_call == {
        "path": str(spec.snapshot_dir),
        "kwargs": {"local_files_only": True, "trust_remote_code": False},
    }
    assert mod_call == {
        "path": str(spec.snapshot_dir),
        "kwargs": {
            "local_files_only": True,
            "trust_remote_code": False,
            "use_safetensors": True,
        },
    }


@pytest.mark.parametrize(
    ("backend_name", "missing_pkg"),
    [
        ("mlx-audio", "mlx_audio"),
        ("qwen-tts", "qwen_tts"),
        ("transformers", "transformers"),
        ("transformers", "torch"),
    ],
)
def test_missing_optional_ml_package_raises_single_line_backend_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    backend_name: str,
    missing_pkg: str,
) -> None:
    """P1: Missing optional ML dependency raises a single-line BackendError naming the missing package."""
    real_import_module = backends.importlib.import_module

    def _fail_import(name: str, package: str | None = None) -> Any:
        if name == missing_pkg or name.startswith(f"{missing_pkg}."):
            raise ModuleNotFoundError(f"No module named {missing_pkg!r}", name=missing_pkg)
        if name == "transformers":
            fake_tf = types.ModuleType("transformers")
            fake_tf.AutoTokenizer = types.SimpleNamespace(from_pretrained=lambda *a, **k: object())  # type: ignore[attr-defined]
            fake_tf.AutoModelForTextToWaveform = types.SimpleNamespace(from_pretrained=lambda *a, **k: object())  # type: ignore[attr-defined]
            return fake_tf
        return real_import_module(name, package)

    monkeypatch.setattr(backends.importlib, "import_module", _fail_import)
    spec = _vits_spec(tmp_path) if backend_name == "transformers" else _qwen_spec(tmp_path, backend=backend_name)

    with pytest.raises(BackendError) as exc_info:
        load_backend(spec)
    msg = str(exc_info.value)
    assert missing_pkg in msg
    assert "\n" not in msg


# ---------------------------------------------------------------------------
# MlxAudioBackend (P0 / P1)
# ---------------------------------------------------------------------------


def test_mlx_qwen_synthesize_case_insensitive_voice_instruct_and_chunk_concat(tmp_path: Path) -> None:
    """P0: MlxAudioBackend matches voice case-insensitively, forwards instruct only when non-blank, and concatenates chunks."""
    calls: list[dict[str, Any]] = []

    class _FakeModel:
        sample_rate = 24000

        def generate(self, **kwargs: Any) -> list[Any]:
            calls.append(kwargs)
            return [
                types.SimpleNamespace(audio=[[0.1, 0.2]], sample_rate=24000),
                types.SimpleNamespace(audio=[0.3], sample_rate=None),
            ]

    backend = MlxAudioBackend(_qwen_spec(tmp_path, backend="mlx-audio"), _FakeModel())

    wav1, sr1 = backend.synthesize("Hello", "RYAN", instructions="  Speak softly  ")
    assert sr1 == 24000
    assert np.allclose(wav1, np.array([0.1, 0.2, 0.3], dtype=np.float32))
    assert calls[0] == {"text": "Hello", "voice": "ryan", "instruct": "Speak softly"}

    wav2, sr2 = backend.synthesize("World", "aiden", instructions="   ")
    assert sr2 == 24000
    assert np.allclose(wav2, np.array([0.1, 0.2, 0.3], dtype=np.float32))
    assert calls[1] == {"text": "World", "voice": "aiden"}


def test_mlx_qwen_unknown_voice_raises_bad_request_listing_speakers(tmp_path: Path) -> None:
    """P1: Unknown voice for mlx-audio qwen3_tts raises BadRequestError listing available speakers."""
    backend = MlxAudioBackend(_qwen_spec(tmp_path, backend="mlx-audio"), object())
    with pytest.raises(BadRequestError) as exc_info:
        backend.synthesize("Hello", "nonexistent")
    msg = str(exc_info.value)
    assert "aiden" in msg and "ryan" in msg


def test_mlx_chatterbox_accepts_any_non_blank_voice_ignores_instructions(tmp_path: Path) -> None:
    """P0: Chatterbox mlx-audio accepts any non-blank voice, ignores instructions, and calls model.generate(text=text)."""
    calls: list[dict[str, Any]] = []

    class _FakeChatterbox:
        def generate(self, **kwargs: Any) -> list[Any]:
            calls.append(kwargs)
            return [types.SimpleNamespace(audio=np.array([0.25, -0.25], dtype=np.float32), sample_rate=24000)]

    backend = MlxAudioBackend(_chatterbox_spec(tmp_path), _FakeChatterbox())
    wav, sr = backend.synthesize("Hi there", "any-voice", instructions="ignored")
    assert sr == 24000
    assert np.allclose(wav, np.array([0.25, -0.25], dtype=np.float32))
    assert calls == [{"text": "Hi there"}]

    with pytest.raises(BadRequestError):
        backend.synthesize("Hi there", "   ")


def test_mlx_audio_empty_chunks_and_secondary_repo_error_raise_backend_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """P1: Empty chunk iterable and offline secondary-repo load errors raise clean single-line BackendError."""
    empty_model = types.SimpleNamespace(generate=lambda **kw: [], sample_rate=24000)
    backend = MlxAudioBackend(_chatterbox_spec(tmp_path), empty_model)
    with pytest.raises(BackendError):
        backend.synthesize("Hi", "default")

    def _offline_s3_fail(path: str) -> Any:
        raise OSError("Cannot find cached repo\nmlx-community/S3TokenizerV2 offline")

    fake_utils = types.ModuleType("mlx_audio.tts.utils")
    fake_utils.load_model = _offline_s3_fail  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mlx_audio", types.ModuleType("mlx_audio"))
    monkeypatch.setitem(sys.modules, "mlx_audio.tts", types.ModuleType("mlx_audio.tts"))
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", fake_utils)

    with pytest.raises(BackendError) as exc_info:
        load_backend(_chatterbox_spec(tmp_path))
    msg = str(exc_info.value)
    assert "S3TokenizerV2" in msg
    assert "\n" not in msg


def test_mlx_audio_falls_back_to_python_floats_without_numpy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """P1: MlxAudioBackend flattens chunk .audio to Python floats when numpy is unavailable."""
    real_import = builtins.__import__
    real_import_module = backends.importlib.import_module

    def _no_numpy_import_module(name: str, package: str | None = None) -> Any:
        if name == "numpy":
            raise ModuleNotFoundError("No module named 'numpy'", name="numpy")
        return real_import_module(name, package)

    def _no_numpy_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "numpy":
            raise ModuleNotFoundError("No module named 'numpy'", name="numpy")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(backends.importlib, "import_module", _no_numpy_import_module)
    monkeypatch.setattr(builtins, "__import__", _no_numpy_import)

    class _FakeArray:
        def tolist(self) -> list[list[float]]:
            return [[0.5, -0.5]]

    model = types.SimpleNamespace(
        generate=lambda **kw: [types.SimpleNamespace(audio=_FakeArray(), sample_rate=24000)]
    )
    backend = MlxAudioBackend(_chatterbox_spec(tmp_path), model)
    wav, sr = backend.synthesize("Hello", "default")
    assert sr == 24000
    assert list(wav) == pytest.approx([0.5, -0.5])


# ---------------------------------------------------------------------------
# QwenTtsBackend (P0 / P1)
# ---------------------------------------------------------------------------


def test_qwen_tts_synthesize_speaker_instruct_and_unpacking(tmp_path: Path) -> None:
    """P0: QwenTtsBackend matches speaker case-insensitively, forwards instruct only when non-blank, and unpacks sequence or 1D wavs."""
    calls: list[dict[str, Any]] = []
    returns = [
        ([np.array([0.1, 0.2], dtype=np.float32)], 24000),
        (np.array([0.3, 0.4], dtype=np.float32), 24000),
    ]

    class _FakeQwenModel:
        def generate_custom_voice(self, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return returns.pop(0)

    backend = QwenTtsBackend(_qwen_spec(tmp_path, backend="qwen-tts"), _FakeQwenModel())

    wav1, sr1 = backend.synthesize("Line one", "Aiden", instructions="Warm tone")
    assert sr1 == 24000
    assert np.allclose(wav1, np.array([0.1, 0.2], dtype=np.float32))
    assert calls[0] == {"text": "Line one", "speaker": "aiden", "instruct": "Warm tone"}

    wav2, sr2 = backend.synthesize("Line two", "RYAN", instructions=None)
    assert sr2 == 24000
    assert np.allclose(wav2, np.array([0.3, 0.4], dtype=np.float32))
    assert calls[1] == {"text": "Line two", "speaker": "ryan"}


def test_qwen_tts_unknown_voice_and_empty_wavs_errors(tmp_path: Path) -> None:
    """P1: QwenTtsBackend raises BadRequestError for unknown voice and BackendError for empty wavs."""
    empty_model = types.SimpleNamespace(generate_custom_voice=lambda **kw: ([], 24000))
    backend = QwenTtsBackend(_qwen_spec(tmp_path, backend="qwen-tts"), empty_model)

    with pytest.raises(BadRequestError) as exc_info:
        backend.synthesize("Hi", "unknown")
    assert "aiden" in str(exc_info.value) and "ryan" in str(exc_info.value)

    with pytest.raises(BackendError):
        backend.synthesize("Hi", "ryan")


# ---------------------------------------------------------------------------
# TransformersWaveformBackend (P0 / P1)
# ---------------------------------------------------------------------------


class _FakeTensor:
    """Minimal tensor double verifying .detach().cpu().float().numpy() chain."""

    def __init__(self, data: np.ndarray, *, dtype_tag: str = "bfloat16") -> None:
        self._data = data
        self._dtype_tag = dtype_tag
        self.steps: list[str] = []

    def detach(self) -> _FakeTensor:
        self.steps.append("detach")
        return self

    def cpu(self) -> _FakeTensor:
        self.steps.append("cpu")
        return self

    def float(self) -> _FakeTensor:
        self.steps.append("float")
        self._dtype_tag = "float32"
        return self

    def numpy(self) -> np.ndarray:
        if self._dtype_tag != "float32":
            raise TypeError("Got unsupported ScalarType BFloat16")
        self.steps.append("numpy")
        return self._data.astype(np.float32)


def test_transformers_single_speaker_no_grad_bfloat16_and_squeeze(tmp_path: Path) -> None:
    """P0: TransformersWaveformBackend ignores instructions, runs inside torch.no_grad(), converts bfloat16 via .detach().cpu().float().numpy(), and squeezes (1, N) -> (N,)."""
    in_no_grad = False
    observed_in_no_grad: list[bool] = []
    model_kwargs: list[dict[str, Any]] = []
    tok_calls: list[tuple[str, str]] = []
    tensor1 = _FakeTensor(np.array([[0.1, -0.2, 0.3]], dtype=np.float32))
    tensor2 = _FakeTensor(np.array([[0.4, -0.5]], dtype=np.float32))
    outputs = [types.SimpleNamespace(waveform=tensor1), (tensor2,)]

    class _NoGrad:
        def __enter__(self) -> None:
            nonlocal in_no_grad
            in_no_grad = True

        def __exit__(self, *args: Any) -> None:
            nonlocal in_no_grad
            in_no_grad = False

    fake_torch = types.SimpleNamespace(no_grad=_NoGrad)

    def _fake_tok(text: str, *, return_tensors: str) -> dict[str, Any]:
        tok_calls.append((text, return_tensors))
        return {"input_ids": [1, 2, 3]}

    class _FakeModel:
        config = types.SimpleNamespace(sampling_rate=16000)

        def __call__(self, **kwargs: Any) -> Any:
            observed_in_no_grad.append(in_no_grad)
            model_kwargs.append(kwargs)
            return outputs.pop(0)

    backend = TransformersWaveformBackend(_vits_spec(tmp_path), _fake_tok, _FakeModel(), fake_torch)

    wav1, sr1 = backend.synthesize("Hello", "any-voice", instructions="ignored")
    assert sr1 == 16000
    assert wav1.shape == (3,)
    assert np.allclose(wav1, np.array([0.1, -0.2, 0.3], dtype=np.float32))
    assert tensor1.steps == ["detach", "cpu", "float", "numpy"]
    assert tok_calls == [("Hello", "pt")]
    assert observed_in_no_grad == [True]
    assert model_kwargs == [{"input_ids": [1, 2, 3]}]

    wav2, sr2 = backend.synthesize("Fallback", "default")
    assert sr2 == 16000
    assert wav2.shape == (2,)
    assert np.allclose(wav2, np.array([0.4, -0.5], dtype=np.float32))


def test_transformers_multi_speaker_resolves_label_and_int_string(tmp_path: Path) -> None:
    """P0: Multi-speaker transformers model resolves case-insensitive label or integer string 0..N-1 and rejects unknown voice."""
    seen_speaker_ids: list[int] = []

    class _NoGrad:
        def __enter__(self) -> None:
            return None

        def __exit__(self, *args: Any) -> None:
            return None

    class _FakeModel:
        config = types.SimpleNamespace(sampling_rate=22050)

        def __call__(self, **kwargs: Any) -> Any:
            seen_speaker_ids.append(kwargs["speaker_id"])
            return types.SimpleNamespace(waveform=_FakeTensor(np.array([[0.2, 0.3]], dtype=np.float32)))

    spec = _vits_spec(
        tmp_path,
        speakers=("alice", "bob"),
        speaker_map={"0": 0, "1": 1, "alice": 0, "bob": 1},
    )
    backend = TransformersWaveformBackend(
        spec,
        lambda text, return_tensors: {"input_ids": [1]},
        _FakeModel(),
        types.SimpleNamespace(no_grad=_NoGrad),
    )

    backend.synthesize("One", "ALICE")
    backend.synthesize("Two", "1")
    assert seen_speaker_ids == [0, 1]

    with pytest.raises(BadRequestError):
        backend.synthesize("Three", "charlie")


# ---------------------------------------------------------------------------
# cli.py: argument validation, error handling, lifecycle, signals, fd-1 isolation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["--model", "org/repo", "--host", "0.0.0.0"],
        ["--model", "org/repo", "--port", "-1"],
        ["--model", "org/repo", "--port", "65536"],
        ["--model", "org/repo", "--backend", "invalid-backend"],
    ],
)
def test_cli_rejects_invalid_args_with_single_line_stderr_and_empty_stdout(
    capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    """P0 / P2 security (loopback-only): cli.main rejects --host, out-of-range --port, and unknown --backend with empty stdout and single-line stderr."""
    rc = cli.main(argv)
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.out == ""
    err_lines = [line for line in captured.err.splitlines() if line.strip()]
    assert len(err_lines) == 1
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("failure_kind", ["resolve", "backend", "bind"])
def test_cli_reports_resolve_backend_and_bind_errors_cleanly(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    failure_kind: str,
) -> None:
    """P0: cli.main turns ResolveError, BackendError, and bind-time OSError into non-zero exit, empty stdout, and single-line stderr."""
    spec = _vits_spec(tmp_path)

    if failure_kind == "resolve":
        rc = cli.main(["--model", str(tmp_path / "does-not-exist")])
    elif failure_kind == "backend":
        monkeypatch.setattr(cli, "resolve_model", lambda m, backend="auto": spec)

        def _boom(s: ModelSpec) -> Any:
            raise BackendError("Missing optional dependency 'transformers'")

        monkeypatch.setattr(cli, "load_backend", _boom)
        rc = cli.main(["--model", str(spec.snapshot_dir)])
    else:
        monkeypatch.setattr(cli, "resolve_model", lambda m, backend="auto": spec)
        monkeypatch.setattr(cli, "load_backend", lambda s: object())

        def _bind_fail(s: ModelSpec, b: Any, port: int) -> Any:
            raise OSError("Address already in use")

        rc = cli.main(["--model", str(spec.snapshot_dir), "--port", "8123"], server_factory=_bind_fail)

    captured = capsys.readouterr()
    assert rc != 0
    assert captured.out == ""
    err_lines = [line for line in captured.err.splitlines() if line.strip()]
    assert len(err_lines) == 1
    assert "Traceback" not in captured.err


def test_cli_emits_ready_after_bind_and_signal_install_and_closes_server(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """P0: cli.main binds server, installs signal handlers, emits READY http://127.0.0.1:<port>, runs serve_forever, then restores handlers and closes server."""
    spec = _vits_spec(tmp_path)
    events: list[str] = []

    orig_signal = signal.signal
    installed_sigs: list[int] = []

    def _spy_signal(signum: int, handler: Any) -> Any:
        if callable(handler) and getattr(handler, "__name__", "") == "_handle_stop":
            installed_sigs.append(signum)
            if "signal_install" not in events:
                events.append("signal_install")
        return orig_signal(signum, handler)

    monkeypatch.setattr(signal, "signal", _spy_signal)
    monkeypatch.setattr(cli, "resolve_model", lambda m, backend="auto": spec)
    monkeypatch.setattr(cli, "load_backend", lambda s: object())

    class _FakeServer:
        server_port = 43210

        def serve_forever(self) -> None:
            out_so_far = capsys.readouterr().out
            if out_so_far == "READY http://127.0.0.1:43210\n":
                events.append("ready_before_serve")
            events.append("serve_forever")

        def shutdown(self) -> None:
            events.append("shutdown")

        def server_close(self) -> None:
            events.append("server_close")

    def _factory(s: ModelSpec, b: Any, port: int) -> _FakeServer:
        assert port == 0
        events.append("bind")
        return _FakeServer()

    rc = cli.main(["--model", str(spec.snapshot_dir)], server_factory=_factory)
    assert rc == 0
    assert events == ["bind", "signal_install", "ready_before_serve", "serve_forever", "server_close"]
    assert signal.SIGINT in installed_sigs


def test_cli_signal_shutdown_latches_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """P0: Shutdown signal (SIGTERM/SIGINT on POSIX, SIGBREAK/SIGINT on Windows) latches once, calls server.shutdown() on a daemon thread, restores handlers, and exits 0."""
    spec = _vits_spec(tmp_path)
    monkeypatch.setattr(cli, "resolve_model", lambda m, backend="auto": spec)
    monkeypatch.setattr(cli, "load_backend", lambda s: object())

    fake_sigbreak = 21
    monkeypatch.setattr(signal, "SIGBREAK", fake_sigbreak, raising=False)

    registered: dict[int, Any] = {}
    restored: list[int] = []
    prior_sentinel = object()

    def _fake_signal(signum: int, handler: Any) -> Any:
        if handler is prior_sentinel:
            restored.append(signum)
            return registered.get(signum)
        registered[signum] = handler
        return prior_sentinel

    monkeypatch.setattr(signal, "signal", _fake_signal)

    shutdown_threads: list[tuple[threading.Thread, bool]] = []
    stop_event = threading.Event()
    closed = False

    class _BlockingServer:
        server_port = 51234

        def serve_forever(self) -> None:
            # Fire the installed stop handler twice to verify latching
            handler = registered[signal.SIGTERM]
            handler(signal.SIGTERM, None)
            handler(signal.SIGTERM, None)
            assert stop_event.wait(timeout=2.0), "server.shutdown() was not called"

        def shutdown(self) -> None:
            t = threading.current_thread()
            shutdown_threads.append((t, t.daemon))
            stop_event.set()

        def server_close(self) -> None:
            nonlocal closed
            closed = True

    rc = cli.main(["--model", str(spec.snapshot_dir)], server_factory=lambda s, b, p: _BlockingServer())
    assert rc == 0
    assert signal.SIGINT in registered
    assert signal.SIGTERM in registered
    assert fake_sigbreak in registered
    assert len(shutdown_threads) == 1
    assert shutdown_threads[0][0] is not threading.main_thread()
    assert shutdown_threads[0][1] is True
    assert set(restored) >= {signal.SIGINT, signal.SIGTERM, fake_sigbreak}
    assert closed is True


def test_load_backend_redirects_python_stdout_for_direct_callers(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """P0: Direct calls to load_backend redirect Python stdout from noisy ML loaders to stderr."""

    def _noisy_load(path: str) -> Any:
        print("noisy-loader-stdout")
        return object()

    fake_utils = types.ModuleType("mlx_audio.tts.utils")
    fake_utils.load_model = _noisy_load  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mlx_audio", types.ModuleType("mlx_audio"))
    monkeypatch.setitem(sys.modules, "mlx_audio.tts", types.ModuleType("mlx_audio.tts"))
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", fake_utils)

    backend = load_backend(_qwen_spec(tmp_path, backend="mlx-audio"))
    assert isinstance(backend, MlxAudioBackend)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "noisy-loader-stdout" in captured.err


def test_cli_subprocess_isolates_native_fd1_and_python_stdout_noise(tmp_path: Path) -> None:
    """P0: Subprocess pipe proof that BOTH native os.write(1, ...) and Python print(...) during load and serving go to stderr while stdout emits ONLY READY."""
    snap = _make_snapshot(
        tmp_path / "subproc-qwen",
        {
            "model_type": "qwen3_tts",
            "tts_model_type": "custom_voice",
            "talker_config": {"spk_id": {"ryan": 0}},
        },
    )
    child_script = (
        "import os, sys, types\n"
        "from scenevoice_hf_tts import cli\n"
        "fake_utils = types.ModuleType('mlx_audio.tts.utils')\n"
        "def _load_model(path):\n"
        "    os.write(1, b'native-fd1-noise-load\\n')\n"
        "    print('python-stdout-noise-load', flush=True)\n"
        "    return object()\n"
        "fake_utils.load_model = _load_model\n"
        "sys.modules['mlx_audio'] = types.ModuleType('mlx_audio')\n"
        "sys.modules['mlx_audio.tts'] = types.ModuleType('mlx_audio.tts')\n"
        "sys.modules['mlx_audio.tts.utils'] = fake_utils\n"
        "class _FakeServer:\n"
        "    server_port = 54321\n"
        "    def serve_forever(self):\n"
        "        os.write(1, b'native-fd1-noise\\n')\n"
        "        print('python-stdout-noise', flush=True)\n"
        "    def shutdown(self): pass\n"
        "    def server_close(self): pass\n"
        "raise SystemExit(cli.main(['--model', sys.argv[1], '--backend', 'mlx-audio'], "
        "server_factory=lambda s, b, p: _FakeServer()))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", child_script, str(snap)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr!r}"
    assert proc.stdout == "READY http://127.0.0.1:54321\n"
    assert "native-fd1-noise-load" in proc.stderr
    assert "python-stdout-noise-load" in proc.stderr
    assert "native-fd1-noise" in proc.stderr
    assert "python-stdout-noise" in proc.stderr


@pytest.mark.parametrize(
    ("model_kind", "backend_name", "required_pkgs", "expected_speakers", "expected_instructions"),
    [
        pytest.param("qwen", "mlx-audio", ("mlx_audio",), ["aiden", "ryan"], True, id="qwen-mlx-audio"),
        pytest.param("qwen", "qwen-tts", ("qwen_tts",), ["aiden", "ryan"], True, id="qwen-qwen-tts"),
        pytest.param("vits", "transformers", ("transformers", "torch"), ["default"], False, id="vits-transformers"),
    ],
)
def test_p0_cli_check_emits_offline_json_without_loading_backend_or_starting_server(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    model_kind: str,
    backend_name: str,
    required_pkgs: tuple[str, ...],
    expected_speakers: list[str],
    expected_instructions: bool,
) -> None:
    """P0: --check isolates stdout, checks top-level backend packages via find_spec without loading weights or starting the server, and emits one JSON line."""
    spec = _vits_spec(tmp_path) if model_kind == "vits" else _qwen_spec(tmp_path, backend=backend_name)
    find_spec_calls: list[str] = []

    def _fake_find_spec(name: str, package: str | None = None) -> object:
        find_spec_calls.append(name)
        assert "." not in name, f"find_spec must only query top-level packages, got {name!r}"
        return object() if name in required_pkgs else None

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setattr(cli, "load_backend", lambda s: (_ for _ in ()).throw(AssertionError("load_backend must not run in --check")))

    def _no_server(s: ModelSpec, b: Any, port: int) -> Any:
        raise AssertionError("server_factory must not run in --check")

    rc = cli.main(["--model", str(spec.snapshot_dir), "--backend", backend_name, "--check"], server_factory=_no_server)
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    out_lines = captured.out.splitlines()
    assert len(out_lines) == 1
    assert json.loads(out_lines[0]) == {
        "ok": True,
        "model": spec.snapshot_dir.name,
        "backend": backend_name,
        "speakers": expected_speakers,
        "supports_instructions": expected_instructions,
    }
    for pkg in required_pkgs:
        assert pkg in find_spec_calls


@pytest.mark.parametrize(
    ("case", "backend_name", "missing_pkg"),
    [
        pytest.param("resolve", "auto", None, id="resolve-error"),
        pytest.param("pkg", "mlx-audio", "mlx_audio", id="missing-mlx-audio"),
        pytest.param("pkg", "qwen-tts", "qwen_tts", id="missing-qwen-tts"),
        pytest.param("pkg", "transformers", "transformers", id="missing-transformers"),
        pytest.param("pkg", "transformers", "torch", id="missing-torch"),
    ],
)
def test_p1_cli_check_exits_one_with_single_line_stderr_on_resolve_or_missing_backend_pkg(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    case: str,
    backend_name: str,
    missing_pkg: str | None,
) -> None:
    """P1: --check exits 1 with an actionable single-line error on stderr and empty stdout when resolve_model fails or a required backend package is missing."""
    if case == "resolve":
        model_arg = str(tmp_path / "does-not-exist")
    else:
        spec = _vits_spec(tmp_path) if backend_name == "transformers" else _qwen_spec(tmp_path, backend=backend_name)
        model_arg = str(spec.snapshot_dir)

        def _fake_find_spec(name: str, package: str | None = None) -> object:
            return None if name == missing_pkg else object()

        monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)

    rc = cli.main(["--model", model_arg, "--backend", backend_name, "--check"])
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    err_lines = [line for line in captured.err.splitlines() if line.strip()]
    assert len(err_lines) == 1
    assert err_lines[0].startswith("error: ")
    assert "Traceback" not in captured.err
    if missing_pkg is not None:
        assert missing_pkg in err_lines[0]


@pytest.mark.parametrize("fail_on", ["flush", "close"])
@pytest.mark.parametrize("exc_cls", [BrokenPipeError, OSError])
def test_p0_cli_broken_pipe_on_ready_out_restores_fd1_without_traceback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fail_on: str,
    exc_cls: type[OSError],
) -> None:
    """P0: BrokenPipeError or OSError on ready_out.flush()/close() when parent closes stdout pipe does not raise an unhandled traceback or skip OS fd-1 restoration."""
    spec = _vits_spec(tmp_path)
    monkeypatch.setattr(cli, "resolve_model", lambda m, backend="auto": spec)
    monkeypatch.setattr(cli, "load_backend", lambda s: object())

    dup_returns = [201, 202]
    dup2_calls: list[tuple[int, int]] = []
    closed_fds: list[int] = []

    class _FakeStdStream:
        def __init__(self, fd: int) -> None:
            self._fd = fd
            self.writes: list[str] = []

        def fileno(self) -> int:
            return self._fd

        def write(self, data: str) -> int:
            self.writes.append(data)
            return len(data)

        def flush(self) -> None:
            return None

    class _BrokenPipeReadyOut:
        def __init__(self) -> None:
            self.writes: list[str] = []
            self.flush_calls = 0
            self.close_called = False

        def write(self, data: str) -> int:
            self.writes.append(data)
            return len(data)

        def flush(self) -> None:
            self.flush_calls += 1
            # 1st flush is after READY write; 2nd flush is in finally after parent closed pipe
            if fail_on == "flush" and self.flush_calls >= 2:
                raise exc_cls("parent closed stdout pipe")

        def close(self) -> None:
            self.close_called = True
            if fail_on == "close":
                raise exc_cls("parent closed stdout pipe")

    fake_stdout = _FakeStdStream(101)
    fake_stderr = _FakeStdStream(102)
    ready_stream = _BrokenPipeReadyOut()

    monkeypatch.setattr(cli.sys, "stdout", fake_stdout)
    monkeypatch.setattr(cli.sys, "stderr", fake_stderr)
    monkeypatch.setattr(cli.os, "dup", lambda fd: dup_returns.pop(0))
    monkeypatch.setattr(cli.os, "dup2", lambda src, dst: dup2_calls.append((src, dst)))
    monkeypatch.setattr(cli.os, "close", lambda fd: closed_fds.append(fd))
    monkeypatch.setattr(cli.os, "fdopen", lambda fd, *a, **k: ready_stream)

    class _FakeServer:
        server_port = 43210

        def serve_forever(self) -> None:
            return None

        def shutdown(self) -> None:
            return None

        def server_close(self) -> None:
            return None

    rc = cli.main(["--model", str(spec.snapshot_dir), "--port", "0"], server_factory=lambda s, b, p: _FakeServer())
    assert rc == 0
    assert ready_stream.writes == ["READY http://127.0.0.1:43210\n"]
    assert ready_stream.close_called is True
    assert dup2_calls == [(102, 101), (201, 101)]
    assert closed_fds == [201]


def _make_kokoro_snapshot(snap_dir: Path, *, files: tuple[str, ...]) -> Path:
    return _make_snapshot(
        snap_dir,
        {
            "multispeaker": True,
            "istftnet": {"upsample_rates": [10, 6]},
            "plbert": {"hidden_size": 768},
            "vocab": {"a": 1, "b": 2},
        },
        files=files,
    )


def _install_synthetic_spacy_dist(
    site_dir: Path,
    *,
    name: str = "en_core_web_sm",
    meta: dict[str, Any] | str | None = None,
    write_meta: bool = True,
) -> Path:
    site_dir.mkdir(parents=True, exist_ok=True)
    dist_info = site_dir / f"{name}-3.8.0.dist-info"
    dist_info.mkdir(parents=True, exist_ok=True)
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: 3.8.0\n",
        encoding="utf-8",
    )
    pkg_dir = site_dir / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text("# synthetic spacy model\n", encoding="utf-8")
    if write_meta:
        payload = (
            meta
            if meta is not None
            else {"lang": "en", "name": "core_web_sm", "spacy_version": ">=3.8.0,<3.9.0"}
        )
        text = payload if isinstance(payload, str) else json.dumps(payload)
        (pkg_dir / "meta.json").write_text(text, encoding="utf-8")
    return site_dir


def test_p0_cli_check_kokoro_pytorch_and_mlx_requirements_and_non_english(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """P0 / P2 security (WS66-B1 offline spaCy guard): --check validates kokoro+torch for PyTorch Kokoro, mlx_audio+misaki for MLX Kokoro, requires installed en_core_web_sm only when a*/b* speakers are present, and imports zero ML/spacy modules."""
    site = _install_synthetic_spacy_dist(tmp_path / "site")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.delitem(sys.modules, "en_core_web_sm", raising=False)
    monkeypatch.delitem(sys.modules, "spacy", raising=False)
    importlib.invalidate_caches()

    real_find_spec = importlib.util.find_spec
    available_pkgs: set[str] = {"kokoro", "torch", "mlx_audio", "misaki"}
    queried: list[str] = []

    def _fake_find_spec(name: str, package: str | None = None) -> Any:
        queried.append(name)
        assert "." not in name, f"find_spec must only query top-level packages, got {name!r}"
        if name == "en_core_web_sm":
            return real_find_spec(name, package)
        return object() if name in available_pkgs else None

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setattr(
        cli,
        "load_backend",
        lambda s: (_ for _ in ()).throw(AssertionError("load_backend must not run in --check")),
    )

    # 1. PyTorch Kokoro with English speaker passes with synthetic dist & zero ML/spacy imports
    pt_snap = _make_kokoro_snapshot(tmp_path / "kokoro-pt", files=("kokoro-v1_0.pth", "voices/af_heart.pt"))
    rc = cli.main(["--model", str(pt_snap), "--backend", "kokoro", "--check"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert captured.err == ""
    assert json.loads(captured.out.strip()) == {
        "ok": True,
        "model": "kokoro-pt",
        "backend": "kokoro",
        "speakers": ["af_heart"],
        "supports_instructions": False,
    }
    assert "kokoro" in queried and "torch" in queried
    for forbidden in ("spacy", "kokoro", "torch", "en_core_web_sm"):
        assert forbidden not in sys.modules

    # 2. Missing kokoro or torch fails --check cleanly
    available_pkgs.remove("kokoro")
    rc = cli.main(["--model", str(pt_snap), "--backend", "kokoro", "--check"])
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert "kokoro" in captured.err
    available_pkgs.add("kokoro")

    # 3. MLX Kokoro requires misaki in addition to mlx_audio
    mlx_snap = _make_kokoro_snapshot(tmp_path / "kokoro-mlx", files=("model.safetensors", "voices/bf_emma.safetensors"))
    rc = cli.main(["--model", str(mlx_snap), "--backend", "mlx-audio", "--check"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert json.loads(captured.out.strip())["backend"] == "mlx-audio"
    assert "misaki" in queried

    available_pkgs.remove("misaki")
    rc = cli.main(["--model", str(mlx_snap), "--backend", "mlx-audio", "--check"])
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert "misaki" in captured.err
    available_pkgs.add("misaki")

    # 4. Non-English-only cached speakers (e.g. jf_alpha) succeed without en_core_web_sm
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != str(site)])
    importlib.invalidate_caches()
    jp_snap = _make_kokoro_snapshot(tmp_path / "kokoro-jp", files=("kokoro-v1_0.pth", "voices/jf_alpha.pt"))
    rc = cli.main(["--model", str(jp_snap), "--backend", "kokoro", "--check"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert json.loads(captured.out.strip())["speakers"] == ["jf_alpha"]


@pytest.mark.parametrize(
    "case",
    [
        pytest.param("missing-dist", id="missing-dist"),
        pytest.param("cwd-decoy-only", id="cwd-decoy-without-dist"),
        pytest.param("cwd-decoy-shadowing-dist", id="cwd-decoy-shadowing-installed-dist"),
        pytest.param("dist-missing-meta", id="installed-dist-missing-meta-json"),
        pytest.param("dist-invalid-meta", id="installed-dist-invalid-meta-json"),
    ],
)
def test_security_cli_check_spacy_en_core_web_sm_decoy_and_invalid_meta_rejected(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    case: str,
) -> None:
    """P2 security (WS66-B1 offline spaCy guard): --check rejects missing en_core_web_sm, cwd decoy files (alone or shadowing an installed dist), and installed dists with missing/invalid meta.json."""
    clean_sys_path = [p for p in sys.path if not (Path(p) / "en_core_web_sm").exists()]
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()

    if case == "cwd-decoy-only":
        (cwd_dir / "en_core_web_sm.py").write_text("# decoy\n", encoding="utf-8")
        new_path = [str(cwd_dir), *clean_sys_path]
    elif case == "cwd-decoy-shadowing-dist":
        site = _install_synthetic_spacy_dist(tmp_path / "site")
        (cwd_dir / "en_core_web_sm.py").write_text("# shadowing decoy\n", encoding="utf-8")
        new_path = [str(cwd_dir), str(site), *clean_sys_path]
    elif case == "dist-missing-meta":
        site = _install_synthetic_spacy_dist(tmp_path / "site", write_meta=False)
        new_path = [str(site), *clean_sys_path]
    elif case == "dist-invalid-meta":
        site = _install_synthetic_spacy_dist(
            tmp_path / "site",
            meta={"lang": "xx", "name": "wrong", "spacy_version": ""},
        )
        new_path = [str(site), *clean_sys_path]
    else:
        new_path = clean_sys_path

    monkeypatch.setattr(sys, "path", new_path)
    monkeypatch.delitem(sys.modules, "en_core_web_sm", raising=False)
    importlib.invalidate_caches()

    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, package: str | None = None) -> Any:
        if name == "en_core_web_sm":
            return real_find_spec(name, package)
        return object()

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)

    pt_snap = _make_kokoro_snapshot(tmp_path / "kokoro-en", files=("kokoro-v1_0.pth", "voices/af_heart.pt"))
    rc = cli.main(["--model", str(pt_snap), "--backend", "kokoro", "--check"])
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert "en_core_web_sm" in captured.err
    assert "Traceback" not in captured.err


# ---------------------------------------------------------------------------
# KokoroBackend & MlxAudioBackend Kokoro (Slice B: P0/P1 & named security)
# ---------------------------------------------------------------------------


def _kokoro_pt_spec(
    tmp_path: Path,
    *,
    speakers: tuple[str, ...] = ("af_heart", "bf_emma", "jf_alpha"),
    weight_file: str = "kokoro-v1_0.pth",
    name: str = "kokoro-pt-snap",
) -> ModelSpec:
    files = (weight_file, *(f"voices/{s}.pt" for s in speakers))
    snap = _make_kokoro_snapshot(tmp_path / name, files=files)
    return ModelSpec(
        model_id="hexgrad/Kokoro-82M",
        snapshot_dir=snap,
        backend="kokoro",
        model_type="kokoro",
        speakers=speakers,
        speaker_map=None,
        supports_instructions=False,
        weight_file=weight_file,
    )


def _kokoro_mlx_spec(
    tmp_path: Path,
    *,
    speakers: tuple[str, ...] = ("af_heart", "jf_alpha"),
    name: str = "kokoro-mlx-snap",
) -> ModelSpec:
    files = ("model.safetensors", *(f"voices/{s}.safetensors" for s in speakers))
    snap = _make_kokoro_snapshot(tmp_path / name, files=files)
    return ModelSpec(
        model_id="mlx-community/Kokoro-82M-bf16",
        snapshot_dir=snap,
        backend="mlx-audio",
        model_type="kokoro",
        speakers=speakers,
        speaker_map=None,
        supports_instructions=False,
        weight_file=None,
    )


class _FakeCudaGradTensor:
    """Tensor double that fails if .numpy() or .tolist() is called before .detach().cpu()."""

    def __init__(self, data: list[float]) -> None:
        self._data = data
        self._detached = False
        self._on_cpu = False
        self._is_float = False
        self.steps: list[str] = []

    def detach(self) -> _FakeCudaGradTensor:
        self._detached = True
        self.steps.append("detach")
        return self

    def cpu(self) -> _FakeCudaGradTensor:
        self._on_cpu = True
        self.steps.append("cpu")
        return self

    def float(self) -> _FakeCudaGradTensor:
        self._is_float = True
        self.steps.append("float")
        return self

    def numpy(self) -> np.ndarray:
        if not self._detached or not self._on_cpu or not self._is_float:
            raise RuntimeError("Can't call numpy() on CUDA/grad tensor without .detach().cpu().float()")
        self.steps.append("numpy")
        return np.array(self._data, dtype=np.float32)

    def tolist(self) -> list[float]:
        if not self._detached or not self._on_cpu or not self._is_float:
            raise RuntimeError("Can't call tolist() on CUDA/grad tensor without .detach().cpu().float()")
        self.steps.append("tolist")
        return list(self._data)


@pytest.mark.parametrize(("cuda_available", "expected_device"), [(False, "cpu"), (True, "cuda")])
def test_p0_kokoro_load_sets_offline_env_passes_paths_and_selects_device(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    cuda_available: bool,
    expected_device: str,
) -> None:
    """P0: load_backend dispatches backend='kokoro' to KokoroBackend.load, sets offline env before importing kokoro/torch, passes repo_id/config/model, and calls .to(device).eval()."""
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)

    import_env: dict[str, tuple[str | None, str | None]] = {}
    kmodel_calls: list[dict[str, Any]] = []
    lifecycle: list[str] = []

    class _FakeKModel:
        def __init__(self, **kwargs: Any) -> None:
            kmodel_calls.append(kwargs)

        def to(self, device: str) -> _FakeKModel:
            lifecycle.append(f"to:{device}")
            return self

        def eval(self) -> _FakeKModel:
            lifecycle.append("eval")
            return self

    fake_modules: dict[str, dict[str, Any]] = {
        "kokoro": {"KModel": _FakeKModel, "KPipeline": object},
        "torch": {
            "load": lambda *a, **k: {"state": 1},
            "cuda": types.SimpleNamespace(is_available=lambda: cuda_available),
        },
    }
    for name in list(fake_modules):
        monkeypatch.delitem(sys.modules, name, raising=False)

    finder = _RecordingFinder(fake_modules, import_env)
    monkeypatch.setattr(sys, "meta_path", [finder, *sys.meta_path])

    spec = _kokoro_pt_spec(tmp_path)
    try:
        backend = load_backend(spec)
    finally:
        for name in fake_modules:
            sys.modules.pop(name, None)

    assert isinstance(backend, KokoroBackend)
    assert import_env.get("kokoro") == ("1", "1")
    assert import_env.get("torch") == ("1", "1")
    assert kmodel_calls == [
        {
            "repo_id": "hexgrad/Kokoro-82M",
            "config": str(spec.snapshot_dir / "config.json"),
            "model": str(spec.snapshot_dir / "kokoro-v1_0.pth"),
        }
    ]
    assert lifecycle == [f"to:{expected_device}", "eval"]


def test_security_kokoro_weights_only_guard_enforces_true_refuses_false_and_restores(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """P2 security (narrow weights_only=True boundary): KokoroBackend.load forces weights_only=True, defaults map_location='cpu' only when omitted, refuses falsy weights_only with BackendError, and restores torch.load in finally."""
    recorded_loads: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    mode: dict[str, str] = {"case": "default-cpu"}

    def _orig_torch_load(*args: Any, **kwargs: Any) -> Any:
        recorded_loads.append((args, dict(kwargs)))
        return {"ok": True}

    fake_torch = types.ModuleType("torch")
    fake_torch.load = _orig_torch_load  # type: ignore[attr-defined]
    fake_torch.cuda = types.SimpleNamespace(is_available=lambda: False)  # type: ignore[attr-defined]

    class _FakeKModel:
        def __init__(self, *, repo_id: str, config: str, model: str) -> None:
            if mode["case"] == "default-cpu":
                fake_torch.load(model)
            elif mode["case"] == "positional-map":
                fake_torch.load(model, "cuda:0")
            elif mode["case"] == "kwarg-map":
                fake_torch.load(model, map_location="mps")
            elif mode["case"] == "explicit-false":
                fake_torch.load(model, weights_only=False)
            elif mode["case"] == "explicit-none":
                fake_torch.load(model, weights_only=None)
            elif mode["case"] == "boom":
                raise RuntimeError("corrupt checkpoint")

        def to(self, device: str) -> _FakeKModel:
            return self

        def eval(self) -> _FakeKModel:
            return self

    fake_kokoro = types.ModuleType("kokoro")
    fake_kokoro.KModel = _FakeKModel  # type: ignore[attr-defined]
    fake_kokoro.KPipeline = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "kokoro", fake_kokoro)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    spec = _kokoro_pt_spec(tmp_path)

    # Positive control 1: omitted map_location defaults to "cpu" and forces weights_only=True
    mode["case"] = "default-cpu"
    backend = KokoroBackend.load(spec)
    assert isinstance(backend, KokoroBackend)
    assert recorded_loads == [((str(spec.snapshot_dir / "kokoro-v1_0.pth"),), {"weights_only": True, "map_location": "cpu"})]
    assert fake_torch.load is _orig_torch_load

    # Positive control 2: positional map_location is not duplicated into kwargs
    mode["case"] = "positional-map"
    KokoroBackend.load(spec)
    assert recorded_loads[-1] == ((str(spec.snapshot_dir / "kokoro-v1_0.pth"), "cuda:0"), {"weights_only": True})
    assert fake_torch.load is _orig_torch_load

    # Positive control 3: keyword map_location is preserved
    mode["case"] = "kwarg-map"
    KokoroBackend.load(spec)
    assert recorded_loads[-1] == ((str(spec.snapshot_dir / "kokoro-v1_0.pth"),), {"map_location": "mps", "weights_only": True})
    assert fake_torch.load is _orig_torch_load

    # Negative: falsy weights_only (False / None) raises BackendError without calling orig_load, and restores torch.load
    before_count = len(recorded_loads)
    for bad_case in ("explicit-false", "explicit-none"):
        mode["case"] = bad_case
        with pytest.raises(BackendError):
            KokoroBackend.load(spec)
        assert fake_torch.load is _orig_torch_load
    assert len(recorded_loads) == before_count

    # Exception inside KModel also restores torch.load in finally
    mode["case"] = "boom"
    with pytest.raises(BackendError):
        KokoroBackend.load(spec)
    assert fake_torch.load is _orig_torch_load


def test_p0_kokoro_synthesize_caches_pipeline_and_voice_normalizes_cuda_grad_tensor_and_concats(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """P0: KokoroBackend.synthesize matches speaker case-insensitively, caches KPipeline per lang_code sharing one KModel, loads voices/<canonical>.pt with weights_only=True (cached), normalizes CUDA/grad tensors via .detach().cpu().float().numpy(), concatenates Result.audio and 3-tuple chunks, returns 24 kHz, and ignores instructions."""
    site = _install_synthetic_spacy_dist(tmp_path / "site")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.delitem(sys.modules, "en_core_web_sm", raising=False)
    importlib.invalidate_caches()

    spec = _kokoro_pt_spec(tmp_path)
    shared_model = object()
    pipeline_inits: list[dict[str, Any]] = []
    pipeline_calls: list[dict[str, Any]] = []
    torch_loads: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    tensor1 = _FakeCudaGradTensor([0.1, 0.2])
    tensor2 = _FakeCudaGradTensor([0.3, -0.4])

    class _FakeKPipeline:
        def __init__(self, *, lang_code: str, repo_id: str, model: Any) -> None:
            self.lang_code = lang_code
            pipeline_inits.append({"lang_code": lang_code, "repo_id": repo_id, "model": model})

        def __call__(self, text: str, *, voice: Any, split_pattern: str) -> list[Any]:
            pipeline_calls.append({"lang": self.lang_code, "text": text, "voice": voice, "split_pattern": split_pattern})
            if self.lang_code == "a":
                return [
                    types.SimpleNamespace(audio=tensor1),
                    types.SimpleNamespace(audio=None),
                    ("gs", "ps", tensor2),
                ]
            return [("gs", "ps", np.array([0.5], dtype=np.float32))]

    voice_tokens: dict[str, object] = {}

    def _fake_torch_load(*args: Any, **kwargs: Any) -> Any:
        torch_loads.append((args, dict(kwargs)))
        token = object()
        voice_tokens[args[0]] = token
        return token

    fake_torch = types.SimpleNamespace(load=_fake_torch_load)
    backend = KokoroBackend(spec, shared_model, _FakeKPipeline, fake_torch)

    # First call (American English, uppercase input, instructions ignored)
    wav1, sr1 = backend.synthesize("Hello\nworld", "AF_HEART", instructions="Whisper softly")
    assert sr1 == 24000
    assert np.allclose(wav1, np.array([0.1, 0.2, 0.3, -0.4], dtype=np.float32))
    assert tensor1.steps == ["detach", "cpu", "float", "numpy"]
    assert tensor2.steps == ["detach", "cpu", "float", "numpy"]

    # Second call same voice/lang reuses cached KPipeline and cached voice tensor
    wav2, sr2 = backend.synthesize("Again", "af_heart")
    assert sr2 == 24000
    assert len(wav2) == 4

    # Third call different lang_code ('b') creates second KPipeline sharing the exact same KModel
    wav3, sr3 = backend.synthesize("British", "bf_emma")
    assert sr3 == 24000
    assert np.allclose(wav3, np.array([0.5], dtype=np.float32))

    assert len(pipeline_inits) == 2
    assert pipeline_inits[0] == {"lang_code": "a", "repo_id": "hexgrad/Kokoro-82M", "model": shared_model}
    assert pipeline_inits[1] == {"lang_code": "b", "repo_id": "hexgrad/Kokoro-82M", "model": shared_model}
    assert len(torch_loads) == 2
    assert torch_loads[0] == ((str(spec.snapshot_dir / "voices" / "af_heart.pt"),), {"map_location": "cpu", "weights_only": True})
    assert torch_loads[1] == ((str(spec.snapshot_dir / "voices" / "bf_emma.pt"),), {"map_location": "cpu", "weights_only": True})
    assert pipeline_calls[0]["voice"] is voice_tokens[str(spec.snapshot_dir / "voices" / "af_heart.pt")]
    assert pipeline_calls[0]["split_pattern"] == r"\n+"
    assert pipeline_calls[1]["voice"] is pipeline_calls[0]["voice"]


def test_p1_kokoro_synthesize_falls_back_to_tolist_without_numpy_and_errors_on_unknown_voice_or_empty(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """P1: KokoroBackend falls back to .detach().cpu().float().tolist() when numpy is unavailable, raises BadRequestError on unknown voice, and raises BackendError on empty output."""
    spec = _kokoro_pt_spec(tmp_path, speakers=("jf_alpha",))
    tensor = _FakeCudaGradTensor([0.25, -0.25])
    chunks_to_return: list[Any] = [types.SimpleNamespace(audio=tensor)]

    class _FakeKPipeline:
        def __init__(self, **kwargs: Any) -> None:
            pass

        def __call__(self, text: str, **kwargs: Any) -> list[Any]:
            return list(chunks_to_return)

    fake_torch = types.SimpleNamespace(load=lambda *a, **k: object())
    backend = KokoroBackend(spec, object(), _FakeKPipeline, fake_torch)

    # Unknown voice -> BadRequestError listing speakers
    with pytest.raises(BadRequestError) as exc_info:
        backend.synthesize("Hi", "unknown_voice")
    assert "jf_alpha" in str(exc_info.value)

    # No-numpy fallback uses .detach().cpu().float().tolist()
    real_import_module = backends.importlib.import_module
    monkeypatch.setattr(
        backends.importlib,
        "import_module",
        lambda name, package=None: (_ for _ in ()).throw(ModuleNotFoundError("no numpy"))
        if name == "numpy"
        else real_import_module(name, package),
    )
    wav, sr = backend.synthesize("Konichiwa", "jf_alpha")
    assert sr == 24000
    assert list(wav) == pytest.approx([0.25, -0.25])
    assert tensor.steps == ["detach", "cpu", "float", "tolist"]

    # Empty output -> BackendError
    chunks_to_return.clear()
    with pytest.raises(BackendError):
        backend.synthesize("Empty", "jf_alpha")


def test_security_kokoro_spacy_en_core_web_sm_guard_blocks_missing_or_decoy_and_allows_non_english(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """P2 security (WS66-B1 offline spaCy guard): KokoroBackend.synthesize rejects English (a/b) voices when en_core_web_sm is missing or only a cwd decoy exists before ever touching KPipeline, while allowing non-English voices without en_core_web_sm."""
    clean_sys_path = [p for p in sys.path if not (Path(p) / "en_core_web_sm").exists()]
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    (cwd_dir / "en_core_web_sm.py").write_text("# decoy\n", encoding="utf-8")
    monkeypatch.setattr(sys, "path", [str(cwd_dir), *clean_sys_path])
    monkeypatch.delitem(sys.modules, "en_core_web_sm", raising=False)
    importlib.invalidate_caches()

    spec = _kokoro_pt_spec(tmp_path, speakers=("af_heart", "bf_emma", "jf_alpha"))
    pipeline_langs: list[str] = []

    class _RecordingPipeline:
        def __init__(self, *, lang_code: str, repo_id: str, model: Any) -> None:
            pipeline_langs.append(lang_code)

        def __call__(self, text: str, **kwargs: Any) -> list[Any]:
            return [types.SimpleNamespace(audio=np.array([0.1, -0.1], dtype=np.float32))]

    fake_torch = types.SimpleNamespace(load=lambda *a, **k: object())
    backend = KokoroBackend(spec, object(), _RecordingPipeline, fake_torch)

    # English voices blocked before KPipeline is ever constructed
    for voice in ("af_heart", "bf_emma"):
        with pytest.raises(BackendError) as exc_info:
            backend.synthesize("Hello", voice)
        assert "en_core_web_sm" in str(exc_info.value)
    assert pipeline_langs == []

    # Non-English voice allowed without en_core_web_sm
    wav, sr = backend.synthesize("Konnichiwa", "jf_alpha")
    assert sr == 24000
    assert len(wav) == 2
    assert pipeline_langs == ["j"]

    # Positive control: valid installed en_core_web_sm dist unblocks English
    site = _install_synthetic_spacy_dist(tmp_path / "site")
    monkeypatch.setattr(sys, "path", [str(site), *clean_sys_path])
    importlib.invalidate_caches()
    wav_en, sr_en = backend.synthesize("Hello", "af_heart")
    assert sr_en == 24000
    assert len(wav_en) == 2
    assert pipeline_langs == ["j", "a"]


def test_security_kokoro_spacy_download_trap_blocks_runtime_download_and_restores(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """P2 security (WS66-B1 defense-in-depth offline spaCy guard): _guard_spacy_no_download intercepts spacy.cli.download inside KPipeline for English voices, raises BackendError locally, and restores spacy.cli.download in finally."""
    site = _install_synthetic_spacy_dist(tmp_path / "site")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.delitem(sys.modules, "en_core_web_sm", raising=False)
    importlib.invalidate_caches()

    underlying_called = False

    def _orig_download(*args: Any, **kwargs: Any) -> None:
        nonlocal underlying_called
        underlying_called = True

    fake_spacy = types.ModuleType("spacy")
    fake_spacy_cli = types.ModuleType("spacy.cli")
    fake_spacy_cli.download = _orig_download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "spacy", fake_spacy)
    monkeypatch.setitem(sys.modules, "spacy.cli", fake_spacy_cli)

    class _DownloadingPipeline:
        def __init__(self, *, lang_code: str, repo_id: str, model: Any) -> None:
            fake_spacy_cli.download("en_core_web_sm")

    spec = _kokoro_pt_spec(tmp_path, speakers=("af_heart",))
    backend = KokoroBackend(spec, object(), _DownloadingPipeline, types.SimpleNamespace(load=lambda *a, **k: object()))

    with pytest.raises(BackendError) as exc_info:
        backend.synthesize("Hello", "af_heart")
    assert "download" in str(exc_info.value).lower()
    assert underlying_called is False
    assert fake_spacy_cli.download is _orig_download


def test_p0_mlx_kokoro_load_and_synthesize_passes_model_type_voice_path_and_lang_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """P0: MlxAudioBackend.load passes model_type='kokoro' only for Kokoro; synthesize matches speaker, checks voices/<canonical>.safetensors, passes voice path and lang_code to model.generate, and ignores instructions."""
    site = _install_synthetic_spacy_dist(tmp_path / "site")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.delitem(sys.modules, "en_core_web_sm", raising=False)
    importlib.invalidate_caches()

    load_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    generate_calls: list[dict[str, Any]] = []

    class _FakeMlxKokoroModel:
        sample_rate = 24000

        def generate(self, **kwargs: Any) -> list[Any]:
            generate_calls.append(kwargs)
            return [types.SimpleNamespace(audio=np.array([0.2, -0.2], dtype=np.float32), sample_rate=24000)]

    def _fake_load_model(*args: Any, **kwargs: Any) -> Any:
        load_calls.append((args, dict(kwargs)))
        return _FakeMlxKokoroModel()

    fake_utils = types.ModuleType("mlx_audio.tts.utils")
    fake_utils.load_model = _fake_load_model  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mlx_audio", types.ModuleType("mlx_audio"))
    monkeypatch.setitem(sys.modules, "mlx_audio.tts", types.ModuleType("mlx_audio.tts"))
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", fake_utils)

    # Kokoro calls load_model(path, model_type="kokoro")
    mlx_spec = _kokoro_mlx_spec(tmp_path)
    backend = load_backend(mlx_spec)
    assert isinstance(backend, MlxAudioBackend)
    assert load_calls[-1] == ((str(mlx_spec.snapshot_dir),), {"model_type": "kokoro"})

    # Qwen still calls load_model(path) with no model_type kwarg
    qwen_spec = _qwen_spec(tmp_path, backend="mlx-audio")
    load_backend(qwen_spec)
    assert load_calls[-1] == ((str(qwen_spec.snapshot_dir),), {})

    # Synthesize with case-insensitive speaker, instructions ignored
    wav, sr = backend.synthesize("Hello MLX", "AF_HEART", instructions="ignored")
    assert sr == 24000
    assert np.allclose(wav, np.array([0.2, -0.2], dtype=np.float32))
    assert generate_calls == [
        {
            "text": "Hello MLX",
            "voice": str(mlx_spec.snapshot_dir / "voices" / "af_heart.safetensors"),
            "lang_code": "a",
        }
    ]

    # Unknown voice -> BadRequestError
    with pytest.raises(BadRequestError) as exc_info:
        backend.synthesize("Hi", "nonexistent")
    assert "af_heart" in str(exc_info.value)

    # Missing voice .safetensors file -> BackendError before generate
    (mlx_spec.snapshot_dir / "voices" / "af_heart.safetensors").unlink()
    with pytest.raises(BackendError):
        backend.synthesize("Hi", "af_heart")
    assert len(generate_calls) == 1


def test_security_mlx_kokoro_spacy_guard_blocks_decoy_and_runtime_download(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """P2 security (WS66-B1 offline spaCy guard): MlxAudioBackend Kokoro rejects cwd en_core_web_sm.py decoy before model.generate, allows non-English without en_core_web_sm, and traps spacy.cli.download inside model.generate restoring it in finally."""
    clean_sys_path = [p for p in sys.path if not (Path(p) / "en_core_web_sm").exists()]
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    (cwd_dir / "en_core_web_sm.py").write_text("# decoy\n", encoding="utf-8")
    monkeypatch.setattr(sys, "path", [str(cwd_dir), *clean_sys_path])
    monkeypatch.delitem(sys.modules, "en_core_web_sm", raising=False)
    importlib.invalidate_caches()

    generate_calls: list[dict[str, Any]] = []
    trigger_download = {"on": False}
    underlying_called = False

    def _orig_download(*args: Any, **kwargs: Any) -> None:
        nonlocal underlying_called
        underlying_called = True

    fake_spacy = types.ModuleType("spacy")
    fake_spacy_cli = types.ModuleType("spacy.cli")
    fake_spacy_cli.download = _orig_download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "spacy", fake_spacy)
    monkeypatch.setitem(sys.modules, "spacy.cli", fake_spacy_cli)

    class _FakeModel:
        sample_rate = 24000

        def generate(self, **kwargs: Any) -> list[Any]:
            generate_calls.append(kwargs)
            if trigger_download["on"]:
                fake_spacy_cli.download("en_core_web_sm")
            return [types.SimpleNamespace(audio=np.array([0.3, -0.3], dtype=np.float32), sample_rate=24000)]

    mlx_spec = _kokoro_mlx_spec(tmp_path)
    backend = MlxAudioBackend(mlx_spec, _FakeModel())

    # Decoy rejected before model.generate is called
    with pytest.raises(BackendError) as exc_info:
        backend.synthesize("Hello", "af_heart")
    assert "en_core_web_sm" in str(exc_info.value)
    assert generate_calls == []

    # Non-English allowed without en_core_web_sm
    wav_jp, sr_jp = backend.synthesize("Konnichiwa", "jf_alpha")
    assert sr_jp == 24000
    assert len(wav_jp) == 2
    assert len(generate_calls) == 1

    # With valid en_core_web_sm dist, spacy.cli.download trap fires and restores original download
    site = _install_synthetic_spacy_dist(tmp_path / "site")
    monkeypatch.setattr(sys, "path", [str(site), *clean_sys_path])
    importlib.invalidate_caches()
    trigger_download["on"] = True

    with pytest.raises(BackendError) as trap_exc:
        backend.synthesize("Hello", "af_heart")
    assert "download" in str(trap_exc.value).lower()
    assert underlying_called is False
    assert fake_spacy_cli.download is _orig_download
