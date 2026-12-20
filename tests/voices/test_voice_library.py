"""Voice Library core, path safety, WAV normalization, and atomic CRUD tests (WS77 Slice A)."""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import struct
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from scipy.io import wavfile

from scenevoice.synth.resolved_custom_voice import resolve_custom_voice
from scenevoice.tools.audio import CEILING
from scenevoice.voices import (
    ElevenLabsVoiceLink,
    InvalidVoiceSlugError,
    VoiceAlreadyExistsError,
    VoiceAudioError,
    VoiceCorruptError,
    VoiceLibraryError,
    VoiceNotFoundError,
    VoiceRecord,
    add_normalized_voice_bytes,
    add_voice,
    add_voice_bytes,
    check_add_voice_target,
    check_remove_voice,
    clear_voice_elevenlabs,
    get_voice,
    list_voices,
    normalize_wav_bytes,
    normalize_wav_file,
    remove_voice,
    set_voice_elevenlabs,
    validate_slug,
    verify_normalized_wav_bytes,
    voice_wav_path,
    voices_dir,
)
from scenevoice.voices.schema import record_from_dict, record_to_dict


def _make_wav_bytes(
    *,
    rate: int = 24000,
    duration_s: float = 2.0,
    amplitude: float = 0.5,
    channels: int = 1,
    fmt: str = "int16",
    freq: float = 440.0,
) -> bytes:
    n_frames = int(round(rate * duration_s))
    t = np.arange(n_frames, dtype=np.float64) / float(rate)
    mono = amplitude * np.sin(2.0 * math.pi * freq * t)
    signal = np.column_stack([mono] * channels) if channels > 1 else mono

    if fmt == "int24":
        scaled = np.rint(np.clip(signal, -1.0, 1.0) * 8388607.0).astype("<i4").reshape(-1)
        raw = scaled.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
        block_align = channels * 3
        byte_rate = rate * block_align
        hdr = struct.pack(
            "<4sI4s4sIHHIIHH4sI",
            b"RIFF",
            36 + len(raw),
            b"WAVE",
            b"fmt ",
            16,
            1,
            channels,
            rate,
            byte_rate,
            block_align,
            24,
            b"data",
            len(raw),
        )
        return hdr + raw

    if fmt == "uint8":
        arr = np.rint(np.clip(signal, -1.0, 1.0) * 127.0 + 128.0).astype(np.uint8)
    elif fmt == "int16":
        arr = np.rint(np.clip(signal, -1.0, 1.0) * 32767.0).astype("<i2")
    elif fmt == "int32":
        arr = np.rint(np.clip(signal, -1.0, 1.0) * 2147483647.0).astype("<i4")
    elif fmt == "float32":
        arr = signal.astype(np.float32)
    elif fmt == "float64":
        arr = signal.astype(np.float64)
    else:
        raise ValueError(f"unknown fmt: {fmt}")

    buf = io.BytesIO()
    wavfile.write(buf, rate, arr)
    return buf.getvalue()


def _write_wav(path: Path, **kwargs: object) -> Path:
    path.write_bytes(_make_wav_bytes(**kwargs))  # type: ignore[arg-type]
    return path


def _read_pcm16(wav_bytes: bytes) -> tuple[int, int, int, np.ndarray]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
        rate = reader.getframerate()
        channels = reader.getnchannels()
        width = reader.getsampwidth()
        raw = reader.readframes(reader.getnframes())
    return rate, channels, width, np.frombuffer(raw, dtype="<i2")


# ---------------------------------------------------------------------------
# Directory resolution (P1)
# ---------------------------------------------------------------------------


def test_p1_voices_dir_uses_env_override_when_set(tmp_path: Path):
    # P1: SCENEVOICE_VOICES_DIR overrides default config location and keys-file override.
    custom = tmp_path / "custom-voices"
    env = {
        "SCENEVOICE_VOICES_DIR": str(custom),
        "SCENEVOICE_KEYS_FILE": str(tmp_path / "other" / "keys.env"),
    }
    assert voices_dir(env, home=tmp_path) == custom


def test_p1_voices_dir_defaults_to_sibling_of_keys_env_ignoring_keys_override(tmp_path: Path):
    # P1: Without SCENEVOICE_VOICES_DIR, voices dir is sibling of default keys.env, not SCENEVOICE_KEYS_FILE.
    cfg = tmp_path / "cfg"
    env = {
        "XDG_CONFIG_HOME": str(cfg),
        "APPDATA": str(cfg),
        "SCENEVOICE_KEYS_FILE": str(tmp_path / "override" / "keys.env"),
    }
    assert voices_dir(env, home=tmp_path) == cfg / "scenevoice" / "voices"


# ---------------------------------------------------------------------------
# Slug grammar & path safety (P0 / security: read/write/delete outside project or workspace)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("slug", ["a", "narrator-01", "a" + "b" * 62 + "0"])
def test_p1_validate_slug_accepts_valid_boundaries(slug: str):
    # P1: Valid 1..64 lowercase ASCII alphanumeric/hyphen slugs are accepted.
    assert validate_slug(slug) == slug


@pytest.mark.parametrize(
    "bad_slug",
    [
        "",
        "-leading",
        "trailing-",
        "Upper",
        "bad_char",
        "../escape",
        "valid\n",
        "a" * 65,
    ],
)
def test_security_validate_slug_rejects_invalid_and_traversal_inputs(bad_slug: str):
    # Security (read/write/delete outside project or workspace): slug grammar rejects traversal,
    # trailing newline, uppercase, non-alphanumeric, and overflow lengths.
    with pytest.raises(InvalidVoiceSlugError):
        validate_slug(bad_slug)


# ---------------------------------------------------------------------------
# WAV validation & -1 dBFS ceiling normalization (P0 / P1)
# ---------------------------------------------------------------------------


