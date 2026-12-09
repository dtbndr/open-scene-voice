"""Offline Hugging Face TTS model resolver, config.json dispatch, and security gates."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

BackendName = Literal["kokoro", "mlx-audio", "qwen-tts", "transformers"]

_ALLOWED_BACKENDS = frozenset({"auto", "kokoro", "mlx-audio", "qwen-tts", "transformers"})
_ALLOWED_HF_HOSTS = frozenset({"huggingface.co", "hf.co"})
_REPO_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_WIN_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:$")
_TRANSFORMERS_MODEL_TYPES = frozenset({"vits", "fastspeech2_conformer"})
_UNSAFE_WEIGHT_SUFFIXES = frozenset(
    {".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt", ".joblib", ".dill", ".npy", ".npz"}
)
_KOKORO_VOICE_RE = re.compile(r"^[abefhijpz][a-z]_[a-z0-9_-]+$")
_CHATTERBOX_S3_TOKENIZER_REPO = "mlx-community/S3TokenizerV2"


class ResolveError(ValueError):
    """Raised when a model argument or cached snapshot cannot be resolved safely."""


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    snapshot_dir: Path
    backend: BackendName
    model_type: str
    speakers: tuple[str, ...]
    speaker_map: dict[str, int] | None
    supports_instructions: bool
    weight_file: str | None = None


def _is_valid_repo_id(value: str) -> bool:
    return bool(_REPO_ID_RE.fullmatch(value)) and ".." not in value


def _parse_hf_url(raw: str) -> str:
    if "\\" in raw or "?" in raw or "#" in raw:
        raise ResolveError(f"Unsupported Hugging Face model URL: {raw!r}")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme != "https":
        raise ResolveError(f"Model URL must use https://: {raw!r}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ResolveError(f"Model URL must not include userinfo: {raw!r}")
    if parsed.netloc.lower() not in _ALLOWED_HF_HOSTS:
        raise ResolveError(f"Model URL host must be huggingface.co or hf.co: {raw!r}")
    path = parsed.path
    if path.endswith("/"):
        path = path[:-1]
    if not path.startswith("/"):
        raise ResolveError(f"Model URL must include <org>/<repo>: {raw!r}")
    repo_id = path[1:]
    if not _is_valid_repo_id(repo_id):
        raise ResolveError(f"Invalid Hugging Face <org>/<repo> in URL: {raw!r}")
    return repo_id


def _expand_tilde(raw: str, env: Mapping[str, str]) -> Path:
    home = env.get("HOME", "").strip() or env.get("USERPROFILE", "").strip()
    if not home:
        raise ResolveError("Cannot expand '~': neither HOME nor USERPROFILE is set in environ")
    if raw == "~":
        return Path(home)
    return Path(home) / raw[2:]


def _reject_unc_or_device_path(raw: str) -> None:
    if raw.startswith(("\\\\", "//")):
        raise ResolveError(f"UNC and device paths are not allowed: {raw!r}")
    drive = Path(raw).drive
    if drive and not _WIN_DRIVE_LETTER_RE.fullmatch(drive):
        raise ResolveError(f"UNC and device paths are not allowed: {raw!r}")


def _is_explicit_local_path(raw: str) -> bool:
    if raw in {".", "..", "~"} or raw.startswith(("./", "../", ".\\", "..\\", "~/", "~\\")):
        return True
    return Path(raw).is_absolute() or bool(_WIN_DRIVE_RE.match(raw))


def _hf_hub_cache(env: Mapping[str, str]) -> Path:
    hub = env.get("HF_HUB_CACHE", "").strip()
    if hub:
        return Path(hub)
    hf_home = env.get("HF_HOME", "").strip()
    if hf_home:
        return Path(hf_home) / "hub"
    xdg = env.get("XDG_CACHE_HOME", "").strip()
    if xdg and Path(xdg).is_absolute():
        return Path(xdg) / "huggingface" / "hub"
    home = env.get("HOME", "").strip() or env.get("USERPROFILE", "").strip()
    if home and Path(home).is_absolute():
        return Path(home) / ".cache" / "huggingface" / "hub"
    raise ResolveError(
        "Cannot locate Hugging Face cache: set HF_HUB_CACHE, HF_HOME, XDG_CACHE_HOME, HOME, or USERPROFILE"
    )


def _find_cached_snapshot(env: Mapping[str, str], repo_id: str) -> Path | None:
    repo = _hf_hub_cache(env) / f"models--{repo_id.replace('/', '--')}"
    if not repo.is_dir():
        return None
    ref_main = repo / "refs" / "main"
    if ref_main.is_file():
        rev = ref_main.read_text(encoding="utf-8", errors="replace").strip()
        if rev and "/" not in rev and "\\" not in rev and ":" not in rev and ".." not in rev and rev != ".":
            snap = repo / "snapshots" / rev
            if snap.is_dir() and (snap / "config.json").is_file():
                return snap.resolve()
    snapshots_dir = repo / "snapshots"
    if not snapshots_dir.is_dir():
        return None
    for snap in sorted(snapshots_dir.iterdir()):
        if snap.is_dir() and (snap / "config.json").is_file():
            return snap.resolve()
    return None


def _resolve_snapshot_location(model_arg: str, env: Mapping[str, str]) -> tuple[str, Path]:
    raw = model_arg.strip()
    if not raw:
        raise ResolveError("Model argument must not be empty")
    if "://" in raw:
        repo_id = _parse_hf_url(raw)
        snap = _find_cached_snapshot(env, repo_id)
        if snap is None:
            raise ResolveError(f"Model {repo_id!r} is not cached offline in Hugging Face hub cache")
        return repo_id, snap
    _reject_unc_or_device_path(raw)
    if _is_explicit_local_path(raw):
        local_path = _expand_tilde(raw, env) if raw.startswith("~") else Path(raw)
        if not local_path.is_dir():
            raise ResolveError(f"Local model directory does not exist: {local_path}")
        resolved = local_path.resolve()
        return resolved.name, resolved
    if not _is_valid_repo_id(raw):
        raise ResolveError(f"Invalid --model value (expected HF URL, <org>/<repo>, or local directory): {raw!r}")
    snap = _find_cached_snapshot(env, raw)
    if snap is None:
        raise ResolveError(f"Model {raw!r} is not cached offline in Hugging Face hub cache")
    return raw, snap


def _load_safe_config(config_path: Path, *, label: str) -> dict[str, Any]:
    if not config_path.is_file():
        raise ResolveError(f"Missing {label}: {config_path}")
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ResolveError(f"Invalid JSON in {label}: {exc}") from exc
    if not isinstance(data, dict):
        raise ResolveError(f"{label} must contain a JSON object")
    if data.get("auto_map"):
        raise ResolveError(f"Refusing model with truthy auto_map in {label} (trust_remote_code=False)")
    return data


def _iter_snapshot_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        base = Path(dirpath)
        for dname in dirnames:
            dpath = base / dname
            if dpath.is_symlink() and dpath.is_dir():
                raise ResolveError(
                    f"Refusing directory symlink in snapshot tree: {dpath.relative_to(root)}"
                )
        for fname in filenames:
            fpath = base / fname
            if fpath.is_symlink() and fpath.is_dir():
                raise ResolveError(
                    f"Refusing directory symlink in snapshot tree: {fpath.relative_to(root)}"
                )
            files.append(fpath)
    return files


def _find_unsafe_weight(root: Path) -> Path | None:
    for path in _iter_snapshot_files(root):
        if path.is_file() and path.suffix.lower() in _UNSAFE_WEIGHT_SUFFIXES:
            return path
    return None


def _is_kokoro_config(config: dict[str, Any]) -> bool:
    if config.get("model_type") not in (None, "kokoro"):
        return False
    if config.get("architectures") is not None:
        return False
    if config.get("multispeaker") is not True:
        return False
    if not isinstance(config.get("istftnet"), dict):
        return False
    if not isinstance(config.get("plbert"), dict):
        return False
    vocab = config.get("vocab")
    return isinstance(vocab, dict) and len(vocab) > 0


def _validate_kokoro_voices_dir(snapshot_dir: Path) -> Path:
    voices_dir = snapshot_dir / "voices"
    if voices_dir.is_symlink():
        raise ResolveError(f"Refusing symlinked voices directory in {snapshot_dir}")
    if not voices_dir.is_dir():
        raise ResolveError(f"Kokoro snapshot is missing voices/ directory in {snapshot_dir}")
    return voices_dir


def _discover_kokoro_voices(snapshot_dir: Path, *, expected_suffix: str) -> tuple[tuple[str, ...], set[Path]]:
    voices_dir = _validate_kokoro_voices_dir(snapshot_dir)
    speakers: list[str] = []
    allowed_paths: set[Path] = set()
    for entry in sorted(voices_dir.iterdir()):
        if entry.is_symlink() and entry.is_dir():
            raise ResolveError(
                f"Refusing directory symlink in snapshot tree: {entry.relative_to(snapshot_dir)}"
            )
        if not entry.is_file():
            continue
        if entry.suffix == expected_suffix and _KOKORO_VOICE_RE.fullmatch(entry.stem):
            speakers.append(entry.stem)
            allowed_paths.add(entry)
    if not speakers:
        raise ResolveError(
            f"Kokoro snapshot contains no valid voice files (*{expected_suffix}) in {voices_dir}"
        )
    return tuple(sorted(set(speakers))), allowed_paths


def _validate_pytorch_kokoro_layout(snapshot_dir: Path) -> tuple[str, tuple[str, ...]]:
    root_pths = [
        p
        for p in sorted(snapshot_dir.iterdir())
        if p.is_file() and p.suffix.lower() == ".pth"
    ]
    if len(root_pths) != 1:
        raise ResolveError(
            f"PyTorch Kokoro snapshot must contain exactly one direct root .pth file in {snapshot_dir} (found {len(root_pths)})"
        )
    selected_pth = root_pths[0]
    speakers, allowed_voices = _discover_kokoro_voices(snapshot_dir, expected_suffix=".pt")
    allowed_unsafe = {selected_pth, *allowed_voices}
    for path in _iter_snapshot_files(snapshot_dir):
        if path.is_file() and path.suffix.lower() in _UNSAFE_WEIGHT_SUFFIXES and path not in allowed_unsafe:
            raise ResolveError(
                f"Refusing PyTorch Kokoro snapshot containing stray unsafe weight file: {path.relative_to(snapshot_dir)}"
            )
    return selected_pth.name, speakers


def _validate_mlx_kokoro_layout(snapshot_dir: Path, root_safetensors: list[Path]) -> tuple[str, ...]:
    model_safetensors = [p for p in root_safetensors if p.name.lower() != "conds.safetensors"]
    if not model_safetensors:
        raise ResolveError(
            f"Refusing mlx-audio model without non-conds .safetensors weights in {snapshot_dir}"
        )
    speakers, _ = _discover_kokoro_voices(snapshot_dir, expected_suffix=".safetensors")
    voices_dir = snapshot_dir / "voices"
    allowed_paired_pts = {voices_dir / f"{stem}.pt" for stem in speakers}
    for path in _iter_snapshot_files(snapshot_dir):
        if path.is_file() and path.suffix.lower() in _UNSAFE_WEIGHT_SUFFIXES:
            if path.suffix == ".pt" and path in allowed_paired_pts:
                continue
            raise ResolveError(
                f"Refusing mixed Kokoro snapshot containing unsafe weight file: {path.relative_to(snapshot_dir)}"
            )
    return speakers


def has_spacy_model(name: str = "en_core_web_sm") -> bool:
    """Verify a spaCy model distribution is installed and unshadowed without importing spaCy or the model."""
    try:
        dist = importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        return False
    try:
        init_path = Path(str(dist.locate_file(f"{name}/__init__.py"))).resolve()
        meta_path = Path(str(dist.locate_file(f"{name}/meta.json"))).resolve()
    except (OSError, TypeError, ValueError):
        return False
    if not init_path.is_file() or not meta_path.is_file():
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(meta, dict):
        return False
    lang = meta.get("lang")
    model_name = meta.get("name")
    spacy_version = meta.get("spacy_version")
    if not isinstance(lang, str) or not isinstance(model_name, str):
        return False
    if f"{lang}_{model_name}" != name:
        return False
    if not isinstance(spacy_version, str) or not spacy_version.strip():
        return False
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return False
    if spec is None or spec.origin is None:
        return False
    try:
        spec_origin = Path(spec.origin).resolve()
    except OSError:
        return False
    return spec_origin == init_path


def _is_macos_arm64(platform_system: str | None, platform_machine: str | None) -> bool:
    sys_name = platform_system if platform_system is not None else platform.system()
    machine = platform_machine if platform_machine is not None else platform.machine()
    return sys_name == "Darwin" and machine.lower() in {"arm64", "aarch64"}


def _check_mlx_audio_available(mlx_audio_available: bool | None) -> bool:
    if mlx_audio_available is not None:
        return mlx_audio_available
    return importlib.util.find_spec("mlx_audio") is not None


def _extract_transformers_speakers(config: dict[str, Any]) -> tuple[tuple[str, ...], dict[str, int] | None]:
    num_speakers = config.get("num_speakers")
    if num_speakers is None:
        return ("default",), None
    if not isinstance(num_speakers, int) or isinstance(num_speakers, bool) or num_speakers < 0:
        raise ResolveError(f"Invalid num_speakers in config.json: {num_speakers!r}")
    if num_speakers <= 1:
        return ("default",), None

    speaker_map: dict[str, int] = {str(i): i for i in range(num_speakers)}
    label_for_id: dict[int, str] = {}

    raw_id_map = config.get("speaker_id_map")
    if raw_id_map is not None:
        if not isinstance(raw_id_map, dict):
            raise ResolveError("speaker_id_map in config.json must be a JSON object")
        for label, sid in raw_id_map.items():
            if not isinstance(sid, int) or isinstance(sid, bool) or not (0 <= sid < num_speakers):
                raise ResolveError(f"Out-of-range speaker ID {sid!r} in speaker_id_map (num_speakers={num_speakers})")
            norm = str(label).strip().lower()
            if norm:
                speaker_map[norm] = sid
                label_for_id.setdefault(sid, norm)

    raw_id2label = config.get("id2label")
    if raw_id2label is not None:
        if not isinstance(raw_id2label, dict):
            raise ResolveError("id2label in config.json must be a JSON object")
        for sid_key, label in raw_id2label.items():
            try:
                sid = int(sid_key)
            except (TypeError, ValueError) as exc:
                raise ResolveError(f"Invalid speaker ID {sid_key!r} in id2label") from exc
            if not (0 <= sid < num_speakers):
                raise ResolveError(f"Out-of-range speaker ID {sid} in id2label (num_speakers={num_speakers})")
            norm = str(label).strip().lower()
            if norm:
                speaker_map[norm] = sid
                label_for_id.setdefault(sid, norm)

    speakers = tuple(label_for_id.get(i, str(i)) for i in range(num_speakers))
    return speakers, speaker_map


def _validate_chatterbox_s3_tokenizer(env: Mapping[str, str]) -> None:
    s3_snap = _find_cached_snapshot(env, _CHATTERBOX_S3_TOKENIZER_REPO)
    if s3_snap is None:
        raise ResolveError(
            f"Chatterbox requires cached {_CHATTERBOX_S3_TOKENIZER_REPO!r} in Hugging Face hub cache"
        )
    _load_safe_config(s3_snap / "config.json", label=f"{_CHATTERBOX_S3_TOKENIZER_REPO}/config.json")
    if not (s3_snap / "model.safetensors").is_file():
        raise ResolveError(
            f"Cached {_CHATTERBOX_S3_TOKENIZER_REPO!r} is missing model.safetensors"
        )
    unsafe = _find_unsafe_weight(s3_snap)
    if unsafe is not None:
        raise ResolveError(
            f"Refusing unsafe weight file {unsafe.name!r} in cached {_CHATTERBOX_S3_TOKENIZER_REPO!r}"
        )


def _validate_weights(
    snapshot_dir: Path,
    *,
    resolved_backend: BackendName,
    model_type: str,
    env: Mapping[str, str],
) -> None:
    root_safetensors = [
        p for p in snapshot_dir.iterdir() if p.is_file() and p.suffix.lower() == ".safetensors"
    ]
    if resolved_backend in {"qwen-tts", "transformers"}:
        if not root_safetensors:
            raise ResolveError(
                f"Refusing model without .safetensors weights in {snapshot_dir} (pickle-only weights are blocked)"
            )
        return
    if resolved_backend == "kokoro" or model_type == "kokoro":
        return

    # mlx-audio: fail closed across the entire snapshot tree
    model_safetensors = [p for p in root_safetensors if p.name.lower() != "conds.safetensors"]
    if not model_safetensors:
        raise ResolveError(
            f"Refusing mlx-audio model without non-conds .safetensors weights in {snapshot_dir}"
        )
    unsafe = _find_unsafe_weight(snapshot_dir)
    if unsafe is not None:
        raise ResolveError(
            f"Refusing mlx-audio snapshot containing unsafe weight file: {unsafe.relative_to(snapshot_dir)}"
        )
    if model_type == "chatterbox":
        if not (snapshot_dir / "conds.safetensors").is_file():
            raise ResolveError(f"Chatterbox snapshot is missing conds.safetensors in {snapshot_dir}")
        _validate_chatterbox_s3_tokenizer(env)


def _match_transformers_arch(config: dict[str, Any]) -> str | None:
    model_type = config.get("model_type")
    if isinstance(model_type, str) and model_type.strip() in _TRANSFORMERS_MODEL_TYPES:
        return model_type.strip()
    architectures = config.get("architectures")
    if isinstance(architectures, list):
        for arch in architectures:
            if isinstance(arch, str) and (arch == "VitsModel" or arch.endswith("ForTextToWaveform")):
                if isinstance(model_type, str) and model_type.strip():
                    return model_type.strip()
                return arch
    return None


def resolve_model(
    model_arg: str,
    *,
    backend: str = "auto",
    environ: Mapping[str, str] | None = None,
    mlx_audio_available: bool | None = None,
    platform_system: str | None = None,
    platform_machine: str | None = None,
) -> ModelSpec:
    """Resolve an offline HF model or local snapshot and enforce security & dispatch gates."""
    if backend not in _ALLOWED_BACKENDS:
        raise ResolveError(
            f"Unknown backend {backend!r}; expected one of auto, kokoro, mlx-audio, qwen-tts, transformers"
        )

    env = os.environ if environ is None else environ
    model_id, snapshot_dir = _resolve_snapshot_location(model_arg, env)
    config = _load_safe_config(snapshot_dir / "config.json", label="config.json")
    raw_model_type = config.get("model_type")

    resolved_backend: BackendName
    model_type: str
    speakers: tuple[str, ...]
    speaker_map: dict[str, int] | None
    supports_instructions: bool
    weight_file: str | None = None

    if raw_model_type == "qwen3_tts":
        speech_tok_cfg = snapshot_dir / "speech_tokenizer" / "config.json"
        if speech_tok_cfg.is_file():
            _load_safe_config(speech_tok_cfg, label="speech_tokenizer/config.json")
        if config.get("tts_model_type") != "custom_voice":
            raise ResolveError(
                f"Unsupported qwen3_tts tts_model_type={config.get('tts_model_type')!r}; only 'custom_voice' is supported"
            )
        talker = config.get("talker_config")
        spk_id = talker.get("spk_id") if isinstance(talker, dict) else None
        if not isinstance(spk_id, dict) or not spk_id:
            raise ResolveError("qwen3_tts custom_voice config.json must have a non-empty talker_config.spk_id")
        speakers = tuple(sorted({str(k).strip().lower() for k in spk_id if str(k).strip()}))
        if not speakers:
            raise ResolveError("qwen3_tts talker_config.spk_id contains no valid speaker names")
        if backend in {"kokoro", "transformers"}:
            raise ResolveError(f"Backend {backend!r} is not compatible with qwen3_tts models")
        if backend == "auto":
            use_mlx = _is_macos_arm64(platform_system, platform_machine) and _check_mlx_audio_available(
                mlx_audio_available
            )
            resolved_backend = "mlx-audio" if use_mlx else "qwen-tts"
        else:
            resolved_backend = "mlx-audio" if backend == "mlx-audio" else "qwen-tts"
        model_type = "qwen3_tts"
        speaker_map = None
        supports_instructions = True

    elif raw_model_type == "chatterbox":
        if backend in {"kokoro", "qwen-tts", "transformers"}:
            raise ResolveError(f"Backend {backend!r} is not compatible with chatterbox models")
        if backend == "auto":
            if not (
                _is_macos_arm64(platform_system, platform_machine)
                and _check_mlx_audio_available(mlx_audio_available)
            ):
                raise ResolveError(
                    "Chatterbox requires mlx-audio on macOS arm64 (or pass --backend mlx-audio explicitly)"
                )
        resolved_backend = "mlx-audio"
        model_type = "chatterbox"
        speakers = ("default",)
        speaker_map = None
        supports_instructions = False

    elif _is_kokoro_config(config):
        root_safetensors = [
            p for p in sorted(snapshot_dir.iterdir()) if p.is_file() and p.suffix.lower() == ".safetensors"
        ]
        if root_safetensors:
            speakers = _validate_mlx_kokoro_layout(snapshot_dir, root_safetensors)
            if backend in {"kokoro", "qwen-tts", "transformers"}:
                raise ResolveError(f"Backend {backend!r} is not compatible with MLX Kokoro (.safetensors) snapshots")
            if backend == "auto":
                if not (
                    _is_macos_arm64(platform_system, platform_machine)
                    and _check_mlx_audio_available(mlx_audio_available)
                ):
                    raise ResolveError(
                        "MLX Kokoro requires mlx-audio on macOS arm64 (or pass --backend mlx-audio explicitly)"
                    )
            resolved_backend = "mlx-audio"
            weight_file = None
        else:
            if backend in {"mlx-audio", "qwen-tts", "transformers"}:
                raise ResolveError(f"Backend {backend!r} is not compatible with PyTorch Kokoro (.pth) snapshots")
            weight_file, speakers = _validate_pytorch_kokoro_layout(snapshot_dir)
            resolved_backend = "kokoro"
        model_type = "kokoro"
        speaker_map = None
        supports_instructions = False

    else:
        matched_tf = _match_transformers_arch(config)
        if matched_tf is None:
            raise ResolveError(
                f"Unsupported or non-TTS model in config.json (model_type={raw_model_type!r})"
            )
        if backend in {"mlx-audio", "qwen-tts", "kokoro"}:
            raise ResolveError(f"Backend {backend!r} is not compatible with transformers TTS models")
        resolved_backend = "transformers"
        model_type = matched_tf
        speakers, speaker_map = _extract_transformers_speakers(config)
        supports_instructions = False

    _validate_weights(snapshot_dir, resolved_backend=resolved_backend, model_type=model_type, env=env)

    return ModelSpec(
        model_id=model_id,
        snapshot_dir=snapshot_dir,
        backend=resolved_backend,
        model_type=model_type,
        speakers=speakers,
        speaker_map=speaker_map,
        supports_instructions=supports_instructions,
        weight_file=weight_file,
    )
