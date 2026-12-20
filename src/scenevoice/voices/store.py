"""Atomic CRUD storage for the per-user Voice Library."""

from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from scenevoice.voices.normalize import (
    NormalizedWav,
    normalize_wav_bytes,
    normalize_wav_file,
    verify_normalized_wav_bytes,
)
from scenevoice.voices.paths import (
    REFERENCE_WAV_NAME,
    VOICE_JSON_NAME,
    check_root_dir,
    require_regular_file,
    require_safe_voice_dir,
    validate_slug,
    voices_dir,
)
from scenevoice.voices.schema import (
    VALID_SOURCES,
    ElevenLabsVoiceLink,
    InvalidVoiceSlugError,
    VoiceAlreadyExistsError,
    VoiceCorruptError,
    VoiceLibraryError,
    VoiceRecord,
    VoiceSource,
    record_from_dict,
    record_to_dict,
    utc_now_iso,
    validate_elevenlabs_link,
)


def _stage_temp_file(directory: Path, prefix: str, data: bytes) -> str:
    """Write `data` to a new temp file in `directory`, flush and fsync, and return its path."""
    temp_name: str | None = None
    try:
        fd, temp_name = tempfile.mkstemp(dir=directory, prefix=prefix, suffix=".tmp")
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        result = temp_name
        temp_name = None
        return result
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def _unlink_quiet(path: str | Path | None) -> None:
    if path is None:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def _read_regular_file_for_backup(path: Path) -> bytes | None:
    """Read an existing regular non-symlink file for rollback backup, or None if absent."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise VoiceCorruptError(f"cannot read existing {path.name} for backup: {exc}") from exc
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise VoiceCorruptError(f"existing {path.name} is unsafe: {path}")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            return stream.read()
    except OSError as exc:
        raise VoiceCorruptError(f"cannot read existing {path.name} for backup: {exc}") from exc
    finally:
        if fd >= 0:
            os.close(fd)


def _check_existing_voice_children(safe_target: Path) -> None:
    """Verify existing reference.wav and voice.json children are regular non-symlink files."""
    for child_name in (REFERENCE_WAV_NAME, VOICE_JSON_NAME):
        child = safe_target / child_name
        try:
            cst = os.lstat(child)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise VoiceCorruptError(f"cannot inspect existing {child_name}: {exc}") from exc
        if stat.S_ISLNK(cst.st_mode) or not stat.S_ISREG(cst.st_mode):
            raise VoiceCorruptError(f"existing {child_name} is unsafe: {child}")


def _write_bytes_direct(path: Path, data: bytes) -> None:
    """Write `data` to a new file inside a staging directory and fsync."""
    with open(path, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _chmod_0700(path: Path) -> None:
    if os.name != "nt":
        os.chmod(path, 0o700)


def _read_voice_entry(entry_dir: Path, slug: str) -> VoiceRecord:
    wav_path = entry_dir / REFERENCE_WAV_NAME
    meta_path = entry_dir / VOICE_JSON_NAME
    require_regular_file(wav_path, label=REFERENCE_WAV_NAME)
    require_regular_file(meta_path, label=VOICE_JSON_NAME)
    entry_resolved = entry_dir.resolve()
    if wav_path.resolve().parent != entry_resolved or meta_path.resolve().parent != entry_resolved:
        raise VoiceCorruptError(f"voice files escape directory: {entry_dir}")

    raw_bytes = _read_regular_file_for_backup(meta_path)
    if raw_bytes is None:
        raise VoiceCorruptError(f"{VOICE_JSON_NAME} is missing: {meta_path}")
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise VoiceCorruptError(f"could not parse {meta_path}: {exc}") from exc

    return record_from_dict(payload, expected_slug=slug)


def get_voice(slug: str, env: Mapping[str, str] | None = None) -> VoiceRecord:
    """Return metadata for a stored voice, enforcing regular-file and no-symlink checks."""
    validate_slug(slug)
    entry_dir = require_safe_voice_dir(voices_dir(env), slug)
    return _read_voice_entry(entry_dir, slug)


def list_voices(env: Mapping[str, str] | None = None) -> list[VoiceRecord]:
    """List all voices sorted ascending by slug. Returns [] without creating voices_dir if absent."""
    root = voices_dir(env)
    if not check_root_dir(root, must_exist=False):
        return []

    records: list[VoiceRecord] = []
    try:
        entries = list(os.scandir(root))
    except OSError as exc:
        raise VoiceCorruptError(f"cannot scan voice library directory {root}: {exc}") from exc

    for entry in entries:
        if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
            raise VoiceCorruptError(f"unsafe or non-directory entry in voice library: {entry.path}")
        try:
            slug = validate_slug(entry.name)
        except InvalidVoiceSlugError as exc:
            raise VoiceCorruptError(
                f"invalid voice directory name in library: {entry.name!r}"
            ) from exc
        entry_dir = require_safe_voice_dir(root, slug)
        records.append(_read_voice_entry(entry_dir, slug))

    records.sort(key=lambda r: r.slug)
    return records


def _validate_add_voice_target(
    slug: str,
    *,
    name: str | None = None,
    source: VoiceSource = "upload",
    transcript: str | None = None,
    design_prompt: str | None = None,
    elevenlabs: ElevenLabsVoiceLink | None = None,
    force: bool = False,
    env: Mapping[str, str] | None = None,
) -> tuple[str, Path, bool, bool]:
    """Validate voice metadata and target path safety without touching disk."""
    validate_slug(slug)
    if source not in VALID_SOURCES:
        raise VoiceLibraryError(f"invalid voice source {source!r}: expected one of {sorted(VALID_SOURCES)}")
    resolved_name = slug if name is None else name
    if not isinstance(resolved_name, str) or not resolved_name.strip():
        raise VoiceLibraryError("voice name must be a non-empty string")
    if transcript is not None and not isinstance(transcript, str):
        raise VoiceLibraryError("transcript must be a string or None")
    if design_prompt is not None and not isinstance(design_prompt, str):
        raise VoiceLibraryError("design_prompt must be a string or None")
    if elevenlabs is not None:
        validate_elevenlabs_link(elevenlabs, error_cls=VoiceLibraryError)

    root = voices_dir(env)
    root_exists = check_root_dir(root, must_exist=False)
    target = root / slug
    target_exists = False
    if root_exists:
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            target_exists = False
        except OSError as exc:
            raise VoiceCorruptError(f"cannot inspect target voice path {target}: {exc}") from exc
        else:
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                raise VoiceCorruptError(f"target voice path is unsafe or not a directory: {target}")
            if not force:
                raise VoiceAlreadyExistsError(f"voice {slug!r} already exists (use force=True to overwrite)")
            safe_target = require_safe_voice_dir(root, slug)
            _check_existing_voice_children(safe_target)
            # Fail closed on missing/corrupt voice.json so an existing elevenlabs link cannot be silently dropped.
            _read_voice_entry(safe_target, slug)
            target_exists = True

    return resolved_name, root, root_exists, target_exists


def check_add_voice_target(
    slug: str,
    *,
    name: str | None = None,
    source: VoiceSource = "upload",
    transcript: str | None = None,
    design_prompt: str | None = None,
    elevenlabs: ElevenLabsVoiceLink | None = None,
    force: bool = False,
    env: Mapping[str, str] | None = None,
) -> None:
    """Preflight-validate a voice add/overwrite target without creating directories or writing files."""
    _validate_add_voice_target(
        slug,
        name=name,
        source=source,
        transcript=transcript,
        design_prompt=design_prompt,
        elevenlabs=elevenlabs,
        force=force,
        env=env,
    )


def _store_normalized_voice(
    slug: str,
    normalized: NormalizedWav,
    *,
    resolved_name: str,
    source: VoiceSource,
    transcript: str | None,
    design_prompt: str | None,
    elevenlabs: ElevenLabsVoiceLink | None,
    root: Path,
    root_exists: bool,
    target_exists: bool,
) -> VoiceRecord:
    """Persist a validated, normalized voice atomically (new directory or rollback-safe force replace)."""
    if not root_exists:
        os.makedirs(root, mode=0o700, exist_ok=True)
        _chmod_0700(root)
    else:
        check_root_dir(root, must_exist=True)

    if target_exists:
        # Re-verify safe directory, non-symlink existing files, and readable voice.json before atomic replacement.
        safe_target = require_safe_voice_dir(root, slug)
        _check_existing_voice_children(safe_target)
        existing = _read_voice_entry(safe_target, slug)
        effective_elevenlabs = existing.elevenlabs if elevenlabs is None else elevenlabs
        record = VoiceRecord(
            slug=slug,
            name=resolved_name,
            source=source,
            created_at=utc_now_iso(),
            duration_s=normalized.duration_s,
            sha256=normalized.sha256,
            transcript=transcript,
            design_prompt=design_prompt,
            elevenlabs=effective_elevenlabs,
        )
        meta_bytes = (json.dumps(record_to_dict(record), indent=2) + "\n").encode("utf-8")

        wav_dest = safe_target / REFERENCE_WAV_NAME
        meta_dest = safe_target / VOICE_JSON_NAME

        wav_tmp: str | None = None
        meta_tmp: str | None = None
        backup_tmp: str | None = None
        wav_replaced = False
        try:
            # Stage and fsync both temp files before any os.replace.
            wav_tmp = _stage_temp_file(safe_target, f".{REFERENCE_WAV_NAME}.", normalized.wav_bytes)
            meta_tmp = _stage_temp_file(safe_target, f".{VOICE_JSON_NAME}.", meta_bytes)
            prior_wav = _read_regular_file_for_backup(wav_dest)
            if prior_wav is not None:
                backup_tmp = _stage_temp_file(safe_target, f".{REFERENCE_WAV_NAME}.bak.", prior_wav)

            os.replace(wav_tmp, wav_dest)
            wav_tmp = None
            wav_replaced = True

            os.replace(meta_tmp, meta_dest)
            meta_tmp = None
        except BaseException:
            if wav_replaced:
                if backup_tmp is not None:
                    try:
                        os.replace(backup_tmp, wav_dest)
                        backup_tmp = None
                    except OSError:
                        pass
                else:
                    _unlink_quiet(wav_dest)
            raise
        finally:
            _unlink_quiet(wav_tmp)
            _unlink_quiet(meta_tmp)
            _unlink_quiet(backup_tmp)

        _chmod_0700(safe_target)
        return record

    record = VoiceRecord(
        slug=slug,
        name=resolved_name,
        source=source,
        created_at=utc_now_iso(),
        duration_s=normalized.duration_s,
        sha256=normalized.sha256,
        transcript=transcript,
        design_prompt=design_prompt,
        elevenlabs=elevenlabs,
    )
    meta_bytes = (json.dumps(record_to_dict(record), indent=2) + "\n").encode("utf-8")

    target = root / slug
    staging_dir: Path | None = None
    try:
        staging_dir = Path(tempfile.mkdtemp(dir=root, prefix=f".{slug}-", suffix=".tmp"))
        _chmod_0700(staging_dir)
        _write_bytes_direct(staging_dir / REFERENCE_WAV_NAME, normalized.wav_bytes)
        _write_bytes_direct(staging_dir / VOICE_JSON_NAME, meta_bytes)
        os.rename(staging_dir, target)
        staging_dir = None
    finally:
        if staging_dir is not None:
            shutil.rmtree(staging_dir, ignore_errors=True)

    return record


def add_normalized_voice_bytes(
    slug: str,
    raw_wav: bytes,
    *,
    name: str | None = None,
    source: VoiceSource = "design",
    transcript: str | None = None,
    design_prompt: str | None = None,
    elevenlabs: ElevenLabsVoiceLink | None = None,
    force: bool = False,
    env: Mapping[str, str] | None = None,
) -> VoiceRecord:
    """Verify already-normalized 24 kHz mono 16-bit PCM WAV bytes and atomically store them bit-exact."""
    resolved_name, root, root_exists, target_exists = _validate_add_voice_target(
        slug,
        name=name,
        source=source,
        transcript=transcript,
        design_prompt=design_prompt,
        elevenlabs=elevenlabs,
        force=force,
        env=env,
    )
    verified = verify_normalized_wav_bytes(raw_wav)
    return _store_normalized_voice(
        slug,
        verified,
        resolved_name=resolved_name,
        source=source,
        transcript=transcript,
        design_prompt=design_prompt,
        elevenlabs=elevenlabs,
        root=root,
        root_exists=root_exists,
        target_exists=target_exists,
    )


def add_voice_bytes(
    slug: str,
    raw_wav: bytes,
    *,
    name: str | None = None,
    source: VoiceSource = "upload",
    transcript: str | None = None,
    design_prompt: str | None = None,
    elevenlabs: ElevenLabsVoiceLink | None = None,
    force: bool = False,
    env: Mapping[str, str] | None = None,
) -> VoiceRecord:
    """Validate, normalize raw WAV bytes, and atomically store a reference voice."""
    resolved_name, root, root_exists, target_exists = _validate_add_voice_target(
        slug,
        name=name,
        source=source,
        transcript=transcript,
        design_prompt=design_prompt,
        elevenlabs=elevenlabs,
        force=force,
        env=env,
    )
    normalized = normalize_wav_bytes(raw_wav)
    return _store_normalized_voice(
        slug,
        normalized,
        resolved_name=resolved_name,
        source=source,
        transcript=transcript,
        design_prompt=design_prompt,
        elevenlabs=elevenlabs,
        root=root,
        root_exists=root_exists,
        target_exists=target_exists,
    )


def add_voice(
    slug: str,
    wav_path: Path | str,
    *,
    name: str | None = None,
    source: VoiceSource = "upload",
    transcript: str | None = None,
    design_prompt: str | None = None,
    elevenlabs: ElevenLabsVoiceLink | None = None,
    force: bool = False,
    env: Mapping[str, str] | None = None,
) -> VoiceRecord:
    """Validate, normalize, and atomically store a reference voice."""
    resolved_name, root, root_exists, target_exists = _validate_add_voice_target(
        slug,
        name=name,
        source=source,
        transcript=transcript,
        design_prompt=design_prompt,
        elevenlabs=elevenlabs,
        force=force,
        env=env,
    )
    # Validate and normalize input WAV completely BEFORE creating/modifying any library files.
    normalized = normalize_wav_file(wav_path)
    return _store_normalized_voice(
        slug,
        normalized,
        resolved_name=resolved_name,
        source=source,
        transcript=transcript,
        design_prompt=design_prompt,
        elevenlabs=elevenlabs,
        root=root,
        root_exists=root_exists,
        target_exists=target_exists,
    )


def _update_voice_elevenlabs(
    slug: str,
    link: ElevenLabsVoiceLink | None,
    env: Mapping[str, str] | None = None,
) -> VoiceRecord:
    """Atomically update voice.json elevenlabs link without touching reference.wav."""
    validate_slug(slug)
    if link is not None:
        validate_elevenlabs_link(link, error_cls=VoiceLibraryError)
    root = voices_dir(env)
    safe_target = require_safe_voice_dir(root, slug)
    _check_existing_voice_children(safe_target)
    existing = _read_voice_entry(safe_target, slug)

    updated = replace(existing, elevenlabs=link)
    meta_bytes = (json.dumps(record_to_dict(updated), indent=2) + "\n").encode("utf-8")
    meta_dest = safe_target / VOICE_JSON_NAME

    meta_tmp: str | None = None
    try:
        meta_tmp = _stage_temp_file(safe_target, f".{VOICE_JSON_NAME}.", meta_bytes)
        os.replace(meta_tmp, meta_dest)
        meta_tmp = None
    finally:
        _unlink_quiet(meta_tmp)

    return updated


def set_voice_elevenlabs(
    slug: str,
    link: ElevenLabsVoiceLink,
    env: Mapping[str, str] | None = None,
) -> VoiceRecord:
    """Atomically set the ElevenLabs voice link in voice.json without modifying reference.wav."""
    validated = validate_elevenlabs_link(link, error_cls=VoiceLibraryError)
    return _update_voice_elevenlabs(slug, validated, env=env)


def clear_voice_elevenlabs(
    slug: str,
    env: Mapping[str, str] | None = None,
) -> VoiceRecord:
    """Atomically clear the ElevenLabs voice link in voice.json without modifying reference.wav."""
    return _update_voice_elevenlabs(slug, None, env=env)


def _preflight_remove_voice(
    slug: str,
    env: Mapping[str, str] | None = None,
) -> tuple[Path, list[Path], VoiceRecord]:
    validate_slug(slug)
    root = voices_dir(env)
    entry_dir = require_safe_voice_dir(root, slug)

    # Fail closed BEFORE the first unlink: require a valid voice record (reference.wav + voice.json).
    record = _read_voice_entry(entry_dir, slug)

    # Verify every direct child inside entry_dir is an expected regular non-symlink file before deletion.
    allowed_names = frozenset({REFERENCE_WAV_NAME, VOICE_JSON_NAME})
    children: list[Path] = []
    try:
        for child in os.scandir(entry_dir):
            if (
                child.name not in allowed_names
                or child.is_symlink()
                or not child.is_file(follow_symlinks=False)
            ):
                raise VoiceCorruptError(
                    f"refusing to remove voice {slug!r} containing unexpected or unsafe entry: {child.path}"
                )
            children.append(Path(child.path))
    except OSError as exc:
        raise VoiceCorruptError(f"cannot scan voice directory {entry_dir}: {exc}") from exc

    # Double-check containment immediately before unlinking/removing.
    root_resolved = root.resolve()
    entry_resolved = entry_dir.resolve()
    if entry_resolved.parent != root_resolved or entry_resolved == root_resolved:
        raise VoiceCorruptError(f"voice directory escapes library root: {entry_dir}")

    return entry_dir, children, record


def check_remove_voice(
    slug: str,
    env: Mapping[str, str] | None = None,
) -> VoiceRecord:
    """Preflight-validate voice removal (record, allowed children, containment) without mutating disk."""
    _, _, record = _preflight_remove_voice(slug, env=env)
    return record


def remove_voice(slug: str, env: Mapping[str, str] | None = None) -> None:
    """Safely remove a stored voice entry after verifying record validity, allowed children, and containment."""
    entry_dir, children, _ = _preflight_remove_voice(slug, env=env)
    for child_path in children:
        os.unlink(child_path)
    os.rmdir(entry_dir)