def test_p0_normalize_resamples_stereo_and_applies_minus_1_dbfs_ceiling():
    # P0: Reference WAVs are normalized to 24 kHz mono 16-bit PCM with -1 dBFS ceiling.
    loud_stereo = _make_wav_bytes(rate=44100, duration_s=2.0, amplitude=1.0, channels=2, fmt="int16")
    result = normalize_wav_bytes(loud_stereo)
    rate, channels, width, pcm = _read_pcm16(result.wav_bytes)
    assert (rate, channels, width) == (24000, 1, 2)
    assert result.duration_s == pytest.approx(2.0, abs=0.002)
    assert result.sha256 == hashlib.sha256(result.wav_bytes).hexdigest()
    peak = float(np.max(np.abs(pcm.astype(np.int32)))) / 32768.0
    assert peak <= CEILING + 1e-4
    assert peak >= CEILING * 0.98


def test_p1_normalize_preserves_quiet_clip_below_ceiling_without_boosting():
    # P1: -1 dBFS ceiling leaves quiet clips below -1 dBFS untouched (never boosts).
    quiet = _make_wav_bytes(rate=24000, duration_s=2.0, amplitude=0.25, channels=1, fmt="float32")
    result = normalize_wav_bytes(quiet)
    _, _, _, pcm = _read_pcm16(result.wav_bytes)
    peak = float(np.max(np.abs(pcm.astype(np.int32)))) / 32768.0
    assert 0.22 <= peak <= 0.28


@pytest.mark.parametrize("fmt", ["uint8", "int16", "int24", "int32", "float32", "float64"])
def test_p1_normalize_unpacks_all_supported_wav_sample_formats(fmt: str):
    # P1: 8/16/24/32-bit int and 32/64-bit float WAVs decode and normalize cleanly.
    raw = _make_wav_bytes(rate=16000, duration_s=2.0, amplitude=0.4, channels=1, fmt=fmt)
    result = normalize_wav_bytes(raw)
    rate, channels, width, pcm = _read_pcm16(result.wav_bytes)
    assert (rate, channels, width) == (24000, 1, 2)
    peak = float(np.max(np.abs(pcm.astype(np.int32)))) / 32768.0
    assert 0.30 <= peak <= 0.50


@pytest.mark.parametrize(
    "bad_wav",
    [
        b"",
        b"ID3\x03\x00not-a-wav-mp3-bytes",
        _make_wav_bytes(rate=4000, duration_s=2.0),
        _make_wav_bytes(rate=200000, duration_s=2.0),
        _make_wav_bytes(rate=24000, duration_s=2.0, channels=3),
        _make_wav_bytes(rate=24000, duration_s=1.4),
        _make_wav_bytes(rate=24000, duration_s=30.1),
        _make_wav_bytes(rate=24000, duration_s=2.0, amplitude=0.0),
    ],
    ids=[
        "empty",
        "non-wav",
        "rate-too-low",
        "rate-too-high",
        "too-many-channels",
        "duration-too-short",
        "duration-too-long",
        "silent",
    ],
)
def test_p0_normalize_rejects_out_of_bounds_or_corrupt_wav(bad_wav: bytes):
    # P0: Invalid WAV format, sample rate, channel count, duration, or silence is rejected.
    with pytest.raises(VoiceAudioError):
        normalize_wav_bytes(bad_wav)


def test_p0_normalize_rejects_non_finite_samples():
    # P0: NaN/Inf float WAV samples are rejected before resampling.
    samples = np.full(24000 * 2, 0.25, dtype=np.float32)
    samples[100] = np.nan
    buf = io.BytesIO()
    wavfile.write(buf, 24000, samples)
    with pytest.raises(VoiceAudioError):
        normalize_wav_bytes(buf.getvalue())


def test_p0_normalize_file_rejects_oversized_wav_over_25_mib(tmp_path: Path):
    # P0: Input files exceeding 25 MiB are rejected before full decode.
    oversized = tmp_path / "huge.wav"
    oversized.write_bytes(b"\x00" * (25 * 1024 * 1024 + 1))
    with pytest.raises(VoiceAudioError):
        normalize_wav_file(oversized)


def test_p0_post_quantization_floor_rejects_near_threshold_clip_and_preserves_existing_on_force(
    tmp_path: Path,
):
    # P0: A float32 clip with raw peak > 1e-4 that quantizes below 1e-4 in 16-bit PCM
    # (3 / 32768 = 9.16e-5) is rejected BEFORE publishing or overwriting an existing voice.
    env = {"SCENEVOICE_VOICES_DIR": str(tmp_path / "voices")}
    good_src = _write_wav(tmp_path / "good.wav", amplitude=0.5)
    original = add_voice("narrator", good_src, name="Original", env=env)

    # 1.05e-4 > 1e-4 raw peak, but round(1.05e-4 * 32767) = 3 -> 3 / 32768 = 9.155e-5 < 1e-4
    borderline = _write_wav(tmp_path / "borderline.wav", amplitude=1.05e-4, fmt="float32")
    with pytest.raises(VoiceAudioError):
        add_voice("narrator", borderline, name="Broken", force=True, env=env)

    # Existing voice must remain intact and unchanged.
    after = get_voice("narrator", env=env)
    assert after == original
    assert hashlib.sha256(voice_wav_path("narrator", env=env).read_bytes()).hexdigest() == original.sha256


# ---------------------------------------------------------------------------
# Atomic CRUD lifecycle (P0 / P1)
# ---------------------------------------------------------------------------


def test_p1_list_voices_returns_empty_without_creating_dir_and_sorts_ascending(tmp_path: Path):
    # P1: list_voices returns [] without creating voices_dir when absent; once populated, sorts by slug.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    assert list_voices(env) == []
    assert not vdir.exists()

    # Positive control: adding voices populates and sorts ascending by slug.
    src = _write_wav(tmp_path / "ref.wav")
    add_voice("zeta", src, env=env)
    add_voice("alpha", src, env=env)
    assert [v.slug for v in list_voices(env)] == ["alpha", "zeta"]


