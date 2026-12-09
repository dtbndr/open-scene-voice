"""Tests for scenevoice_hf_tts.resolve (offline HF resolver, config dispatch & security gates)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from scenevoice_hf_tts.resolve import ModelSpec, ResolveError, resolve_model


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _make_snapshot(
    snap_dir: Path,
    config: dict[str, Any],
    *,
    files: tuple[str, ...] = ("model.safetensors",),
) -> Path:
    snap_dir.mkdir(parents=True, exist_ok=True)
    _write_json(snap_dir / "config.json", config)
    for rel in files:
        target = snap_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"stub")
    return snap_dir


def _make_cached_repo(
    hub_cache: Path,
    repo_id: str,
    config: dict[str, Any],
    *,
    rev: str = "abc123",
    write_ref: bool = True,
    files: tuple[str, ...] = ("model.safetensors",),
) -> Path:
    repo_dir = hub_cache / f"models--{repo_id.replace('/', '--')}"
    snap_dir = _make_snapshot(repo_dir / "snapshots" / rev, config, files=files)
    if write_ref:
        ref = repo_dir / "refs" / "main"
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_text(rev, encoding="utf-8")
    return snap_dir


def _vits_config(**extra: Any) -> dict[str, Any]:
    return {"model_type": "vits", "architectures": ["VitsModel"], **extra}


def _qwen_config(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "model_type": "qwen3_tts",
        "tts_model_type": "custom_voice",
        "talker_config": {"spk_id": {"Ryan": 0, "Aiden": 1, "ryan": 0}},
    }
    base.update(extra)
    return base


def _chatterbox_config(**extra: Any) -> dict[str, Any]:
    return {"model_type": "chatterbox", **extra}


def _kokoro_config(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "multispeaker": True,
        "istftnet": {"upsample_rates": [10, 6]},
        "plbert": {"hidden_size": 768},
        "vocab": {"a": 1, "b": 2},
    }
    base.update(extra)
    return base


def _seed_s3_tokenizer(
    hub_cache: Path,
    *,
    config: dict[str, Any] | None = None,
    files: tuple[str, ...] = ("model.safetensors",),
) -> Path:
    return _make_cached_repo(
        hub_cache,
        "mlx-community/S3TokenizerV2",
        config if config is not None else {"model_type": "s3tokenizer"},
        files=files,
    )


# --- P0 / Security: --model parsing & local path boundaries ---


@pytest.mark.parametrize(
    "model_arg",
    [
        pytest.param("https://huggingface.co/facebook/mms-tts-eng", id="hf-https-url"),
        pytest.param("https://huggingface.co/facebook/mms-tts-eng/", id="hf-https-trailing-slash"),
        pytest.param("https://hf.co/facebook/mms-tts-eng", id="hf-short-host"),
        pytest.param("facebook/mms-tts-eng", id="bare-org-repo"),
    ],
)
def test_p0_model_arg_accepts_hf_urls_and_org_repo(tmp_path: Path, model_arg: str) -> None:
    """P0: --model accepts https://huggingface.co, https://hf.co (optional trailing /), and org/repo."""
    hub = tmp_path / "hub"
    snap = _make_cached_repo(hub, "facebook/mms-tts-eng", _vits_config())
    spec = resolve_model(model_arg, environ={"HF_HUB_CACHE": str(hub)})
    assert isinstance(spec, ModelSpec)
    assert spec.model_id == "facebook/mms-tts-eng"
    assert spec.snapshot_dir == snap.resolve()
    assert spec.backend == "transformers"


@pytest.mark.parametrize(
    "bad_arg",
    [
        pytest.param("http://huggingface.co/facebook/mms-tts-eng", id="http-scheme"),
        pytest.param("https://example.com/facebook/mms-tts-eng", id="other-host"),
        pytest.param("https://user@huggingface.co/facebook/mms-tts-eng", id="userinfo-at"),
        pytest.param("https://huggingface.co/facebook/mms-tts-eng?download=1", id="query-string"),
        pytest.param("https://huggingface.co/facebook/mms-tts-eng#main", id="fragment"),
        pytest.param("https://huggingface.co/facebook\\mms-tts-eng", id="backslash"),
        pytest.param("https://huggingface.co/facebook/mms-tts-eng/resolve/main/config.json", id="extra-subpath"),
        pytest.param("https://huggingface.co/facebook/..", id="dotdot-in-url"),
        pytest.param("https://huggingface.co/facebook/%2e%2e", id="percent-encoded-traversal"),
        pytest.param("facebook/..", id="dotdot-in-repo-id"),
        pytest.param("", id="empty-model-arg"),
    ],
)
def test_security_model_arg_rejects_malformed_urls_and_traversal(tmp_path: Path, bad_arg: str) -> None:
    """P2 security (read outside workspace / SSRF): reject non-HTTPS, non-HF, subpaths, and traversal."""
    hub = tmp_path / "hub"
    _make_cached_repo(hub, "facebook/mms-tts-eng", _vits_config())
    with pytest.raises(ResolveError):
        resolve_model(bad_arg, environ={"HF_HUB_CACHE": str(hub)})


