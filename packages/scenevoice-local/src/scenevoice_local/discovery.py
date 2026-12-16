"""Offline TTS/ASR model discovery and built-in pack registry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from scenevoice_local.onnx_meta import OnnxMetadataError, read_onnx_metadata
from scenevoice_local.paths import (
    asr_models_dir,
    espeak_ready,
    read_config,
    tts_models_dir,
)


class ModelDiscoveryError(ValueError):
    """Raised when a model directory cannot be validated or resolved."""


@dataclass(frozen=True)
class BuiltinTtsPack:
    name: str
    dir_name: str
    url: str
    requires_espeak: bool = True


@dataclass(frozen=True)
class PocketModelFiles:
    lm_flow: Path
    lm_main: Path
    encoder: Path
    decoder: Path
    text_conditioner: Path
    vocab_json: Path
    token_scores_json: Path


_RELEASE_BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models"
BUILTIN_TTS_PACKS: tuple[BuiltinTtsPack, ...] = (
    BuiltinTtsPack("kokoro", "kokoro-en-v0_19", f"{_RELEASE_BASE}/kokoro-en-v0_19.tar.bz2"),
    BuiltinTtsPack("kitten", "kitten-nano-en-v0_8-int8", f"{_RELEASE_BASE}/kitten-nano-en-v0_8-int8.tar.bz2"),
    BuiltinTtsPack("piper", "vits-piper-en_US-lessac-medium", f"{_RELEASE_BASE}/vits-piper-en_US-lessac-medium.tar.bz2"),
    BuiltinTtsPack(
        "pocket",
        "sherpa-onnx-pocket-tts-int8-2026-01-26",
        f"{_RELEASE_BASE}/sherpa-onnx-pocket-tts-int8-2026-01-26.tar.bz2",
        requires_espeak=False,
    ),
)

PACK_BY_NAME: dict[str, BuiltinTtsPack] = {pack.name: pack for pack in BUILTIN_TTS_PACKS}
PACK_BY_DIR_NAME: dict[str, BuiltinTtsPack] = {pack.dir_name: pack for pack in BUILTIN_TTS_PACKS}
DEFAULT_TTS_PACK_NAME: str = "kokoro"
BUILTIN_FALLBACK_ORDER: tuple[str, ...] = tuple(pack.dir_name for pack in BUILTIN_TTS_PACKS)

ASR_REPO_DIR_NAME: str = "models--Systran--faster-whisper-base.en"
ASR_MARKER_FILES: tuple[str, ...] = ("config.json", "model.bin", "tokenizer.json")
SUPPORTED_MODEL_TYPES: frozenset[str] = frozenset({"kokoro", "kitten-tts", "vits", "pocket"})
_VOICES_REQUIRED_TYPES: frozenset[str] = frozenset({"kokoro", "kitten-tts"})
_PREFERRED_ONNX_NAMES: tuple[str, ...] = ("model.onnx", "model.int8.onnx")
_POCKET_ONNX_STEMS: tuple[str, ...] = ("lm_flow", "lm_main", "encoder", "decoder", "text_conditioner")


@dataclass(frozen=True)
class DiscoveredTtsModel:
    id: str
    pack: str | None
    model_dir: Path
    onnx_path: Path | None
    tokens_path: Path | None
    voices_path: Path | None
    model_type: str
    language: str
    display_language: str | None
    sample_rate: int
    n_speakers: int
    speakers: list[str]
    speaker_map: dict[str, int]
    default_speaker: str | None
    max_token_len: int | None
    per_sentence: bool
    metadata: dict[str, str]
    pocket_files: PocketModelFiles | None = None
    supports_cloning: bool = False
    requires_espeak: bool = True


@dataclass(frozen=True)
class DataDirDiscovery:
    data_dir: Path
    espeak_ready: bool
    asr_ready: bool
    tts_models: list[DiscoveredTtsModel]
    invalid_tts_dirs: dict[str, str]
    default_tts: str | None


def asr_ready(data_dir: Path) -> bool:
    """Return True if a faster-whisper-base.en snapshot contains all required marker files."""
    snapshots_dir = asr_models_dir(data_dir) / ASR_REPO_DIR_NAME / "snapshots"
    if not snapshots_dir.is_dir():
        return False
    for entry in snapshots_dir.iterdir():
        if entry.is_dir() and all((entry / marker).is_file() for marker in ASR_MARKER_FILES):
            return True
    return False


def _select_onnx_file(model_dir: Path) -> Path:
    onnx_files = sorted(p for p in model_dir.iterdir() if p.is_file() and p.suffix == ".onnx")
    if not onnx_files:
        raise ModelDiscoveryError(f"No .onnx file found in {model_dir}")
    if len(onnx_files) == 1:
        return onnx_files[0]
    by_name = {p.name: p for p in onnx_files}
    preferred = [by_name[name] for name in _PREFERRED_ONNX_NAMES if name in by_name]
    if len(preferred) == 1:
        return preferred[0]
    raise ModelDiscoveryError(f"Ambiguous .onnx files in {model_dir}: {', '.join(p.name for p in onnx_files)}")


def _parse_positive_int(meta: dict[str, str], key: str) -> int:
    raw = meta.get(key, "").strip()
    if not raw:
        raise ModelDiscoveryError(f"Missing required ONNX metadata key: {key!r}")
    try:
        value = int(raw)
    except ValueError as exc:
        raise ModelDiscoveryError(f"Invalid integer for ONNX metadata {key!r}: {raw!r}") from exc
    if value <= 0:
        raise ModelDiscoveryError(f"ONNX metadata {key!r} must be positive, got {value}")
    return value


def _parse_speaker2id(raw: str) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for item in raw.split(","):
        entry = item.strip()
        if not entry:
            continue
        if "->" not in entry:
            raise ModelDiscoveryError(f"Malformed speaker2id entry: {entry!r}")
        name, sid_raw = entry.split("->", 1)
        name = name.strip()
        sid_raw = sid_raw.strip()
        if not name:
            raise ModelDiscoveryError(f"Empty speaker name in speaker2id entry: {entry!r}")
        try:
            sid = int(sid_raw)
        except ValueError as exc:
            raise ModelDiscoveryError(f"Non-integer speaker id in {entry!r}") from exc
        if sid < 0:
            raise ModelDiscoveryError(f"Negative speaker id in {entry!r}")
        mapping[name] = sid
    if not mapping:
        raise ModelDiscoveryError("speaker2id metadata is empty")
    return mapping


def _build_speakers(meta: dict[str, str], n_speakers: int) -> tuple[list[str], dict[str, int]]:
    raw_names = meta.get("speaker_names", "").strip()
    raw_s2id = meta.get("speaker2id", "").strip()
    if raw_names and raw_s2id:
        s2id = _parse_speaker2id(raw_s2id)
        ordered = [part.strip() for part in raw_names.split(",") if part.strip()]
        if not ordered:
            raise ModelDiscoveryError("speaker_names metadata is empty")
        missing = [name for name in ordered if name not in s2id]
        if missing:
            raise ModelDiscoveryError(f"speaker_names entries missing from speaker2id: {', '.join(missing)}")
        return ordered, {name: s2id[name] for name in ordered}
    if raw_s2id:
        s2id = _parse_speaker2id(raw_s2id)
        return [name for name, _ in sorted(s2id.items(), key=lambda kv: (kv[1], kv[0]))], s2id
    if raw_names:
        ordered = [part.strip() for part in raw_names.split(",") if part.strip()]
        if not ordered:
            raise ModelDiscoveryError("speaker_names metadata is empty")
        return ordered, {name: idx for idx, name in enumerate(ordered)}
    if n_speakers == 1:
        return ["default"], {"default": 0, "0": 0}
    ordered = [str(i) for i in range(n_speakers)]
    return ordered, {str(i): i for i in range(n_speakers)}


def _detect_pocket_files(model_dir: Path) -> PocketModelFiles | None:
    """Detect and validate the 7-file Pocket TTS layout (int8 or fp32 ONNX stems + JSON vocab/scores)."""
    has_any_stem = any(
        (model_dir / f"{stem}.int8.onnx").is_file() or (model_dir / f"{stem}.onnx").is_file()
        for stem in _POCKET_ONNX_STEMS
    )
    vocab_path = model_dir / "vocab.json"
    token_scores_path = model_dir / "token_scores.json"
    has_pocket_json = vocab_path.is_file() or token_scores_path.is_file()
    if not has_any_stem and not (has_pocket_json and not (model_dir / "tokens.txt").is_file()):
        return None

    resolved_stems: dict[str, Path] = {}
    for stem in _POCKET_ONNX_STEMS:
        int8_path = model_dir / f"{stem}.int8.onnx"
        fp32_path = model_dir / f"{stem}.onnx"
        has_int8 = int8_path.is_file()
        has_fp32 = fp32_path.is_file()
        if has_int8 and has_fp32:
            raise ModelDiscoveryError(
                f"Ambiguous Pocket TTS files in {model_dir}: both {int8_path.name} and {fp32_path.name} exist"
            )
        if not has_int8 and not has_fp32:
            raise ModelDiscoveryError(
                f"Missing required Pocket TTS ONNX file for {stem!r} ({int8_path.name} or {fp32_path.name}) in {model_dir}"
            )
        resolved_stems[stem] = int8_path if has_int8 else fp32_path

    if not vocab_path.is_file():
        raise ModelDiscoveryError(f"Missing required vocab.json for Pocket TTS model in {model_dir}")
    if not token_scores_path.is_file():
        raise ModelDiscoveryError(f"Missing required token_scores.json for Pocket TTS model in {model_dir}")

    return PocketModelFiles(
        lm_flow=resolved_stems["lm_flow"],
        lm_main=resolved_stems["lm_main"],
        encoder=resolved_stems["encoder"],
        decoder=resolved_stems["decoder"],
        text_conditioner=resolved_stems["text_conditioner"],
        vocab_json=vocab_path,
        token_scores_json=token_scores_path,
    )


def discover_tts_model(model_dir: Path) -> DiscoveredTtsModel:
    """Validate and discover a TTS model directory via Pocket 7-file layout or ONNX metadata."""
    if not model_dir.is_dir():
        raise ModelDiscoveryError(f"TTS model directory does not exist: {model_dir}")

    model_id = model_dir.name if model_dir.name not in ("", ".", "..") else model_dir.resolve().name
    builtin = PACK_BY_DIR_NAME.get(model_id)

    pocket_files = _detect_pocket_files(model_dir)
    if pocket_files is not None:
        return DiscoveredTtsModel(
            id=model_id,
            pack=builtin.name if builtin is not None else None,
            model_dir=model_dir,
            onnx_path=None,
            tokens_path=None,
            voices_path=None,
            model_type="pocket",
            language="en-us",
            display_language=None,
            sample_rate=24000,
            n_speakers=1,
            speakers=[],
            speaker_map={},
            default_speaker=None,
            max_token_len=None,
            per_sentence=False,
            metadata={},
            pocket_files=pocket_files,
            supports_cloning=True,
            requires_espeak=False,
        )

    onnx_path = _select_onnx_file(model_dir)
    tokens_path = model_dir / "tokens.txt"
    if not tokens_path.is_file():
        raise ModelDiscoveryError(f"Missing required tokens.txt in {model_dir}")

    try:
        meta = read_onnx_metadata(onnx_path)
    except (OSError, OnnxMetadataError) as exc:
        raise ModelDiscoveryError(f"Failed to read ONNX metadata from {onnx_path}: {exc}") from exc

    model_type = meta.get("model_type", "").strip()
    if model_type not in SUPPORTED_MODEL_TYPES or model_type == "pocket":
        raise ModelDiscoveryError(
            f"Unsupported or missing model_type {model_type!r} in {onnx_path}"
        )

    voices_candidate = model_dir / "voices.bin"
    voices_path: Path | None = voices_candidate if voices_candidate.is_file() else None
    if model_type in _VOICES_REQUIRED_TYPES and voices_path is None:
        raise ModelDiscoveryError(f"Missing required voices.bin for {model_type} in {model_dir}")

    sample_rate = _parse_positive_int(meta, "sample_rate")
    raw_n_speakers = meta.get("n_speakers", "").strip()
    n_speakers = _parse_positive_int(meta, "n_speakers") if raw_n_speakers else 1

    speakers, speaker_map = _build_speakers(meta, n_speakers)
    if not raw_n_speakers:
        n_speakers = len(speakers)

    raw_max_token = meta.get("max_token_len", "").strip()
    max_token_len = _parse_positive_int(meta, "max_token_len") if raw_max_token else None
    per_sentence = model_type == "kitten-tts" or max_token_len is not None

    # ONNX "voice" holds the espeak-ng language tag; distinct from human-readable "language".
    language = meta.get("voice", "").strip().lower() or "en-us"
    display_language = meta.get("language", "").strip() or None

    return DiscoveredTtsModel(
        id=model_id,
        pack=builtin.name if builtin is not None else None,
        model_dir=model_dir,
        onnx_path=onnx_path,
        tokens_path=tokens_path,
        voices_path=voices_path,
        model_type=model_type,
        language=language,
        display_language=display_language,
        sample_rate=sample_rate,
        n_speakers=n_speakers,
        speakers=speakers,
        speaker_map=speaker_map,
        default_speaker=speakers[0],
        max_token_len=max_token_len,
        per_sentence=per_sentence,
        metadata=meta,
        pocket_files=None,
        supports_cloning=False,
        requires_espeak=True,
    )


def _choose_default_tts(data_dir: Path, valid_by_id: dict[str, DiscoveredTtsModel]) -> str | None:
    if not valid_by_id:
        return None
    configured = read_config(data_dir).get("default_tts")
    if isinstance(configured, str) and configured in valid_by_id:
        return configured
    for dir_name in BUILTIN_FALLBACK_ORDER:
        if dir_name in valid_by_id:
            return dir_name
    return sorted(valid_by_id)[0]


def discover_data_dir(data_dir: Path) -> DataDirDiscovery:
    """Inspect a scenevoice-local data directory completely offline."""
    valid_models: list[DiscoveredTtsModel] = []
    invalid_dirs: dict[str, str] = {}
    models_root = tts_models_dir(data_dir)

    if models_root.is_dir():
        for entry in sorted(models_root.iterdir(), key=lambda p: p.name):
            if not entry.is_dir():
                continue
            try:
                valid_models.append(discover_tts_model(entry))
            except ModelDiscoveryError as exc:
                invalid_dirs[entry.name] = str(exc)

    valid_by_id = {m.id: m for m in valid_models}
    return DataDirDiscovery(
        data_dir=data_dir,
        espeak_ready=espeak_ready(data_dir),
        asr_ready=asr_ready(data_dir),
        tts_models=valid_models,
        invalid_tts_dirs=invalid_dirs,
        default_tts=_choose_default_tts(data_dir, valid_by_id),
    )


def resolve_tts_model(
    data_dir: Path,
    tts_model: str | Path | None = None,
) -> DiscoveredTtsModel:
    """Resolve the active TTS model from default priority, pack name, cached id, or custom dir."""
    if tts_model is None:
        state = discover_data_dir(data_dir)
        if state.default_tts is None:
            raise ModelDiscoveryError(f"No valid TTS models found in {tts_models_dir(data_dir)}")
        for model in state.tts_models:
            if model.id == state.default_tts:
                return model
        raise ModelDiscoveryError(f"Default TTS model {state.default_tts!r} could not be loaded")

    if isinstance(tts_model, str):
        if not tts_model.strip():
            raise ModelDiscoveryError("TTS model specifier must not be empty")
        if "/" not in tts_model and "\\" not in tts_model and tts_model not in (".", ".."):
            pack = PACK_BY_NAME.get(tts_model)
            if pack is not None and (pack_dir := tts_models_dir(data_dir) / pack.dir_name).is_dir():
                return discover_tts_model(pack_dir)
            if (cached_dir := tts_models_dir(data_dir) / tts_model).is_dir():
                return discover_tts_model(cached_dir)

    candidate = Path(tts_model).expanduser()
    if candidate.is_dir():
        return discover_tts_model(candidate)

    raise ModelDiscoveryError(f"TTS model not found: {tts_model}")