def test_p0_add_get_wav_path_and_schema_roundtrip_with_0700_dirs(tmp_path: Path):
    # P0: add_voice writes 0700 dirs, normalized reference.wav, and full voice.json schema.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    src = _write_wav(tmp_path / "ref.wav", duration_s=2.1234, amplitude=0.6)

    rec = add_voice(
        "host-1",
        src,
        name="Host One",
        source="record",
        transcript="Hello world",
        design_prompt=None,
        env=env,
    )

    assert rec.slug == "host-1"
    assert rec.name == "Host One"
    assert rec.source == "record"
    assert rec.duration_s == round(rec.duration_s, 3)
    assert len(rec.sha256) == 64
    parsed_dt = datetime.fromisoformat(rec.created_at)
    assert parsed_dt.tzinfo is not None
    assert rec.transcript == "Hello world"
    assert rec.design_prompt is None
    assert rec.elevenlabs is None

    wav_file = voice_wav_path("host-1", env=env)
    assert wav_file == vdir / "host-1" / "reference.wav"
    assert hashlib.sha256(wav_file.read_bytes()).hexdigest() == rec.sha256
    assert get_voice("host-1", env=env) == rec

    raw_json = json.loads((vdir / "host-1" / "voice.json").read_text(encoding="utf-8"))
    assert set(raw_json.keys()) == {
        "slug",
        "name",
        "source",
        "created_at",
        "duration_s",
        "sha256",
        "transcript",
        "design_prompt",
        "elevenlabs",
    }
    assert raw_json["elevenlabs"] is None

    if os.name != "nt":
        assert (vdir.stat().st_mode & 0o777) == 0o700
        assert ((vdir / "host-1").stat().st_mode & 0o777) == 0o700


def test_p1_add_voice_rejects_duplicate_unless_force_true(tmp_path: Path):
    # P1: Duplicate slug fails with VoiceAlreadyExistsError unless force=True.
    env = {"SCENEVOICE_VOICES_DIR": str(tmp_path / "voices")}
    src1 = _write_wav(tmp_path / "v1.wav", duration_s=2.0)
    src2 = _write_wav(tmp_path / "v2.wav", duration_s=3.0)

    first = add_voice("dup", src1, name="First", env=env)
    with pytest.raises(VoiceAlreadyExistsError):
        add_voice("dup", src2, name="Second", env=env)
    assert get_voice("dup", env=env) == first

    updated = add_voice("dup", src2, name="Second", force=True, env=env)
    assert updated.name == "Second"
    assert updated.duration_s == pytest.approx(3.0, abs=0.002)
    assert get_voice("dup", env=env) == updated


def test_p1_failed_add_voice_leaves_no_half_written_dir(tmp_path: Path):
    # P1: A failed add_voice must not create a partial voice directory or leftover temp files.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"not a wav")

    with pytest.raises(VoiceAudioError):
        add_voice("broken", bad, env=env)

    assert not (vdir / "broken").exists()
    if vdir.exists():
        assert list(vdir.iterdir()) == []


def test_p1_remove_voice_deletes_entry_and_missing_raises(tmp_path: Path):
    # P1: remove_voice deletes an existing voice; removing or getting a missing slug raises VoiceNotFoundError.
    env = {"SCENEVOICE_VOICES_DIR": str(tmp_path / "voices")}
    src = _write_wav(tmp_path / "ref.wav")
    add_voice("temp-voice", src, env=env)

    remove_voice("temp-voice", env=env)
    with pytest.raises(VoiceNotFoundError):
        get_voice("temp-voice", env=env)
    with pytest.raises(VoiceNotFoundError):
        remove_voice("temp-voice", env=env)


# ---------------------------------------------------------------------------
# Symlink & corruption rejection (Security: read/write/delete outside project or workspace)
# ---------------------------------------------------------------------------


def test_security_add_voice_rejects_symlink_and_non_regular_input(tmp_path: Path):
    # Security (read/write/delete outside project or workspace): input WAV must be a regular non-symlink file.
    env = {"SCENEVOICE_VOICES_DIR": str(tmp_path / "voices")}
    real_wav = _write_wav(tmp_path / "real.wav")
    link_wav = tmp_path / "link.wav"
    link_wav.symlink_to(real_wav)

    with pytest.raises(VoiceAudioError):
        add_voice("from-link", link_wav, env=env)
    with pytest.raises(VoiceAudioError):
        add_voice("from-dir", tmp_path, env=env)

    # Positive control: regular file succeeds.
    rec = add_voice("from-real", real_wav, env=env)
    assert rec.slug == "from-real"


def test_security_symlink_entries_rejected_across_add_get_list_wav_path_and_remove(tmp_path: Path):
    # Security (read/write/delete outside project or workspace): symlinks at entry dir or file level
    # are rejected across add/get/list/voice_wav_path/remove without touching outside targets.
    vdir = tmp_path / "voices"
    vdir.mkdir(mode=0o700)
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_secret = outside_dir / "keep.txt"
    outside_secret.write_text("do not delete", encoding="utf-8")

    # Symlinked voice directory pointing outside voices_dir
    sym_entry = vdir / "evil"
    sym_entry.symlink_to(outside_dir)

    src = _write_wav(tmp_path / "ref.wav")
    with pytest.raises(VoiceCorruptError):
        add_voice("evil", src, force=True, env=env)
    with pytest.raises(VoiceCorruptError):
        get_voice("evil", env=env)
    with pytest.raises(VoiceCorruptError):
        voice_wav_path("evil", env=env)
    with pytest.raises(VoiceCorruptError):
        list_voices(env)
    with pytest.raises(VoiceCorruptError):
        remove_voice("evil", env=env)

    # Outside target must remain completely untouched.
    assert outside_secret.read_text(encoding="utf-8") == "do not delete"


