"""Offline P0 tests for scenevoice-local paths, ONNX metadata, and discovery."""

from __future__ import annotations

import builtins
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest

import scenevoice_local.paths as local_paths
from scenevoice_local.discovery import (
    ASR_REPO_DIR_NAME,
    BUILTIN_TTS_PACKS,
    PACK_BY_NAME,
    SUPPORTED_MODEL_TYPES,
    ModelDiscoveryError,
    PocketModelFiles,
    asr_ready,
    discover_data_dir,
    discover_tts_model,
    resolve_tts_model,
)
from scenevoice_local.onnx_meta import (
    MAX_METADATA_BYTES,
    OnnxMetadataError,
    read_onnx_metadata,
)
from scenevoice_local.paths import (
    ESPEAK_MARKER_FILES,
    ESPEAK_MAX_PATH_LEN,
    espeak_ready,
    read_config,
    resolve_data_dir,
    write_config,
)


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _encode_ld(field_num: int, payload: bytes) -> bytes:
    tag = (field_num << 3) | 2
    return _encode_varint(tag) + _encode_varint(len(payload)) + payload


def _encode_onnx_bytes(
    metadata: dict[str, str],
    *,
    graph_weight_bytes: int = 0,
) -> bytes:
    parts = bytearray()
    # Field 1: ir_version (varint = 8)
    parts += _encode_varint((1 << 3) | 0) + _encode_varint(8)
    # Field 7: graph (length-delimited synthetic weights payload)
    if graph_weight_bytes > 0:
        parts += _encode_ld(7, b"\x00" * graph_weight_bytes)
    # Field 14: metadata_props (repeated StringStringEntryProto)
    for key, value in metadata.items():
        entry = _encode_ld(1, key.encode("utf-8")) + _encode_ld(2, value.encode("utf-8"))
        parts += _encode_ld(14, entry)
    return bytes(parts)


def _write_model_dir(
    model_dir: Path,
    metadata: dict[str, str],
    *,
    onnx_name: str = "model.onnx",
    include_tokens: bool = True,
    include_voices: bool = False,
) -> Path:
    model_dir.mkdir(parents=True, exist_ok=True)
    if onnx_name:
        (model_dir / onnx_name).write_bytes(_encode_onnx_bytes(metadata))
    if include_tokens:
        (model_dir / "tokens.txt").write_text("a 0\n", encoding="utf-8")
    if include_voices:
        (model_dir / "voices.bin").write_bytes(b"voices")
    return model_dir


def _make_valid_espeak_dir(data_dir: Path) -> Path:
    edir = data_dir / "espeak-ng-data"
    edir.mkdir(parents=True, exist_ok=True)
    for marker in ESPEAK_MARKER_FILES:
        (edir / marker).write_bytes(b"ok")
    return edir


# ---------------------------------------------------------------------------
# P0: OS data-dir precedence & atomic config I/O
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cli_arg", "env", "platform", "expected_suffix"),
    [
        ("/cli/override", {"SCENEVOICE_LOCAL_DATA_DIR": "/env/dir"}, "linux", Path("/cli/override")),
        (None, {"SCENEVOICE_LOCAL_DATA_DIR": "/env/dir", "XDG_DATA_HOME": "/xdg"}, "linux", Path("/env/dir")),
        (None, {"LOCALAPPDATA": "/win/local"}, "win32", Path("/win/local/scenevoice-local")),
        (None, {}, "win32", Path("/fakehome/AppData/Local/scenevoice-local")),
        (None, {"XDG_DATA_HOME": "/xdg/data"}, "linux", Path("/xdg/data/scenevoice-local")),
        (None, {"XDG_DATA_HOME": "relative/xdg"}, "darwin", Path("/fakehome/.local/share/scenevoice-local")),
        (None, {}, "linux", Path("/fakehome/.local/share/scenevoice-local")),
    ],
)
def test_p0_data_dir_precedence(
    cli_arg: str | None,
    env: dict[str, str],
    platform: str,
    expected_suffix: Path,
) -> None:
    """P0: OS data-dir precedence resolves CLI > env > OS standard > fallback and ignores relative XDG."""
    got = resolve_data_dir(
        cli_arg,
        env=env,
        platform=platform,
        home=Path("/fakehome"),
    )
    assert got == expected_suffix