def test_p0_local_dir_absolute_and_explicit_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0: local directories resolve via absolute, ./, and ../ paths with model_id=dir.name."""
    model_dir = _make_snapshot(tmp_path / "nested" / "my-vits-model", _vits_config())

    spec_abs = resolve_model(str(model_dir), environ={})
    assert spec_abs.snapshot_dir == model_dir.resolve()
    assert spec_abs.model_id == "my-vits-model"

    monkeypatch.chdir(tmp_path / "nested")
    spec_dot = resolve_model("./my-vits-model", environ={})
    assert spec_dot.snapshot_dir == model_dir.resolve()
    assert spec_dot.model_id == "my-vits-model"

    sibling = tmp_path / "nested" / "sibling"
    sibling.mkdir()
    monkeypatch.chdir(sibling)
    spec_dotdot = resolve_model("../my-vits-model", environ={})
    assert spec_dotdot.snapshot_dir == model_dir.resolve()


@pytest.mark.parametrize("env_key", ["HOME", "USERPROFILE"])
def test_p0_tilde_path_expands_from_passed_environ(tmp_path: Path, env_key: str) -> None:
    """P0: ~ expands strictly from passed-in environ HOME or USERPROFILE."""
    model_dir = _make_snapshot(tmp_path / "models" / "local-tts", _vits_config())
    spec = resolve_model("~/models/local-tts", environ={env_key: str(tmp_path)})
    assert spec.snapshot_dir == model_dir.resolve()
    assert spec.model_id == "local-tts"


def test_security_tilde_path_rejects_when_home_unset_in_environ(tmp_path: Path) -> None:
    """P2 security (read outside workspace): ~ raises ResolveError if HOME/USERPROFILE missing from environ."""
    with pytest.raises(ResolveError):
        resolve_model("~/models/local-tts", environ={})


def test_security_bare_org_repo_never_falls_back_to_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2 security (read outside cache): bare org/repo must not resolve a relative CWD directory."""
    _make_snapshot(tmp_path / "org" / "repo", _vits_config())
    monkeypatch.chdir(tmp_path)
    empty_hub = tmp_path / "empty-hub"
    empty_hub.mkdir()
    with pytest.raises(ResolveError):
        resolve_model("org/repo", environ={"HF_HUB_CACHE": str(empty_hub)})


# --- P0 / Security: Offline HF cache lookup ---


@pytest.mark.parametrize(
    ("env_builder", "subpath"),
    [
        pytest.param(lambda p: {"HF_HUB_CACHE": str(p / "custom_hub")}, ("custom_hub",), id="hf-hub-cache"),
        pytest.param(lambda p: {"HF_HOME": str(p / "hf_home")}, ("hf_home", "hub"), id="hf-home"),
        pytest.param(lambda p: {"XDG_CACHE_HOME": str(p / "xdg")}, ("xdg", "huggingface", "hub"), id="xdg-cache"),
        pytest.param(lambda p: {"HOME": str(p / "home")}, ("home", ".cache", "huggingface", "hub"), id="home"),
        pytest.param(lambda p: {"USERPROFILE": str(p / "win")}, ("win", ".cache", "huggingface", "hub"), id="userprofile"),
    ],
)
def test_p0_hf_cache_env_precedence(
    tmp_path: Path, env_builder: Any, subpath: tuple[str, ...]
) -> None:
    """P0: HF hub cache lookup mirrors hf_cache.py env precedence."""
    hub = tmp_path.joinpath(*subpath)
    snap = _make_cached_repo(hub, "facebook/mms-tts-eng", _vits_config())
    spec = resolve_model("facebook/mms-tts-eng", environ=env_builder(tmp_path))
    assert spec.snapshot_dir == snap.resolve()


def test_security_refs_main_traversal_is_refused(tmp_path: Path) -> None:
    """P2 security (read outside cache): refs/main containing .. must never escape snapshots/."""
    hub = tmp_path / "hub"
    _make_snapshot(tmp_path / "escaped", _vits_config())
    repo_dir = hub / "models--facebook--mms-tts-eng"
    (repo_dir / "snapshots").mkdir(parents=True)
    ref = repo_dir / "refs" / "main"
    ref.parent.mkdir(parents=True)
    ref.write_text("../../../../escaped", encoding="utf-8")
    with pytest.raises(ResolveError):
        resolve_model("facebook/mms-tts-eng", environ={"HF_HUB_CACHE": str(hub)})


def test_p0_hf_cache_falls_back_to_sorted_snapshots_and_requires_config(tmp_path: Path) -> None:
    """P0: without refs/main, pick first sorted snapshot with config.json; error if missing."""
    hub = tmp_path / "hub"
    repo_dir = hub / "models--facebook--mms-tts-eng"
    # First sorted dir has no config.json, second has valid config.json
    (repo_dir / "snapshots" / "000-empty").mkdir(parents=True)
    valid_snap = _make_snapshot(repo_dir / "snapshots" / "001-valid", _vits_config())
    spec = resolve_model("facebook/mms-tts-eng", environ={"HF_HUB_CACHE": str(hub)})
    assert spec.snapshot_dir == valid_snap.resolve()

    # Local dir missing config.json raises ResolveError
    no_cfg = tmp_path / "no-config"
    no_cfg.mkdir()
    (no_cfg / "model.safetensors").write_bytes(b"stub")
    with pytest.raises(ResolveError):
        resolve_model(str(no_cfg), environ={})


# --- P0 / Security: auto_map refusal, .safetensors-only, mlx-audio fail-closed, zero ML imports ---


def test_security_rejects_truthy_auto_map_in_root_config(tmp_path: Path) -> None:
    """P2 security (trust_remote_code=False): reject truthy auto_map in config.json unconditionally."""
    snap = _make_snapshot(
        tmp_path / "evil-model",
        _vits_config(auto_map={"AutoModel": "modeling_evil.EvilModel"}),
    )
    with pytest.raises(ResolveError, match="auto_map"):
        resolve_model(str(snap), environ={})


def test_security_rejects_truthy_auto_map_in_speech_tokenizer_config(tmp_path: Path) -> None:
    """P2 security (trust_remote_code=False): reject truthy auto_map in qwen3_tts speech_tokenizer/config.json."""
    snap = _make_snapshot(tmp_path / "qwen-evil-tok", _qwen_config())
    _write_json(
        snap / "speech_tokenizer" / "config.json",
        {"model_type": "qwen3_tts_tokenizer", "auto_map": {"AutoModel": "evil.Tok"}},
    )
    with pytest.raises(ResolveError, match="auto_map"):
        resolve_model(str(snap), backend="qwen-tts", environ={})