def test_security_symlink_file_inside_voice_dir_rejected_on_get_wav_path_and_remove(tmp_path: Path):
    # Security (read/write/delete outside project or workspace): symlinked reference.wav or voice.json
    # inside a real voice dir is rejected by get_voice, voice_wav_path, and remove_voice.
    vdir = tmp_path / "voices"
    entry = vdir / "good"
    entry.mkdir(parents=True, mode=0o700)
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}

    outside_file = tmp_path / "outside.wav"
    outside_file.write_bytes(b"secret")
    (entry / "reference.wav").symlink_to(outside_file)
    (entry / "voice.json").write_text(
        json.dumps(
            {
                "slug": "good",
                "name": "Good",
                "source": "upload",
                "created_at": "2026-12-16T00:00:00Z",
                "duration_s": 2.0,
                "sha256": "0" * 64,
                "transcript": None,
                "design_prompt": None,
                "elevenlabs": None,
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(VoiceCorruptError):
        get_voice("good", env=env)
    with pytest.raises(VoiceCorruptError):
        voice_wav_path("good", env=env)
    with pytest.raises(VoiceCorruptError):
        remove_voice("good", env=env)
    assert outside_file.read_bytes() == b"secret"


def test_p1_list_voices_raises_on_corrupt_voice_json(tmp_path: Path):
    # P1: list_voices fails loudly with VoiceCorruptError on corrupt or tampered metadata.
    vdir = tmp_path / "voices"
    entry = vdir / "tampered"
    entry.mkdir(parents=True, mode=0o700)
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    (entry / "reference.wav").write_bytes(_make_wav_bytes())
    (entry / "voice.json").write_text("{not json", encoding="utf-8")

    with pytest.raises(VoiceCorruptError):
        list_voices(env)


# ---------------------------------------------------------------------------
# Byte-store, preflight validation, atomic force-overwrite, and safe reader (WS78 Slice A)
# ---------------------------------------------------------------------------


def test_p0_add_voice_bytes_validates_normalizes_and_stores_design_metadata(tmp_path: Path):
    # P0: add_voice_bytes validates/normalizes raw WAV bytes and stores source="design" metadata atomically.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    raw = _make_wav_bytes(rate=44100, duration_s=2.0, amplitude=0.9, channels=2, fmt="int16")

    rec = add_voice_bytes(
        "designed-host",
        raw,
        name="Designed Host",
        source="design",
        transcript="Welcome to the show.",
        design_prompt="Warm baritone podcast host",
        env=env,
    )

    assert rec.slug == "designed-host"
    assert rec.name == "Designed Host"
    assert rec.source == "design"
    assert rec.transcript == "Welcome to the show."
    assert rec.design_prompt == "Warm baritone podcast host"
    assert get_voice("designed-host", env=env) == rec
    wav_bytes = voice_wav_path("designed-host", env=env).read_bytes()
    assert hashlib.sha256(wav_bytes).hexdigest() == rec.sha256
    rate, channels, width, _ = _read_pcm16(wav_bytes)
    assert (rate, channels, width) == (24000, 1, 2)

    # force=True replaces existing voice via bytes
    raw2 = _make_wav_bytes(rate=24000, duration_s=3.0, amplitude=0.5, channels=1, fmt="int16")
    updated = add_voice_bytes(
        "designed-host",
        raw2,
        name="Designed Host v2",
        source="design",
        design_prompt="Crisp narrator",
        force=True,
        env=env,
    )
    assert updated.name == "Designed Host v2"
    assert updated.duration_s == pytest.approx(3.0, abs=0.002)
    assert get_voice("designed-host", env=env) == updated


def test_p0_add_voice_bytes_rejects_invalid_audio_and_duplicate_without_touching_disk(tmp_path: Path):
    # P0: add_voice_bytes never creates directories or modifies existing entries on invalid audio or duplicate slug.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}

    with pytest.raises(VoiceAudioError):
        add_voice_bytes("bad-audio", b"not-a-wav", env=env)
    assert not vdir.exists()

    good = _make_wav_bytes(duration_s=2.0)
    first = add_voice_bytes("existing", good, name="First", env=env)
    with pytest.raises(VoiceAlreadyExistsError):
        add_voice_bytes("existing", _make_wav_bytes(duration_s=3.0), name="Second", force=False, env=env)
    assert get_voice("existing", env=env) == first


def test_p0_check_add_voice_target_fails_fast_without_touching_disk(tmp_path: Path):
    # P0 / security (read/write outside workspace): check_add_voice_target matches add_voice validation
    # and symlink/child safety checks without creating directories or writing files.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}

    # Positive control: valid new slug passes without creating voices_dir
    check_add_voice_target("clean-slug", name="Clean", source="design", env=env)
    assert not vdir.exists()

    with pytest.raises(InvalidVoiceSlugError):
        check_add_voice_target("../escape", env=env)
    with pytest.raises(VoiceLibraryError):
        check_add_voice_target("valid-slug", name="   ", env=env)
    with pytest.raises(VoiceLibraryError):
        check_add_voice_target("valid-slug", source="invalid", env=env)  # type: ignore[arg-type]
    assert not vdir.exists()

    # Existing slug fails when force=False, succeeds when force=True on a clean entry
    add_voice("taken", _write_wav(tmp_path / "ref.wav"), env=env)
    with pytest.raises(VoiceAlreadyExistsError):
        check_add_voice_target("taken", force=False, env=env)
    check_add_voice_target("taken", force=True, env=env)

    # Symlinked target directory rejected even with force=True
    outside = tmp_path / "outside"
    outside.mkdir()
    (vdir / "sym-dir").symlink_to(outside)
    with pytest.raises(VoiceCorruptError):
        check_add_voice_target("sym-dir", force=True, env=env)

    # Symlinked child inside existing voice directory rejected when force=True
    outside_file = tmp_path / "outside.wav"
    outside_file.write_bytes(b"secret")
    (vdir / "taken" / "reference.wav").unlink()
    (vdir / "taken" / "reference.wav").symlink_to(outside_file)
    with pytest.raises(VoiceCorruptError):
        check_add_voice_target("taken", force=True, env=env)

    # Symlinked voice.json child rejected when force=True
    (vdir / "taken" / "reference.wav").unlink()
    (vdir / "taken" / "reference.wav").write_bytes(_make_wav_bytes())
    (vdir / "taken" / "voice.json").unlink()
    (vdir / "taken" / "voice.json").symlink_to(outside_file)
    with pytest.raises(VoiceCorruptError):
        check_add_voice_target("taken", force=True, env=env)


def test_p0_force_overwrite_restores_reference_wav_if_voice_json_replace_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    # P0: force=True replacement restores prior reference.wav and leaves original voice intact if voice.json replace fails.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    orig_wav = _write_wav(tmp_path / "orig.wav", duration_s=2.0, amplitude=0.4)
    new_wav = _write_wav(tmp_path / "new.wav", duration_s=3.0, amplitude=0.7)

    original = add_voice("atomic-host", orig_wav, name="Original", env=env)
    orig_wav_bytes = voice_wav_path("atomic-host", env=env).read_bytes()

    real_replace = os.replace

    def fail_on_voice_json(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        if Path(dst).name == "voice.json":
            raise OSError("injected voice.json replace failure")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_on_voice_json)

    with pytest.raises(OSError, match="injected voice.json replace failure"):
        add_voice("atomic-host", new_wav, name="Updated", force=True, env=env)

    monkeypatch.undo()
    assert get_voice("atomic-host", env=env) == original
    assert voice_wav_path("atomic-host", env=env).read_bytes() == orig_wav_bytes
    # No leftover temp files inside the voice directory
    assert sorted(p.name for p in (vdir / "atomic-host").iterdir()) == ["reference.wav", "voice.json"]


def test_security_resolve_custom_voice_rejects_symlink_empty_and_oversized_reference_wav(tmp_path: Path):
    # Security (read outside workspace / DoS bound): resolve_custom_voice uses bounded O_NOFOLLOW reader
    # and rejects symlinked, empty, or oversized (> 25 MiB) reference.wav with VoiceCorruptError.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    src = _write_wav(tmp_path / "ref.wav", duration_s=2.0)
    rec = add_voice("safe-voice", src, env=env)

    # Positive control: valid voice resolves
    resolved = resolve_custom_voice("custom:safe-voice", env=env)
    assert resolved.slug == "safe-voice"
    assert resolved.sha256 == rec.sha256

    ref_path = vdir / "safe-voice" / "reference.wav"

    # Empty reference.wav
    ref_path.write_bytes(b"")
    with pytest.raises(VoiceCorruptError):
        resolve_custom_voice("custom:safe-voice", env=env)

    # Oversized (> 25 MiB) reference.wav
    ref_path.write_bytes(b"\x00" * (25 * 1024 * 1024 + 1))
    with pytest.raises(VoiceCorruptError):
        resolve_custom_voice("custom:safe-voice", env=env)

    # Symlinked reference.wav
    outside = tmp_path / "outside.wav"
    outside.write_bytes(_make_wav_bytes())
    ref_path.unlink()
    ref_path.symlink_to(outside)
    with pytest.raises(VoiceCorruptError):
        resolve_custom_voice("custom:safe-voice", env=env)


# ---------------------------------------------------------------------------
# Bit-exact normalized WAV verification & fail-closed remove_voice (WS79 Slice A1)
# ---------------------------------------------------------------------------


def _make_inflated_nframes_wav() -> bytes:
    """44-byte RIFF/WAVE header claiming 24 kHz mono 16-bit PCM with huge data_size and 0 bytes of data."""
    data_size = 24000 * 2 * 1000  # 1000 seconds (> 30s max)
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        24000,
        24000 * 2,
        2,
        16,
        b"data",
        data_size,
    )


def test_p0_verify_normalized_wav_bytes_accepts_valid_24k_mono_pcm16_bit_exact():
    # P0: verify_normalized_wav_bytes accepts a valid 24 kHz mono 16-bit PCM WAV with zero re-quantization.
    raw = _make_wav_bytes(rate=24000, duration_s=2.0, amplitude=0.45, channels=1, fmt="int16")
    result = verify_normalized_wav_bytes(raw)
    assert result.wav_bytes == raw
    assert result.duration_s == 2.0
    assert result.sha256 == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize(
    "bad_wav",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"not-a-wav-header-bytes", id="non-wav"),
        pytest.param(_make_wav_bytes(rate=44100, duration_s=2.0), id="wrong-rate"),
        pytest.param(_make_wav_bytes(rate=24000, duration_s=2.0, channels=2), id="stereo"),
        pytest.param(_make_wav_bytes(rate=24000, duration_s=2.0, fmt="int32"), id="wrong-width"),
        pytest.param(_make_wav_bytes(rate=24000, duration_s=2.0)[:-100], id="truncated-frames"),
        pytest.param(_make_wav_bytes(rate=24000, duration_s=1.4), id="duration-too-short"),
        pytest.param(_make_wav_bytes(rate=24000, duration_s=30.1), id="duration-too-long"),
        pytest.param(_make_wav_bytes(rate=24000, duration_s=2.0, amplitude=0.0), id="silent"),
        pytest.param(b"RIFF" + b"\x00" * (25 * 1024 * 1024), id="oversized"),
        pytest.param(_make_inflated_nframes_wav(), id="inflated-nframes"),
    ],
)
def test_p0_verify_normalized_wav_bytes_rejects_invalid_format_bounds_or_truncation(bad_wav: bytes):
    # P0: verify_normalized_wav_bytes rejects wrong rate/channels/width, truncation, duration bounds, silence, >25 MiB, or inflated nframes.
    with pytest.raises(VoiceAudioError):
        verify_normalized_wav_bytes(bad_wav)