def test_p0_atomic_config_round_trip(tmp_path: Path) -> None:
    """P0: config.json reads empty when absent and round-trips atomically."""
    data_dir = tmp_path / "cfg"
    assert read_config(data_dir) == {}
    write_config(data_dir, {"default_tts": "kokoro-en-v0_19"})
    assert read_config(data_dir) == {"default_tts": "kokoro-en-v0_19"}


# ---------------------------------------------------------------------------
# P0: espeak_ready & asr_ready on-disk checks
# ---------------------------------------------------------------------------


@pytest.fixture
def short_tmp() -> Iterator[Path]:
    """Short temp directory so <dir>/espeak-ng-data stays well below 140 chars on macOS/Windows."""
    with tempfile.TemporaryDirectory(prefix="svl-") as d:
        yield Path(d)


def test_p0_espeak_ready_valid_and_missing_marker(short_tmp: Path) -> None:
    """P0: espeak_ready requires real dir with phontab, phonindex, and phondata."""
    data_dir = short_tmp / "d"
    edir = _make_valid_espeak_dir(data_dir)
    assert espeak_ready(data_dir) is True

    (edir / "phondata").unlink()
    assert espeak_ready(data_dir) is False


@pytest.mark.skipif(sys.platform == "win32", reason="symlink creation requires privileges on win32")
def test_p0_espeak_ready_rejects_symlink(short_tmp: Path) -> None:
    """P0: espeak_ready rejects symlinked espeak-ng-data directories."""
    valid_dir = short_tmp / "real"
    _make_valid_espeak_dir(valid_dir)
    assert espeak_ready(valid_dir) is True

    sym_data_dir = short_tmp / "sym"
    sym_data_dir.mkdir()
    (sym_data_dir / "espeak-ng-data").symlink_to(valid_dir / "espeak-ng-data")
    assert espeak_ready(sym_data_dir) is False


def test_p0_espeak_ready_rejects_path_over_140_chars(short_tmp: Path) -> None:
    """P0: espeak_ready rejects resolved espeak-ng-data paths exceeding 140 chars."""
    short_dir = short_tmp / "ok"
    _make_valid_espeak_dir(short_dir)
    assert espeak_ready(short_dir) is True

    # Build a nested directory whose resolved espeak-ng-data path is > 140 chars.
    nested = short_tmp
    while len(str((nested / "espeak-ng-data").resolve())) <= ESPEAK_MAX_PATH_LEN:
        nested = nested / ("a" * 20)
    _make_valid_espeak_dir(nested)
    assert len(str((nested / "espeak-ng-data").resolve())) > ESPEAK_MAX_PATH_LEN
    assert espeak_ready(nested) is False


def test_p0_asr_ready_requires_snapshot_markers(tmp_path: Path) -> None:
    """P0: asr_ready requires snapshot dir with config.json, model.bin, tokenizer.json."""
    data_dir = tmp_path / "asr-data"
    snap = data_dir / "models" / "asr" / ASR_REPO_DIR_NAME / "snapshots" / "rev123"
    snap.mkdir(parents=True)
    for name in ("config.json", "model.bin", "tokenizer.json"):
        (snap / name).write_bytes(b"x")
    assert asr_ready(data_dir) is True

    (snap / "model.bin").unlink()
    assert asr_ready(data_dir) is False


# ---------------------------------------------------------------------------
# P0: Pure-Python ONNX protobuf wire-format reader
# ---------------------------------------------------------------------------