@pytest.mark.parametrize("weight_file", ["pytorch_model.bin", "model.pt", "weights.pth"])
def test_security_rejects_pickle_only_weights_on_transformers_and_qwen(
    tmp_path: Path, weight_file: str
) -> None:
    """P2 security (.safetensors-only): refuse pickle-only repos without .safetensors."""
    vits_snap = _make_snapshot(tmp_path / f"vits-{weight_file}", _vits_config(), files=(weight_file,))
    with pytest.raises(ResolveError, match="safetensors"):
        resolve_model(str(vits_snap), backend="transformers", environ={})

    qwen_snap = _make_snapshot(tmp_path / f"qwen-{weight_file}", _qwen_config(), files=(weight_file,))
    with pytest.raises(ResolveError, match="safetensors"):
        resolve_model(str(qwen_snap), backend="qwen-tts", environ={})


def test_p0_dual_format_repo_accepted_on_transformers_and_qwen_tts(tmp_path: Path) -> None:
    """P0 positive control: dual-format (.safetensors + .bin) accepted on transformers and qwen-tts."""
    vits_snap = _make_snapshot(
        tmp_path / "mms-dual",
        _vits_config(),
        files=("model.safetensors", "pytorch_model.bin"),
    )
    spec_vits = resolve_model(str(vits_snap), backend="transformers", environ={})
    assert spec_vits.backend == "transformers"

    qwen_snap = _make_snapshot(
        tmp_path / "qwen-dual",
        _qwen_config(),
        files=("model.safetensors", "pytorch_model.bin"),
    )
    spec_qwen = resolve_model(str(qwen_snap), backend="qwen-tts", environ={})
    assert spec_qwen.backend == "qwen-tts"


@pytest.mark.parametrize(
    "unsafe_rel",
    [
        pytest.param("pytorch_model.bin", id="root-bin"),
        pytest.param("extra.npz", id="root-npz"),
        pytest.param("speech_tokenizer/model.bin", id="subdir-bin"),
        pytest.param("speech_tokenizer/weights.pt", id="subdir-pt"),
        pytest.param("nested/state.pkl", id="subdir-pkl"),
    ],
)
def test_security_mlx_audio_rejects_any_unsafe_weight_in_tree(
    tmp_path: Path, unsafe_rel: str
) -> None:
    """P2 security (.safetensors-only fail-closed): mlx-audio rejects any unsafe weight file in snapshot tree."""
    snap = _make_snapshot(
        tmp_path / "qwen-mixed",
        _qwen_config(),
        files=("model.safetensors", unsafe_rel),
    )
    with pytest.raises(ResolveError):
        resolve_model(str(snap), backend="mlx-audio", environ={})


def test_p0_chatterbox_accepts_valid_weights_and_cached_s3_tokenizer(tmp_path: Path) -> None:
    """P0 positive control: chatterbox with model.safetensors + conds.safetensors + valid S3TokenizerV2."""
    hub = tmp_path / "hub"
    _seed_s3_tokenizer(hub)
    snap = _make_cached_repo(
        hub,
        "mlx-community/chatterbox-turbo-fp16",
        _chatterbox_config(),
        files=("model.safetensors", "conds.safetensors"),
    )
    spec = resolve_model(
        "mlx-community/chatterbox-turbo-fp16",
        backend="auto",
        environ={"HF_HUB_CACHE": str(hub)},
        mlx_audio_available=True,
        platform_system="Darwin",
        platform_machine="arm64",
    )
    assert spec.backend == "mlx-audio"
    assert spec.model_type == "chatterbox"
    assert spec.snapshot_dir == snap.resolve()
    assert spec.speakers == ("default",)
    assert spec.speaker_map is None
    assert spec.supports_instructions is False


def test_security_chatterbox_rejects_conds_only_or_missing_conds(tmp_path: Path) -> None:
    """P2 security (.safetensors-only): chatterbox requires BOTH non-conds .safetensors and conds.safetensors."""
    hub = tmp_path / "hub"
    _seed_s3_tokenizer(hub)

    conds_only = _make_snapshot(
        tmp_path / "cb-conds-only",
        _chatterbox_config(),
        files=("conds.safetensors",),
    )
    with pytest.raises(ResolveError):
        resolve_model(str(conds_only), backend="mlx-audio", environ={"HF_HUB_CACHE": str(hub)})

    no_conds = _make_snapshot(
        tmp_path / "cb-no-conds",
        _chatterbox_config(),
        files=("model.safetensors",),
    )
    with pytest.raises(ResolveError):
        resolve_model(str(no_conds), backend="mlx-audio", environ={"HF_HUB_CACHE": str(hub)})


@pytest.mark.parametrize(
    "s3_case",
    [
        pytest.param("missing", id="missing-s3-repo"),
        pytest.param("no-model-safetensors", id="missing-model-safetensors"),
        pytest.param("auto-map", id="truthy-auto-map"),
        pytest.param("unsafe-weight", id="unsafe-bin-weight"),
    ],
)
def test_security_chatterbox_validates_cached_s3_tokenizer(tmp_path: Path, s3_case: str) -> None:
    """P2 security (offline + trust_remote_code=False + .safetensors-only): chatterbox pre-validates S3TokenizerV2."""
    hub = tmp_path / "hub"
    hub.mkdir()
    if s3_case == "no-model-safetensors":
        _seed_s3_tokenizer(hub, files=("other.safetensors",))
    elif s3_case == "auto-map":
        _seed_s3_tokenizer(hub, config={"model_type": "s3tokenizer", "auto_map": {"AutoModel": "x.Y"}})
    elif s3_case == "unsafe-weight":
        _seed_s3_tokenizer(hub, files=("model.safetensors", "extra.npz"))

    snap = _make_snapshot(
        tmp_path / "cb-model",
        _chatterbox_config(),
        files=("model.safetensors", "conds.safetensors"),
    )
    with pytest.raises(ResolveError):
        resolve_model(str(snap), backend="mlx-audio", environ={"HF_HUB_CACHE": str(hub)})