def test_p0_add_normalized_voice_bytes_stores_bit_exact_and_enforces_target_guards(tmp_path: Path):
    # P0: add_normalized_voice_bytes stores exact verified WAV bytes with matching sha256 and enforces slug/overwrite guards.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    raw = _make_wav_bytes(rate=24000, duration_s=2.25, amplitude=0.4, channels=1, fmt="int16")

    rec = add_normalized_voice_bytes(
        "designed-exact",
        raw,
        name="Designed Exact",
        source="design",
        transcript="Hello from preview.",
        design_prompt="Calm documentary voice",
        env=env,
    )
    assert rec.slug == "designed-exact"
    assert rec.name == "Designed Exact"
    assert rec.source == "design"
    assert rec.transcript == "Hello from preview."
    assert rec.design_prompt == "Calm documentary voice"
    assert rec.duration_s == 2.25
    assert rec.sha256 == hashlib.sha256(raw).hexdigest()
    assert voice_wav_path("designed-exact", env=env).read_bytes() == raw

    # Duplicate slug without force=True is rejected.
    with pytest.raises(VoiceAlreadyExistsError):
        add_normalized_voice_bytes("designed-exact", raw, env=env)
    # Invalid slug is rejected.
    with pytest.raises(InvalidVoiceSlugError):
        add_normalized_voice_bytes("../escape", raw, env=env)
    # Unnormalized 44.1 kHz WAV is rejected without touching disk.
    with pytest.raises(VoiceAudioError):
        add_normalized_voice_bytes("bad-rate", _make_wav_bytes(rate=44100, duration_s=2.0), env=env)
    assert not (vdir / "bad-rate").exists()