def test_p0_onnx_meta_seeks_past_field7_without_reading_weights(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0: ONNX reader parses field 14 metadata_props while seek()-skipping field 7 weights."""
    weight_size = 2 * 1024 * 1024  # 2 MiB synthetic weight payload
    onnx_file = tmp_path / "model.onnx"
    onnx_file.write_bytes(
        _encode_onnx_bytes(
            {"model_type": "kokoro", "sample_rate": "24000", "voice": "en-us"},
            graph_weight_bytes=weight_size,
        )
    )

    bytes_read = 0
    real_open = builtins.open

    class _CountingReader:
        def __init__(self, raw: Any) -> None:
            self._raw = raw

        def read(self, size: int = -1) -> bytes:
            nonlocal bytes_read
            chunk = self._raw.read(size)
            bytes_read += len(chunk)
            return chunk

        def seek(self, offset: int, whence: int = 0) -> int:
            return self._raw.seek(offset, whence)

        def tell(self) -> int:
            return self._raw.tell()

        def fileno(self) -> int:
            return self._raw.fileno()

        def __enter__(self) -> _CountingReader:
            return self

        def __exit__(self, *exc: object) -> None:
            self._raw.close()

    def _wrapped_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        raw = real_open(file, mode, *args, **kwargs)
        if Path(file) == onnx_file and "b" in mode:
            return _CountingReader(raw)
        return raw

    monkeypatch.setattr(builtins, "open", _wrapped_open)
    meta = read_onnx_metadata(onnx_file)
    assert meta == {"model_type": "kokoro", "sample_rate": "24000", "voice": "en-us"}
    assert bytes_read < 4096


def test_p0_onnx_meta_rejects_seek_past_eof(tmp_path: Path) -> None:
    """P0: ONNX reader rejects malformed length/varint that would seek past EOF."""
    bad_file = tmp_path / "truncated.onnx"
    # Field 7 (wire type 2) declaring a length of 999999 bytes on a tiny file.
    bad_file.write_bytes(_encode_varint((7 << 3) | 2) + _encode_varint(999_999) + b"\x00\x00")
    with pytest.raises(OnnxMetadataError):
        read_onnx_metadata(bad_file)


def test_p0_onnx_meta_caps_field14_at_1mib(tmp_path: Path) -> None:
    """P0: ONNX reader caps total field-14 metadata reads at 1 MiB."""
    oversized_file = tmp_path / "oversized.onnx"
    big_val = "x" * (MAX_METADATA_BYTES + 1024)
    oversized_file.write_bytes(_encode_onnx_bytes({"huge": big_val}))
    with pytest.raises(OnnxMetadataError):
        read_onnx_metadata(oversized_file)


# ---------------------------------------------------------------------------
# P0: TTS model discovery, speaker mapping & default fallback priority
# ---------------------------------------------------------------------------


def test_p0_discover_kokoro_speaker_order_voice_key_and_pack(tmp_path: Path) -> None:
    """P0: Kokoro preserves speaker_names order validated against speaker2id, uses voice key, sets pack."""
    model_dir = _write_model_dir(
        tmp_path / "kokoro-en-v0_19",
        {
            "model_type": "kokoro",
            "sample_rate": "24000",
            "n_speakers": "3",
            "voice": "en-gb",
            "language": "English",
            "speaker_names": "af_bella,af_heart,am_adam",
            "speaker2id": "am_adam->2,af_bella->0,af_heart->1",
        },
        include_voices=True,
    )
    model = discover_tts_model(model_dir)
    assert model.id == "kokoro-en-v0_19"
    assert model.pack == "kokoro"
    assert model.model_type == "kokoro"
    assert model.language == "en-gb"
    assert model.display_language == "English"
    assert model.sample_rate == 24000
    assert model.speakers == ["af_bella", "af_heart", "am_adam"]
    assert model.speaker_map == {"af_bella": 0, "af_heart": 1, "am_adam": 2}
    assert model.default_speaker == "af_bella"
    assert model.per_sentence is False
    assert model.voices_path == model_dir / "voices.bin"


def test_p0_discover_kitten_and_max_token_len_set_per_sentence(tmp_path: Path) -> None:
    """P0: kitten-tts and max_token_len both flag per_sentence=True."""
    kitten_dir = _write_model_dir(
        tmp_path / "kitten-nano-en-v0_8-int8",
        {
            "model_type": "kitten-tts",
            "sample_rate": "24000",
            "n_speakers": "2",
            "speaker2id": "expr-voice-2-f->1,expr-voice-1-m->0",
        },
        onnx_name="model.int8.onnx",
        include_voices=True,
    )
    kitten = discover_tts_model(kitten_dir)
    assert kitten.pack == "kitten"
    assert kitten.per_sentence is True
    assert kitten.language == "en-us"  # fallback when ONNX "voice" missing
    assert kitten.speakers == ["expr-voice-1-m", "expr-voice-2-f"]  # sorted by integer id
    assert kitten.default_speaker == "expr-voice-1-m"

    vits_capped_dir = _write_model_dir(
        tmp_path / "custom-capped-vits",
        {
            "model_type": "vits",
            "sample_rate": "22050",
            "n_speakers": "1",
            "max_token_len": "256",
        },
    )
    vits_capped = discover_tts_model(vits_capped_dir)
    assert vits_capped.pack is None
    assert vits_capped.max_token_len == 256
    assert vits_capped.per_sentence is True


def test_p0_discover_single_and_multi_unnamed_speakers(tmp_path: Path) -> None:
    """P0: Piper n_speakers=1 exposes ['default'] (mapping 'default'/'0'->0); unnamed n>1 exposes ['0'..'n-1']."""
    piper_dir = _write_model_dir(
        tmp_path / "vits-piper-en_US-lessac-medium",
        {
            "model_type": "vits",
            "sample_rate": "22050",
            "n_speakers": "1",
            "voice": "en-us",
        },
    )
    piper = discover_tts_model(piper_dir)
    assert piper.pack == "piper"
    assert piper.speakers == ["default"]
    assert piper.speaker_map == {"default": 0, "0": 0}
    assert piper.default_speaker == "default"
    assert piper.voices_path is None

    multi_dir = _write_model_dir(
        tmp_path / "custom-multi-vits",
        {
            "model_type": "vits",
            "sample_rate": "22050",
            "n_speakers": "3",
        },
    )
    multi = discover_tts_model(multi_dir)
    assert multi.pack is None
    assert multi.speakers == ["0", "1", "2"]
    assert multi.speaker_map == {"0": 0, "1": 1, "2": 2}
    assert multi.default_speaker == "0"


def test_p0_onnx_selection_and_validation_errors(tmp_path: Path) -> None:
    """P0: .onnx selection prefers unique model.onnx/model.int8.onnx and rejects 0, ambiguous, bad type, missing siblings."""
    # Prefer unique model.onnx over extra auxiliary onnx
    multi_onnx = _write_model_dir(
        tmp_path / "prefer-model",
        {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"},
        onnx_name="model.onnx",
    )
    (multi_onnx / "aux.onnx").write_bytes(b"ignored")
    assert discover_tts_model(multi_onnx).onnx_path == multi_onnx / "model.onnx"

    # Ambiguous when both model.onnx and model.int8.onnx exist
    (multi_onnx / "model.int8.onnx").write_bytes(b"ambiguous")
    with pytest.raises(ModelDiscoveryError):
        discover_tts_model(multi_onnx)

    # Zero .onnx files
    empty_dir = tmp_path / "no-onnx"
    empty_dir.mkdir()
    (empty_dir / "tokens.txt").write_text("a 0\n", encoding="utf-8")
    with pytest.raises(ModelDiscoveryError):
        discover_tts_model(empty_dir)

    # Unsupported model_type
    bad_type = _write_model_dir(
        tmp_path / "bad-type",
        {"model_type": "matcha", "sample_rate": "22050", "n_speakers": "1"},
    )
    with pytest.raises(ModelDiscoveryError):
        discover_tts_model(bad_type)

    # Missing tokens.txt
    no_tokens = _write_model_dir(
        tmp_path / "no-tokens",
        {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"},
        include_tokens=False,
    )
    with pytest.raises(ModelDiscoveryError):
        discover_tts_model(no_tokens)

    # Missing voices.bin for kokoro
    no_voices = _write_model_dir(
        tmp_path / "no-voices",
        {"model_type": "kokoro", "sample_rate": "24000", "n_speakers": "1"},
        include_voices=False,
    )
    with pytest.raises(ModelDiscoveryError):
        discover_tts_model(no_voices)


def test_p0_default_tts_fallback_priority_and_resolve(tmp_path: Path) -> None:
    """P0: default TTS follows config.json -> kokoro -> kitten -> piper -> pocket -> sorted remaining; resolve supports custom dir."""
    assert len(BUILTIN_TTS_PACKS) == 4

    data_dir = tmp_path / "data"
    models_root = data_dir / "models" / "tts"

    # 1. Only custom dirs -> sorted remaining
    _write_model_dir(models_root / "z-custom", {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"})
    _write_model_dir(models_root / "a-custom", {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"})
    assert discover_data_dir(data_dir).default_tts == "a-custom"

    # 2. Add piper -> piper beats custom
    _write_model_dir(
        models_root / "vits-piper-en_US-lessac-medium",
        {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"},
    )
    assert discover_data_dir(data_dir).default_tts == "vits-piper-en_US-lessac-medium"

    # 3. Add kitten -> kitten beats piper
    _write_model_dir(
        models_root / "kitten-nano-en-v0_8-int8",
        {"model_type": "kitten-tts", "sample_rate": "24000", "n_speakers": "1"},
        include_voices=True,
    )
    assert discover_data_dir(data_dir).default_tts == "kitten-nano-en-v0_8-int8"

    # 4. Add kokoro -> kokoro beats kitten
    _write_model_dir(
        models_root / "kokoro-en-v0_19",
        {"model_type": "kokoro", "sample_rate": "24000", "n_speakers": "1"},
        include_voices=True,
    )
    assert discover_data_dir(data_dir).default_tts == "kokoro-en-v0_19"

    # 5. config.json["default_tts"] overrides built-in priority when valid
    write_config(data_dir, {"default_tts": "z-custom"})
    assert discover_data_dir(data_dir).default_tts == "z-custom"
    assert resolve_tts_model(data_dir).id == "z-custom"

    # 6. resolve_tts_model supports built-in pack name and external custom directory
    assert resolve_tts_model(data_dir, "kokoro").id == "kokoro-en-v0_19"
    external_dir = _write_model_dir(
        tmp_path / "external-model",
        {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"},
    )
    resolved_external = resolve_tts_model(data_dir, external_dir)
    assert resolved_external.id == "external-model"
    assert resolved_external.pack is None


def test_p1_resolve_tts_model_rejects_empty_and_resolves_relative_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1: resolve_tts_model rejects empty strings, does not treat '.'/'..'/slashes as cached IDs, and resolves '.'/'..' id."""
    data_dir = tmp_path / "data"
    models_root = data_dir / "models" / "tts"
    _write_model_dir(
        models_root / "cached-model",
        {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"},
    )
    cwd_model = _write_model_dir(
        tmp_path / "cwd-model",
        {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"},
    )
    subdir = cwd_model / "nested"
    subdir.mkdir()

    # Empty / whitespace string must fail even when cwd is a valid model dir
    monkeypatch.chdir(cwd_model)
    with pytest.raises(ModelDiscoveryError):
        resolve_tts_model(data_dir, "")
    with pytest.raises(ModelDiscoveryError):
        resolve_tts_model(data_dir, "   ")

    # '.' resolves cwd_model directly (not models/tts/.) and derives real directory name as id
    dot_resolved = resolve_tts_model(data_dir, ".")
    assert dot_resolved.id == "cwd-model"
    assert dot_resolved.model_dir.resolve() == cwd_model.resolve()

    # '..' from nested subdir resolves cwd_model and derives real directory name as id
    monkeypatch.chdir(subdir)
    dotdot_resolved = resolve_tts_model(data_dir, "..")
    assert dotdot_resolved.id == "cwd-model"
    assert dotdot_resolved.model_dir.resolve() == cwd_model.resolve()

    # Relative path with slash resolves relative to cwd, not cached models_root
    sibling = _write_model_dir(
        tmp_path / "sibling-model",
        {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"},
    )
    monkeypatch.chdir(cwd_model)
    rel_resolved = resolve_tts_model(data_dir, "../sibling-model")
    assert rel_resolved.id == "sibling-model"
    assert rel_resolved.model_dir.resolve() == sibling.resolve()


def test_p1_resolve_data_dir_posix_xdg_uses_posix_absoluteness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P1: POSIX XDG_DATA_HOME absoluteness uses PurePosixPath so Windows host tests with platform='linux' pass."""
    monkeypatch.setattr(local_paths, "Path", PureWindowsPath)
    got = resolve_data_dir(
        None,
        env={"XDG_DATA_HOME": "/xdg/data"},
        platform="linux",
        home=PureWindowsPath("/fakehome"),  # type: ignore[arg-type]
    )
    assert got == PureWindowsPath("/xdg/data") / "scenevoice-local"


# ---------------------------------------------------------------------------
# P0: Pocket TTS built-in pack & 7-file layout discovery
# ---------------------------------------------------------------------------


def _write_pocket_dir(model_dir: Path, *, int8: bool = True) -> Path:
    model_dir.mkdir(parents=True, exist_ok=True)
    suffix = ".int8.onnx" if int8 else ".onnx"
    for stem in ("lm_flow", "lm_main", "encoder", "decoder", "text_conditioner"):
        # Zero ONNX metadata bytes (Pocket ONNX files have no model_type/sample_rate metadata).
        (model_dir / f"{stem}{suffix}").write_bytes(b"")
    (model_dir / "vocab.json").write_text("{}", encoding="utf-8")
    (model_dir / "token_scores.json").write_text("{}", encoding="utf-8")
    return model_dir


def test_p0_pocket_builtin_pack_and_discovery_int8_and_fp32(tmp_path: Path) -> None:
    """P0: Pocket built-in pack and 7-file int8/fp32 layout discover without ONNX metadata and expose cloning/espeak flags."""
    assert "pocket" in SUPPORTED_MODEL_TYPES
    assert "pocket" in PACK_BY_NAME
    pocket_pack = PACK_BY_NAME["pocket"]
    assert pocket_pack.dir_name == "sherpa-onnx-pocket-tts-int8-2026-01-26"
    assert (
        pocket_pack.url
        == "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/sherpa-onnx-pocket-tts-int8-2026-01-26.tar.bz2"
    )
    assert pocket_pack.requires_espeak is False
    for name in ("kokoro", "kitten", "piper"):
        assert PACK_BY_NAME[name].requires_espeak is True

    # Built-in int8 Pocket folder
    builtin_dir = _write_pocket_dir(tmp_path / "sherpa-onnx-pocket-tts-int8-2026-01-26", int8=True)
    builtin_model = discover_tts_model(builtin_dir)
    assert builtin_model.id == "sherpa-onnx-pocket-tts-int8-2026-01-26"
    assert builtin_model.pack == "pocket"
    assert builtin_model.model_type == "pocket"
    assert builtin_model.supports_cloning is True
    assert builtin_model.requires_espeak is False
    assert builtin_model.sample_rate == 24000
    assert builtin_model.language == "en-us"
    assert builtin_model.n_speakers == 1
    assert builtin_model.speakers == []
    assert builtin_model.speaker_map == {}
    assert builtin_model.default_speaker is None
    assert builtin_model.per_sentence is False
    assert builtin_model.onnx_path is None
    assert builtin_model.tokens_path is None
    assert builtin_model.pocket_files == PocketModelFiles(
        lm_flow=builtin_dir / "lm_flow.int8.onnx",
        lm_main=builtin_dir / "lm_main.int8.onnx",
        encoder=builtin_dir / "encoder.int8.onnx",
        decoder=builtin_dir / "decoder.int8.onnx",
        text_conditioner=builtin_dir / "text_conditioner.int8.onnx",
        vocab_json=builtin_dir / "vocab.json",
        token_scores_json=builtin_dir / "token_scores.json",
    )

    # Custom fp32 Pocket folder (pack=None)
    fp32_dir = _write_pocket_dir(tmp_path / "my-custom-pocket-fp32", int8=False)
    fp32_model = discover_tts_model(fp32_dir)
    assert fp32_model.id == "my-custom-pocket-fp32"
    assert fp32_model.pack is None
    assert fp32_model.model_type == "pocket"
    assert fp32_model.supports_cloning is True
    assert fp32_model.requires_espeak is False
    assert fp32_model.default_speaker is None
    assert fp32_model.pocket_files == PocketModelFiles(
        lm_flow=fp32_dir / "lm_flow.onnx",
        lm_main=fp32_dir / "lm_main.onnx",
        encoder=fp32_dir / "encoder.onnx",
        decoder=fp32_dir / "decoder.onnx",
        text_conditioner=fp32_dir / "text_conditioner.onnx",
        vocab_json=fp32_dir / "vocab.json",
        token_scores_json=fp32_dir / "token_scores.json",
    )

    # Existing Piper model emits supports_cloning=False, requires_espeak=True, non-null default_speaker
    piper_dir = _write_model_dir(
        tmp_path / "vits-piper-en_US-lessac-medium",
        {"model_type": "vits", "sample_rate": "22050", "n_speakers": "1"},
    )
    piper_model = discover_tts_model(piper_dir)
    assert piper_model.supports_cloning is False
    assert piper_model.requires_espeak is True
    assert piper_model.default_speaker == "default"
    assert piper_model.pocket_files is None


def test_p0_pocket_discovery_rejects_ambiguous_stem_and_missing_files(tmp_path: Path) -> None:
    """P0: Pocket discovery fails with ModelDiscoveryError on duplicate int8+fp32 stem or missing required files."""
    # Both int8 and fp32 for same stem -> ambiguous
    ambig_dir = _write_pocket_dir(tmp_path / "pocket-ambig", int8=True)
    (ambig_dir / "lm_flow.onnx").write_bytes(b"")
    with pytest.raises(ModelDiscoveryError, match="lm_flow"):
        discover_tts_model(ambig_dir)

    # Missing ONNX stem
    missing_stem = _write_pocket_dir(tmp_path / "pocket-missing-stem", int8=True)
    (missing_stem / "decoder.int8.onnx").unlink()
    with pytest.raises(ModelDiscoveryError, match="decoder"):
        discover_tts_model(missing_stem)

    # Missing vocab.json
    missing_vocab = _write_pocket_dir(tmp_path / "pocket-missing-vocab", int8=True)
    (missing_vocab / "vocab.json").unlink()
    with pytest.raises(ModelDiscoveryError, match="vocab.json"):
        discover_tts_model(missing_vocab)

    # Missing token_scores.json
    missing_scores = _write_pocket_dir(tmp_path / "pocket-missing-scores", int8=True)
    (missing_scores / "token_scores.json").unlink()
    with pytest.raises(ModelDiscoveryError, match="token_scores.json"):
        discover_tts_model(missing_scores)