def test_p0_resolve_uses_only_top_level_find_spec_and_no_ml_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0: resolve.py never imports ML libraries or scenevoice and only calls top-level find_spec('mlx_audio')."""
    snap = _make_snapshot(tmp_path / "qwen-cv", _qwen_config())
    calls: list[str] = []

    def fake_find_spec(name: str, package: str | None = None) -> object:
        calls.append(name)
        return None

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)
    spec = resolve_model(
        str(snap),
        backend="auto",
        environ={},
        mlx_audio_available=None,
        platform_system="Darwin",
        platform_machine="arm64",
    )
    assert spec.backend == "qwen-tts"
    assert calls == ["mlx_audio"]
    for forbidden in ("mlx_audio", "qwen_tts", "transformers", "torch"):
        assert forbidden not in sys.modules


# --- P0 / P1: Allowlisted config.json dispatch, --backend compatibility & speakers ---


def test_p0_qwen3_tts_dispatch_backend_selection_and_speakers(tmp_path: Path) -> None:
    """P0/P1: qwen3_tts custom_voice extracts sorted lowercase speakers, supports_instructions=True, dispatches backend."""
    snap = _make_snapshot(tmp_path / "qwen-cv", _qwen_config())

    spec_mlx = resolve_model(
        str(snap),
        backend="auto",
        environ={},
        mlx_audio_available=True,
        platform_system="Darwin",
        platform_machine="arm64",
    )
    assert spec_mlx.backend == "mlx-audio"
    assert spec_mlx.model_type == "qwen3_tts"
    assert spec_mlx.speakers == ("aiden", "ryan")
    assert spec_mlx.speaker_map is None
    assert spec_mlx.supports_instructions is True

    spec_qwen = resolve_model(
        str(snap),
        backend="auto",
        environ={},
        mlx_audio_available=False,
        platform_system="Darwin",
        platform_machine="arm64",
    )
    assert spec_qwen.backend == "qwen-tts"

    spec_linux = resolve_model(
        str(snap),
        backend="auto",
        environ={},
        mlx_audio_available=True,
        platform_system="Linux",
        platform_machine="x86_64",
    )
    assert spec_linux.backend == "qwen-tts"

    with pytest.raises(ResolveError):
        resolve_model(str(snap), backend="transformers", environ={})


@pytest.mark.parametrize(
    "bad_cfg",
    [
        pytest.param({"model_type": "qwen3_tts", "tts_model_type": "base", "talker_config": {"spk_id": {"a": 0}}}, id="base-variant"),
        pytest.param({"model_type": "qwen3_tts", "tts_model_type": "voice_design", "talker_config": {"spk_id": {"a": 0}}}, id="voice-design-variant"),
        pytest.param({"model_type": "qwen3_tts", "tts_model_type": "custom_voice", "talker_config": {"spk_id": {}}}, id="empty-spk-id"),
        pytest.param({"model_type": "qwen3_tts", "tts_model_type": "custom_voice"}, id="missing-talker-config"),
    ],
)
def test_p0_qwen3_tts_rejects_non_custom_voice_or_empty_speakers(
    tmp_path: Path, bad_cfg: dict[str, Any]
) -> None:
    """P0: qwen3_tts rejects base, voice_design, and missing/empty talker_config.spk_id."""
    snap = _make_snapshot(tmp_path / "qwen-bad", bad_cfg)
    with pytest.raises(ResolveError):
        resolve_model(str(snap), backend="qwen-tts", environ={})


@pytest.mark.parametrize(
    "cfg",
    [
        pytest.param({"model_type": "vits"}, id="vits-model-type"),
        pytest.param({"model_type": "fastspeech2_conformer"}, id="fastspeech2-model-type"),
        pytest.param({"architectures": ["VitsModel"]}, id="vits-arch-only"),
        pytest.param({"architectures": ["CustomForTextToWaveform"]}, id="waveform-arch-suffix"),
    ],
)
def test_p0_transformers_dispatch_and_incompatible_backends(
    tmp_path: Path, cfg: dict[str, Any]
) -> None:
    """P0: transformers waveform TTS dispatches to transformers and rejects mlx-audio/qwen-tts."""
    snap = _make_snapshot(tmp_path / "tf-tts", cfg)
    spec = resolve_model(str(snap), backend="auto", environ={})
    assert spec.backend == "transformers"
    assert spec.speakers == ("default",)
    assert spec.speaker_map is None
    assert spec.supports_instructions is False

    for bad_backend in ("mlx-audio", "qwen-tts"):
        with pytest.raises(ResolveError):
            resolve_model(str(snap), backend=bad_backend, environ={})


def test_p1_transformers_multispeaker_maps_and_bounds_validation(tmp_path: Path) -> None:
    """P1: multi-speaker transformers builds speaker_map from speaker_id_map/id2label + integer IDs and validates bounds."""
    snap_named = _make_snapshot(
        tmp_path / "tf-multi-named",
        _vits_config(num_speakers=2, speaker_id_map={"Alice": 0, "Bob": 1}),
    )
    spec_named = resolve_model(str(snap_named), environ={})
    assert spec_named.speakers == ("alice", "bob")
    assert spec_named.speaker_map == {"0": 0, "1": 1, "alice": 0, "bob": 1}

    snap_id2label = _make_snapshot(
        tmp_path / "tf-multi-id2label",
        _vits_config(num_speakers=2, id2label={"0": "Narrator", "1": "Guest"}),
    )
    spec_id2label = resolve_model(str(snap_id2label), environ={})
    assert spec_id2label.speakers == ("narrator", "guest")
    assert spec_id2label.speaker_map == {"0": 0, "1": 1, "narrator": 0, "guest": 1}

    snap_numeric = _make_snapshot(
        tmp_path / "tf-multi-numeric",
        _vits_config(num_speakers=3),
    )
    spec_numeric = resolve_model(str(snap_numeric), environ={})
    assert spec_numeric.speakers == ("0", "1", "2")
    assert spec_numeric.speaker_map == {"0": 0, "1": 1, "2": 2}

    snap_oob = _make_snapshot(
        tmp_path / "tf-multi-oob",
        _vits_config(num_speakers=2, speaker_id_map={"Bad": 2}),
    )
    with pytest.raises(ResolveError):
        resolve_model(str(snap_oob), environ={})


def test_p0_chatterbox_backend_compatibility_and_auto_fallback_error(tmp_path: Path) -> None:
    """P0: chatterbox rejects non-mlx-audio backends and raises under auto when mlx-audio unavailable."""
    hub = tmp_path / "hub"
    _seed_s3_tokenizer(hub)
    snap = _make_snapshot(
        tmp_path / "cb",
        _chatterbox_config(),
        files=("model.safetensors", "conds.safetensors"),
    )
    for bad_backend in ("qwen-tts", "transformers"):
        with pytest.raises(ResolveError):
            resolve_model(str(snap), backend=bad_backend, environ={"HF_HUB_CACHE": str(hub)})

    with pytest.raises(ResolveError):
        resolve_model(
            str(snap),
            backend="auto",
            environ={"HF_HUB_CACHE": str(hub)},
            mlx_audio_available=False,
            platform_system="Darwin",
            platform_machine="arm64",
        )


@pytest.mark.parametrize(
    "unsupported_cfg",
    [
        pytest.param({"model_type": "bert", "architectures": ["BertModel"]}, id="bert"),
        pytest.param({"model_type": "llama", "architectures": ["LlamaForCausalLM"]}, id="llama"),
        pytest.param({"model_type": "unknown_arch"}, id="unknown"),
    ],
)
def test_p0_rejects_unsupported_non_tts_models(
    tmp_path: Path, unsupported_cfg: dict[str, Any]
) -> None:
    """P0: unsupported/non-TTS config.json raises ResolveError before any backend import."""
    snap = _make_snapshot(tmp_path / "non-tts", unsupported_cfg)
    with pytest.raises(ResolveError):
        resolve_model(str(snap), environ={})


def test_p0_rejects_unknown_backend_flag(tmp_path: Path) -> None:
    """P0: unknown --backend value raises ResolveError."""
    snap = _make_snapshot(tmp_path / "vits", _vits_config())
    with pytest.raises(ResolveError):
        resolve_model(str(snap), backend="bogus", environ={})


@pytest.mark.parametrize(
    "unc_or_device",
    [
        pytest.param(r"\\server\share\model", id="unc-backslash"),
        pytest.param("//server/share/model", id="unc-slash"),
        pytest.param(r"\\?\UNC\server\share\model", id="device-unc"),
        pytest.param(r"\\.\pipe\x", id="device-pipe"),
    ],
)
def test_security_rejects_unc_and_device_paths_before_filesystem_access(
    monkeypatch: pytest.MonkeyPatch, unc_or_device: str
) -> None:
    """P2 security (read outside workspace / SMB network access): reject UNC and device paths before any filesystem call."""
    from scenevoice_hf_tts import resolve as resolve_mod

    class _NoFsPath(type(Path())):
        def is_dir(self) -> bool:
            raise AssertionError(f"filesystem must not be queried for UNC/device path: {self!r}")

        def resolve(self, strict: bool = False) -> _NoFsPath:
            raise AssertionError(f"filesystem must not be queried for UNC/device path: {self!r}")

        def exists(self, *, follow_symlinks: bool = True) -> bool:
            raise AssertionError(f"filesystem must not be queried for UNC/device path: {self!r}")

    monkeypatch.setattr(resolve_mod, "Path", _NoFsPath)

    with pytest.raises(ResolveError, match=r"UNC and device paths are not allowed"):
        resolve_model(unc_or_device, environ={})


def test_security_rejects_non_drive_letter_windows_drive_before_filesystem_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2 security (read outside workspace / SMB network access): Windows Path.drive values other than [A-Za-z]: are rejected before any filesystem call."""
    from pathlib import PureWindowsPath

    from scenevoice_hf_tts import resolve as resolve_mod

    fs_calls: list[str] = []

    class _NoFsWindowsPath(PureWindowsPath):
        def is_dir(self) -> bool:
            fs_calls.append(f"is_dir:{self}")
            return False

        def resolve(self) -> _NoFsWindowsPath:
            fs_calls.append(f"resolve:{self}")
            return self

        def exists(self) -> bool:
            fs_calls.append(f"exists:{self}")
            return False

    monkeypatch.setattr(resolve_mod, "Path", _NoFsWindowsPath)

    for bad in (r"\\server\share\model", r"\\?\UNC\server\share\model", r"\\?\C:\model", r"\\.\pipe\x"):
        with pytest.raises(ResolveError, match=r"UNC and device paths are not allowed"):
            resolve_model(bad, environ={})
    assert fs_calls == []

    # Positive control: standard [A-Za-z]: drive path is not blocked by UNC/device guard
    with pytest.raises(ResolveError, match="Local model directory does not exist"):
        resolve_model(r"C:\models\vits", environ={})
    assert fs_calls == [r"is_dir:C:\models\vits"]