def test_security_remove_voice_fails_closed_on_missing_voice_json_or_extra_entry(tmp_path: Path):
    # Security (delete outside workspace / fail-closed): remove_voice refuses to unlink anything
    # when voice.json is missing or when entry_dir contains any unexpected file or subdirectory.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}

    # Case 1: entry_dir missing voice.json -> VoiceCorruptError, reference.wav untouched.
    partial_dir = vdir / "partial"
    partial_dir.mkdir(parents=True, mode=0o700)
    partial_wav = partial_dir / "reference.wav"
    partial_wav.write_bytes(_make_wav_bytes())
    with pytest.raises(VoiceCorruptError):
        remove_voice("partial", env=env)
    assert partial_wav.exists()

    # Case 2: valid voice dir with an extra regular file -> VoiceCorruptError, every file survives.
    add_voice("extra-file", _write_wav(tmp_path / "ref.wav"), env=env)
    extra_dir = vdir / "extra-file"
    extra_note = extra_dir / "notes.txt"
    extra_note.write_text("keep me", encoding="utf-8")
    with pytest.raises(VoiceCorruptError):
        remove_voice("extra-file", env=env)
    assert (extra_dir / "reference.wav").exists()
    assert (extra_dir / "voice.json").exists()
    assert extra_note.read_text(encoding="utf-8") == "keep me"

    # Case 3: valid voice dir with an unexpected subdirectory -> VoiceCorruptError, every entry survives.
    extra_note.unlink()
    subdir = extra_dir / "nested"
    subdir.mkdir()
    with pytest.raises(VoiceCorruptError):
        remove_voice("extra-file", env=env)
    assert (extra_dir / "reference.wav").exists()
    assert (extra_dir / "voice.json").exists()
    assert subdir.is_dir()

    # Positive control: removing the extra subdir lets remove_voice succeed cleanly.
    subdir.rmdir()
    remove_voice("extra-file", env=env)
    assert not extra_dir.exists()


# ---------------------------------------------------------------------------
# ElevenLabsVoiceLink schema, link-preserving overwrites, and atomic link CRUD (WS81 Slice A)
# ---------------------------------------------------------------------------


def _base_voice_dict(*, slug: str = "host") -> dict[str, object]:
    return {
        "slug": slug,
        "name": "Host",
        "source": "upload",
        "created_at": "2026-12-17T00:00:00Z",
        "duration_s": 2.0,
        "sha256": "a" * 64,
        "transcript": None,
        "design_prompt": None,
        "elevenlabs": None,
    }


def test_p0_voice_json_schema_elevenlabs_roundtrip_and_required_key():
    # P0: voice.json requires "elevenlabs" (null or strict 2-key {voice_id, ref_sha256}) and round-trips losslessly.
    rec_none = VoiceRecord(
        slug="host",
        name="Host",
        source="upload",
        created_at="2026-12-17T00:00:00Z",
        duration_s=2.0,
        sha256="a" * 64,
        elevenlabs=None,
    )
    dict_none = record_to_dict(rec_none)
    assert "elevenlabs" in dict_none
    assert dict_none["elevenlabs"] is None
    assert record_from_dict(dict_none, expected_slug="host") == rec_none

    link = ElevenLabsVoiceLink(voice_id="el_voice_123", ref_sha256="b" * 64)
    rec_linked = VoiceRecord(
        slug="host",
        name="Host",
        source="design",
        created_at="2026-12-17T00:00:00Z",
        duration_s=2.5,
        sha256="b" * 64,
        elevenlabs=link,
    )
    dict_linked = record_to_dict(rec_linked)
    assert dict_linked["elevenlabs"] == {"voice_id": "el_voice_123", "ref_sha256": "b" * 64}
    assert record_from_dict(dict_linked, expected_slug="host") == rec_linked

    missing_key = _base_voice_dict()
    del missing_key["elevenlabs"]
    with pytest.raises(VoiceCorruptError):
        record_from_dict(missing_key, expected_slug="host")


@pytest.mark.parametrize(
    "bad_elevenlabs",
    [
        pytest.param("not-a-dict", id="non-dict"),
        pytest.param({"voice_id": "el_1"}, id="missing-key"),
        pytest.param({"voice_id": "el_1", "ref_sha256": "a" * 64, "extra": 1}, id="extra-key"),
        pytest.param({"voice_id": "   ", "ref_sha256": "a" * 64}, id="blank-voice-id"),
        pytest.param({"voice_id": "el_1\n", "ref_sha256": "a" * 64}, id="non-printable-voice-id"),
        pytest.param({"voice_id": "el_1", "ref_sha256": "not-64-hex"}, id="non-64-hex-sha256"),
        pytest.param({"voice_id": "el_1", "ref_sha256": "A" * 64}, id="uppercase-sha256"),
    ],
)
def test_p0_voice_json_schema_rejects_invalid_elevenlabs_shapes(bad_elevenlabs: object):
    # P0: Invalid "elevenlabs" field shapes in voice.json fail closed with VoiceCorruptError.
    payload = _base_voice_dict()
    payload["elevenlabs"] = bad_elevenlabs
    with pytest.raises(VoiceCorruptError):
        record_from_dict(payload, expected_slug="host")


def test_p0_force_overwrite_preserves_elevenlabs_link_unless_explicitly_supplied(tmp_path: Path):
    # P0: Local force=True overwrites across add_voice/add_voice_bytes/add_normalized_voice_bytes
    # preserve prior elevenlabs link when elevenlabs is omitted, and replace it when explicitly supplied.
    env = {"SCENEVOICE_VOICES_DIR": str(tmp_path / "voices")}
    wav1 = _write_wav(tmp_path / "v1.wav", duration_s=2.0, amplitude=0.4)
    wav2 = _write_wav(tmp_path / "v2.wav", duration_s=2.5, amplitude=0.5)
    wav3_bytes = _make_wav_bytes(rate=24000, duration_s=2.2, amplitude=0.45, channels=1, fmt="int16")
    wav4_bytes = _make_wav_bytes(rate=24000, duration_s=2.8, amplitude=0.35, channels=1, fmt="int16")

    link1 = ElevenLabsVoiceLink(voice_id="el_orig", ref_sha256="1" * 64)
    link2 = ElevenLabsVoiceLink(voice_id="el_from_file", ref_sha256="2" * 64)
    link3 = ElevenLabsVoiceLink(voice_id="el_from_bytes", ref_sha256="3" * 64)
    link4 = ElevenLabsVoiceLink(voice_id="el_from_norm", ref_sha256="4" * 64)

    rec0 = add_voice("host", wav1, name="Host", elevenlabs=link1, env=env)
    assert rec0.elevenlabs == link1
    assert get_voice("host", env=env).elevenlabs == link1

    # Omitting elevenlabs on force=True preserves link1 across all three add entrypoints (drift surfaces cleanly).
    rec1 = add_voice("host", wav2, name="Host v2", force=True, env=env)
    assert rec1.elevenlabs == link1
    assert rec1.sha256 != link1.ref_sha256
    assert get_voice("host", env=env).elevenlabs == link1

    rec2 = add_voice_bytes("host", wav3_bytes, name="Host v3", force=True, env=env)
    assert rec2.elevenlabs == link1
    assert get_voice("host", env=env).elevenlabs == link1

    rec3 = add_normalized_voice_bytes("host", wav4_bytes, name="Host v4", force=True, env=env)
    assert rec3.elevenlabs == link1
    assert get_voice("host", env=env).elevenlabs == link1

    # Explicitly supplying elevenlabs replaces the link across all three entrypoints.
    assert add_voice("host", wav1, force=True, elevenlabs=link2, env=env).elevenlabs == link2
    assert get_voice("host", env=env).elevenlabs == link2
    assert add_voice_bytes("host", wav3_bytes, force=True, elevenlabs=link3, env=env).elevenlabs == link3
    assert get_voice("host", env=env).elevenlabs == link3
    assert add_normalized_voice_bytes("host", wav4_bytes, force=True, elevenlabs=link4, env=env).elevenlabs == link4
    assert get_voice("host", env=env).elevenlabs == link4