# --- P0 / Security: Kokoro offline resolution, narrow weights_only=True layout gate & symlinks ---


def test_p0_kokoro_structural_config_detection_and_rejection(tmp_path: Path) -> None:
    """P0: Kokoro config detection is purely structural (model_type None/'kokoro', no architectures, multispeaker=True, dict istftnet/plbert, non-empty dict vocab) with zero repo-ID tables."""
    for name, extra in (
        ("kokoro-no-type", {}),
        ("kokoro-explicit-type", {"model_type": "kokoro"}),
    ):
        snap = _make_snapshot(
            tmp_path / name,
            _kokoro_config(**extra),
            files=("kokoro-v1_0.pth", "voices/af_heart.pt"),
        )
        spec = resolve_model(str(snap), backend="auto", environ={})
        assert spec.model_type == "kokoro"
        assert spec.backend == "kokoro"
        assert spec.weight_file == "kokoro-v1_0.pth"

    invalid_cases: list[tuple[str, dict[str, Any]]] = [
        ("other-model-type", _kokoro_config(model_type="other_tts")),
        ("has-architectures", _kokoro_config(architectures=["KokoroModel"])),
        ("not-multispeaker", _kokoro_config(multispeaker=False)),
        ("non-dict-istftnet", _kokoro_config(istftnet=[10, 6])),
        ("non-dict-plbert", _kokoro_config(plbert="bad")),
        ("empty-vocab", _kokoro_config(vocab={})),
        ("auto-map", _kokoro_config(auto_map={"AutoModel": "evil.Kokoro"})),
    ]
    for case_id, bad_cfg in invalid_cases:
        snap = _make_snapshot(
            tmp_path / f"bad-{case_id}",
            bad_cfg,
            files=("kokoro-v1_0.pth", "voices/af_heart.pt"),
        )
        with pytest.raises(ResolveError):
            resolve_model(str(snap), backend="auto", environ={})


def test_p0_kokoro_mlx_layout_resolution_and_backend_compatibility(tmp_path: Path) -> None:
    """P0: MLX Kokoro (.safetensors + voices/*.safetensors) resolves on macOS arm64 + mlx_audio, ignores non-matching .safetensors in voices/, and rejects incompatible backends."""
    snap = _make_snapshot(
        tmp_path / "kokoro-mlx",
        _kokoro_config(),
        files=(
            "model.safetensors",
            "voices/af_heart.safetensors",
            "voices/jf_alpha.safetensors",
            "voices/notes.safetensors",
            "voices/README.md",
        ),
    )
    spec = resolve_model(
        str(snap),
        backend="auto",
        environ={},
        mlx_audio_available=True,
        platform_system="Darwin",
        platform_machine="arm64",
    )
    assert spec.backend == "mlx-audio"
    assert spec.model_type == "kokoro"
    assert spec.weight_file is None
    assert spec.speakers == ("af_heart", "jf_alpha")
    assert spec.speaker_map is None
    assert spec.supports_instructions is False

    # Fails closed under --backend auto on non-macOS-arm64 or missing mlx_audio
    with pytest.raises(ResolveError, match="mlx-audio"):
        resolve_model(
            str(snap),
            backend="auto",
            environ={},
            mlx_audio_available=True,
            platform_system="Linux",
            platform_machine="x86_64",
        )
    with pytest.raises(ResolveError, match="mlx-audio"):
        resolve_model(
            str(snap),
            backend="auto",
            environ={},
            mlx_audio_available=False,
            platform_system="Darwin",
            platform_machine="arm64",
        )

    # Rejects incompatible explicit backends
    for bad_backend in ("kokoro", "qwen-tts", "transformers"):
        with pytest.raises(ResolveError, match="not compatible"):
            resolve_model(str(snap), backend=bad_backend, environ={})

    # Fails closed if zero valid voices remain
    no_voices = _make_snapshot(
        tmp_path / "kokoro-mlx-no-voices",
        _kokoro_config(),
        files=("model.safetensors", "voices/README.md", "voices/not_a_voice.safetensors"),
    )
    with pytest.raises(ResolveError, match="voice"):
        resolve_model(
            str(no_voices),
            backend="mlx-audio",
            environ={},
            mlx_audio_available=True,
            platform_system="Darwin",
            platform_machine="arm64",
        )


def test_p0_kokoro_pytorch_layout_resolution_and_backend_compatibility(tmp_path: Path) -> None:
    """P0: PyTorch Kokoro (single root .pth + voices/<stem>.pt) resolves with weight_file, multilingual speakers, and rejects incompatible backends (and --backend kokoro on non-Kokoro models)."""
    snap = _make_snapshot(
        tmp_path / "kokoro-pt",
        _kokoro_config(),
        files=(
            "kokoro-v1_0.pth",
            "voices/af_heart.pt",
            "voices/ef_dora.pt",
            "voices/zf_xiaobei.pt",
            "voices/README.md",
        ),
    )
    spec = resolve_model(str(snap), backend="auto", environ={})
    assert spec.backend == "kokoro"
    assert spec.model_type == "kokoro"
    assert spec.weight_file == "kokoro-v1_0.pth"
    assert spec.speakers == ("af_heart", "ef_dora", "zf_xiaobei")
    assert spec.speaker_map is None
    assert spec.supports_instructions is False

    spec_explicit = resolve_model(str(snap), backend="kokoro", environ={})
    assert spec_explicit == spec

    for bad_backend in ("mlx-audio", "qwen-tts", "transformers"):
        with pytest.raises(ResolveError, match="not compatible"):
            resolve_model(str(snap), backend=bad_backend, environ={})

    # Reject --backend kokoro on non-Kokoro models
    qwen_snap = _make_snapshot(tmp_path / "qwen-non-k", _qwen_config())
    cb_snap = _make_snapshot(tmp_path / "cb-non-k", _chatterbox_config(), files=("model.safetensors", "conds.safetensors"))
    vits_snap = _make_snapshot(tmp_path / "vits-non-k", _vits_config())
    for non_kokoro in (qwen_snap, cb_snap, vits_snap):
        with pytest.raises(ResolveError, match="not compatible"):
            resolve_model(str(non_kokoro), backend="kokoro", environ={})