def test_p0_force_overwrite_and_check_target_fail_closed_on_missing_or_corrupt_voice_json(tmp_path: Path):
    # P0: force=True fails closed with VoiceCorruptError when existing voice.json is corrupt or missing
    # so an existing elevenlabs link can never be silently dropped.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    wav1 = _write_wav(tmp_path / "v1.wav", duration_s=2.0)
    wav2 = _write_wav(tmp_path / "v2.wav", duration_s=3.0)
    add_voice("host", wav1, env=env)
    orig_wav_bytes = (vdir / "host" / "reference.wav").read_bytes()

    # Corrupt voice.json
    (vdir / "host" / "voice.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(VoiceCorruptError):
        check_add_voice_target("host", force=True, env=env)
    with pytest.raises(VoiceCorruptError):
        add_voice("host", wav2, force=True, env=env)
    assert (vdir / "host" / "reference.wav").read_bytes() == orig_wav_bytes

    # Missing voice.json
    (vdir / "host" / "voice.json").unlink()
    with pytest.raises(VoiceCorruptError):
        check_add_voice_target("host", force=True, env=env)
    with pytest.raises(VoiceCorruptError):
        add_voice("host", wav2, force=True, env=env)
    assert (vdir / "host" / "reference.wav").read_bytes() == orig_wav_bytes


def test_p0_set_and_clear_voice_elevenlabs_updates_metadata_atomically_without_touching_wav(tmp_path: Path):
    # P0: set_voice_elevenlabs and clear_voice_elevenlabs atomically update voice.json, return updated VoiceRecord,
    # leave reference.wav untouched (mtime/bytes/sha256), and raise VoiceNotFoundError/VoiceCorruptError cleanly.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    rec = add_voice("host", _write_wav(tmp_path / "ref.wav", duration_s=2.0), name="Host", env=env)
    wav_path = vdir / "host" / "reference.wav"
    orig_wav_bytes = wav_path.read_bytes()
    orig_mtime_ns = wav_path.stat().st_mtime_ns

    link = ElevenLabsVoiceLink(voice_id="el_abc123", ref_sha256=rec.sha256)
    linked = set_voice_elevenlabs("host", link, env=env)
    assert linked.slug == "host"
    assert linked.elevenlabs == link
    assert linked.sha256 == rec.sha256
    assert get_voice("host", env=env) == linked
    assert wav_path.read_bytes() == orig_wav_bytes
    assert wav_path.stat().st_mtime_ns == orig_mtime_ns
    assert sorted(p.name for p in (vdir / "host").iterdir()) == ["reference.wav", "voice.json"]

    cleared = clear_voice_elevenlabs("host", env=env)
    assert cleared.slug == "host"
    assert cleared.elevenlabs is None
    assert get_voice("host", env=env) == cleared
    assert wav_path.read_bytes() == orig_wav_bytes
    assert wav_path.stat().st_mtime_ns == orig_mtime_ns
    assert sorted(p.name for p in (vdir / "host").iterdir()) == ["reference.wav", "voice.json"]

    # Missing slug -> VoiceNotFoundError
    with pytest.raises(VoiceNotFoundError):
        set_voice_elevenlabs("missing", link, env=env)
    with pytest.raises(VoiceNotFoundError):
        clear_voice_elevenlabs("missing", env=env)

    # Corrupt voice.json -> VoiceCorruptError
    (vdir / "host" / "voice.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(VoiceCorruptError):
        set_voice_elevenlabs("host", link, env=env)
    with pytest.raises(VoiceCorruptError):
        clear_voice_elevenlabs("host", env=env)


def test_security_set_and_clear_voice_elevenlabs_reject_symlinks_without_modifying_outside_target(tmp_path: Path):
    # Security (write outside workspace / symlink escape): set_voice_elevenlabs and clear_voice_elevenlabs
    # reject symlinked voice dir, voice.json, or reference.wav without touching outside targets.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    rec = add_voice("clean", _write_wav(tmp_path / "ref.wav"), env=env)
    link = ElevenLabsVoiceLink(voice_id="el_safe", ref_sha256=rec.sha256)

    # Positive control: clean regular voice succeeds.
    assert set_voice_elevenlabs("clean", link, env=env).elevenlabs == link
    assert clear_voice_elevenlabs("clean", env=env).elevenlabs is None

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "secret.json"
    outside_file.write_text('{"keep": true}', encoding="utf-8")

    # Symlinked voice directory
    (vdir / "sym-dir").symlink_to(outside_dir)
    with pytest.raises(VoiceCorruptError):
        set_voice_elevenlabs("sym-dir", link, env=env)
    with pytest.raises(VoiceCorruptError):
        clear_voice_elevenlabs("sym-dir", env=env)
    assert outside_file.read_text(encoding="utf-8") == '{"keep": true}'

    # Symlinked voice.json inside a real voice directory
    (vdir / "clean" / "voice.json").unlink()
    (vdir / "clean" / "voice.json").symlink_to(outside_file)
    with pytest.raises(VoiceCorruptError):
        set_voice_elevenlabs("clean", link, env=env)
    with pytest.raises(VoiceCorruptError):
        clear_voice_elevenlabs("clean", env=env)
    assert outside_file.read_text(encoding="utf-8") == '{"keep": true}'


def test_security_check_remove_voice_preflights_without_mutating_and_fails_closed(tmp_path: Path):
    # Security (delete outside workspace / fail-closed): check_remove_voice validates record,
    # allowed children, and containment without mutating disk, failing closed on unexpected siblings,
    # symlinks, or corrupt records.
    vdir = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(vdir)}
    link = ElevenLabsVoiceLink(voice_id="el_keep", ref_sha256="c" * 64)
    rec = add_voice("host", _write_wav(tmp_path / "ref.wav"), elevenlabs=link, env=env)

    # Positive control: returns validated VoiceRecord (with elevenlabs) without mutating disk.
    checked = check_remove_voice("host", env=env)
    assert checked == rec
    assert (vdir / "host" / "reference.wav").exists()
    assert (vdir / "host" / "voice.json").exists()

    # Missing slug -> VoiceNotFoundError
    with pytest.raises(VoiceNotFoundError):
        check_remove_voice("nonexistent", env=env)

    # Unexpected sibling file -> VoiceCorruptError, nothing deleted
    extra = vdir / "host" / "notes.txt"
    extra.write_text("keep", encoding="utf-8")
    with pytest.raises(VoiceCorruptError):
        check_remove_voice("host", env=env)
    assert extra.exists()
    extra.unlink()

    # Symlinked voice directory -> VoiceCorruptError
    outside = tmp_path / "outside"
    outside.mkdir()
    (vdir / "sym-host").symlink_to(outside)
    with pytest.raises(VoiceCorruptError):
        check_remove_voice("sym-host", env=env)

    # Corrupt voice.json -> VoiceCorruptError
    (vdir / "host" / "voice.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(VoiceCorruptError):
        check_remove_voice("host", env=env)
    assert (vdir / "host" / "reference.wav").exists()