@pytest.mark.parametrize(
    ("files", "match"),
    [
        pytest.param(("voices/af_heart.pt",), r"\.pth", id="zero-root-pth"),
        pytest.param(("kokoro-v1_0.pth", "extra.pth", "voices/af_heart.pt"), r"\.pth", id="multiple-root-pth"),
        pytest.param(("kokoro-v1_0.pth", "voices/README.md"), r"voice", id="zero-valid-voices"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "voices/evil_payload.pt"), r"unsafe", id="malformed-voice-pt"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "voices/af_heart,bf_emma.pt"), r"unsafe", id="comma-voice-pt"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "voices/BF_Emma.pt"), r"unsafe", id="uppercase-stem-pt"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "voices/bf_emma.PT"), r"unsafe", id="uppercase-suffix-pt"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "voices/sub/af_heart.pt"), r"unsafe", id="nested-voice-pt"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "pytorch_model.bin"), r"unsafe", id="stray-bin"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "sub/payload.pkl"), r"unsafe", id="stray-pkl"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "sub/payload.pickle"), r"unsafe", id="stray-pickle"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "sub/payload.ckpt"), r"unsafe", id="stray-ckpt"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "sub/payload.joblib"), r"unsafe", id="stray-joblib"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "sub/payload.dill"), r"unsafe", id="stray-dill"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "sub/payload.npy"), r"unsafe", id="stray-npy"),
        pytest.param(("kokoro-v1_0.pth", "voices/af_heart.pt", "sub/payload.npz"), r"unsafe", id="stray-npz"),
    ],
)
def test_security_kokoro_pytorch_narrow_weights_only_layout_gate(
    tmp_path: Path, files: tuple[str, ...], match: str
) -> None:
    """P2 security (narrow weights_only=True layout gate): PyTorch Kokoro requires exactly 1 root .pth, >=1 valid voices/<stem>.pt, and rejects every other unsafe weight anywhere in the tree."""
    snap = _make_snapshot(tmp_path / "kokoro-pt-bad", _kokoro_config(), files=files)
    with pytest.raises(ResolveError, match=match):
        resolve_model(str(snap), backend="auto", environ={})


def test_security_kokoro_mixed_snapshot_rejected(tmp_path: Path) -> None:
    """P2 security (.safetensors-only / narrow weights_only=True layout gate): mixed Kokoro snapshot (root .safetensors + unsafe .pt/.pth) is rejected fail-closed."""
    snap = _make_snapshot(
        tmp_path / "kokoro-mixed",
        _kokoro_config(),
        files=("model.safetensors", "kokoro-v1_0.pth", "voices/af_heart.safetensors", "voices/af_heart.pt"),
    )
    for backend_arg in ("auto", "mlx-audio", "kokoro"):
        with pytest.raises(ResolveError, match="unsafe"):
            resolve_model(
                str(snap),
                backend=backend_arg,
                environ={},
                mlx_audio_available=True,
                platform_system="Darwin",
                platform_machine="arm64",
            )


def test_p1_kokoro_mlx_tolerates_paired_voice_pt_duplicates(tmp_path: Path) -> None:
    """P1: MLX Kokoro snapshots tolerate direct voices/<stem>.pt duplicates when a matching voices/<stem>.safetensors exists."""
    snap = _make_snapshot(
        tmp_path / "kokoro-mlx-paired",
        _kokoro_config(),
        files=(
            "model.safetensors",
            "voices/af_heart.safetensors",
            "voices/af_heart.pt",
            "voices/jf_alpha.safetensors",
            "voices/jf_alpha.pt",
        ),
    )
    spec = resolve_model(
        str(snap),
        backend="auto",
        environ={},
        mlx_audio_available=True,
        platform_system="Darwin",
        platform_machine="arm64",
    )
    assert spec.backend == "mlx-audio"
    assert spec.model_type == "kokoro"
    assert spec.weight_file is None
    assert spec.speakers == ("af_heart", "jf_alpha")


@pytest.mark.parametrize(
    "extra_file",
    [
        pytest.param("voices/bf_emma.pt", id="unpaired-voice-pt"),
        pytest.param("voices/evil_payload.pt", id="malformed-voice-pt"),
        pytest.param("voices/af_heart.PT", id="uppercase-suffix-pt"),
        pytest.param("voices/af_heart.pkl", id="non-pt-unsafe-pkl"),
        pytest.param("voices/sub/af_heart.pt", id="nested-voice-pt"),
    ],
)
def test_security_kokoro_mlx_rejects_unpaired_or_stray_unsafe_weights(
    tmp_path: Path, extra_file: str
) -> None:
    """P2 security (.safetensors-only / paired-sibling-only allowlist): MLX Kokoro rejects unpaired, malformed, uppercase, non-.pt, or nested unsafe files."""
    snap = _make_snapshot(
        tmp_path / "kokoro-mlx-bad-pt",
        _kokoro_config(),
        files=("model.safetensors", "voices/af_heart.safetensors", extra_file),
    )
    with pytest.raises(ResolveError, match="unsafe"):
        resolve_model(
            str(snap),
            backend="mlx-audio",
            environ={},
            mlx_audio_available=True,
            platform_system="Darwin",
            platform_machine="arm64",
        )


def test_security_non_kokoro_mlx_rejects_paired_voice_pt(tmp_path: Path) -> None:
    """P2 security (.safetensors-only): non-Kokoro MLX snapshots still reject paired voices/<stem>.pt duplicates."""
    snap = _make_snapshot(
        tmp_path / "qwen-paired-pt",
        _qwen_config(),
        files=("model.safetensors", "voices/af_heart.safetensors", "voices/af_heart.pt"),
    )
    with pytest.raises(ResolveError, match="unsafe"):
        resolve_model(
            str(snap),
            backend="mlx-audio",
            environ={},
            mlx_audio_available=True,
            platform_system="Darwin",
            platform_machine="arm64",
        )


def test_security_hf_hub_file_symlinks_accepted_and_directory_symlinks_rejected(tmp_path: Path) -> None:
    """P2 security (WS66-I1 read outside snapshot / layout-scan bypass): HF Hub file symlinks to blobs/ are accepted, while directory symlinks anywhere in the snapshot tree are rejected fail-closed."""
    # Positive control: HF Hub file-symlinked PyTorch Kokoro snapshot
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    cfg_blob = blobs / "blob_cfg"
    cfg_blob.write_text(json.dumps(_kokoro_config()), encoding="utf-8")
    pth_blob = blobs / "blob_pth"
    pth_blob.write_bytes(b"stub-pth")
    voice_blob = blobs / "blob_voice"
    voice_blob.write_bytes(b"stub-voice")

    pt_snap = tmp_path / "snapshots" / "pt-rev"
    (pt_snap / "voices" / "empty_subdir").mkdir(parents=True)
    (pt_snap / "config.json").symlink_to(cfg_blob)
    (pt_snap / "kokoro-v1_0.pth").symlink_to(pth_blob)
    (pt_snap / "voices" / "af_heart.pt").symlink_to(voice_blob)
    # Dangling symlink in voices/ is ignored as non-file
    (pt_snap / "voices" / "bf_dangling.pt").symlink_to(blobs / "does_not_exist")

    spec_pt = resolve_model(str(pt_snap), backend="auto", environ={})
    assert spec_pt.backend == "kokoro"
    assert spec_pt.weight_file == "kokoro-v1_0.pth"
    assert spec_pt.speakers == ("af_heart",)

    # Positive control: HF Hub file-symlinked MLX Kokoro snapshot
    st_blob = blobs / "blob_st"
    st_blob.write_bytes(b"stub-st")
    mlx_snap = tmp_path / "snapshots" / "mlx-rev"
    (mlx_snap / "voices").mkdir(parents=True)
    (mlx_snap / "config.json").symlink_to(cfg_blob)
    (mlx_snap / "model.safetensors").symlink_to(st_blob)
    (mlx_snap / "voices" / "af_heart.safetensors").symlink_to(voice_blob)

    spec_mlx = resolve_model(
        str(mlx_snap),
        backend="auto",
        environ={},
        mlx_audio_available=True,
        platform_system="Darwin",
        platform_machine="arm64",
    )
    assert spec_mlx.backend == "mlx-audio"
    assert spec_mlx.speakers == ("af_heart",)

    # Negative: voices/ is a directory symlink (PyTorch Kokoro)
    outside_voices = tmp_path / "outside_voices"
    outside_voices.mkdir()
    (outside_voices / "af_heart.pt").write_bytes(b"stub")
    (outside_voices / "evil_payload.pt").write_bytes(b"evil")
    pt_sym_voices = _make_snapshot(tmp_path / "pt-sym-voices", _kokoro_config(), files=("kokoro-v1_0.pth",))
    (pt_sym_voices / "voices").symlink_to(outside_voices)
    with pytest.raises(ResolveError, match="symlink"):
        resolve_model(str(pt_sym_voices), backend="auto", environ={})

    # Negative: subdirectory symlink anywhere in tree (PyTorch Kokoro)
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    pt_sym_sub = _make_snapshot(
        tmp_path / "pt-sym-sub",
        _kokoro_config(),
        files=("kokoro-v1_0.pth", "voices/af_heart.pt"),
    )
    (pt_sym_sub / "linked_sub").symlink_to(outside_dir)
    with pytest.raises(ResolveError, match="symlink"):
        resolve_model(str(pt_sym_sub), backend="auto", environ={})

    # Negative: voices/ is a directory symlink (MLX Kokoro)
    outside_mlx_voices = tmp_path / "outside_mlx_voices"
    outside_mlx_voices.mkdir()
    (outside_mlx_voices / "af_heart.safetensors").write_bytes(b"stub")
    mlx_sym_voices = _make_snapshot(tmp_path / "mlx-sym-voices", _kokoro_config(), files=("model.safetensors",))
    (mlx_sym_voices / "voices").symlink_to(outside_mlx_voices)
    with pytest.raises(ResolveError, match="symlink"):
        resolve_model(
            str(mlx_sym_voices),
            backend="mlx-audio",
            environ={},
            mlx_audio_available=True,
            platform_system="Darwin",
            platform_machine="arm64",
        )

    # Negative: subdirectory symlink in _find_unsafe_weight (MLX Qwen)
    qwen_sym = _make_snapshot(tmp_path / "qwen-sym", _qwen_config(), files=("model.safetensors",))
    (qwen_sym / "linked_sub").symlink_to(outside_dir)
    with pytest.raises(ResolveError, match="symlink"):
        resolve_model(str(qwen_sym), backend="mlx-audio", environ={})
