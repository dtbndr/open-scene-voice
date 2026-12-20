"""ElevenLabs CLI handlers for `scenevoice voices`."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import scenevoice.synth.elevenlabs_voices as el_voices
from scenevoice.cli.voices_progress import VoicesReporter
from scenevoice.keys import key_file_path, missing_key_message
from scenevoice.synth.env_names import ELEVENLABS_ENV_NAMES
from scenevoice.synth.provider import ProviderError
from scenevoice.synth.resolve_env import resolve_env
from scenevoice.validation import Violation
from scenevoice.voices import (
    ElevenLabsVoiceLink,
    VoiceAudioError,
    VoiceLibraryError,
    VoiceNotFoundError,
    add_normalized_voice_bytes,
    check_add_voice_target,
    check_remove_voice,
    clear_voice_elevenlabs,
    get_voice,
    read_wav_file_bytes,
    remove_voice,
    set_voice_elevenlabs,
    verify_normalized_wav_bytes,
    voice_wav_path,
    voices_dir,
)
from scenevoice.voices.schema import record_to_dict
from scenevoice.web.key_file_overlap import key_file_overlap

_DESIGN_MANIFEST_NAME = "design.json"
_PREVIEW_WAV_RE = re.compile(r"preview-\d+\.wav")
_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
_MAX_MANIFEST_BYTES = 1024 * 1024  # 1 MiB


def _current_umask() -> int:
    mask = os.umask(0)
    try:
        return mask
    finally:
        os.umask(mask)


def _resolve_elevenlabs_key(environ: Mapping[str, str], reporter: VoicesReporter) -> str | None:
    logging.getLogger("dotenv.main").disabled = True
    kf = key_file_path(environ)
    resolved = resolve_env(
        environ,
        Path(".env"),
        ELEVENLABS_ENV_NAMES,
        key_file=kf,
        warn=reporter.note,
    )
    if isinstance(resolved, Violation):
        reporter.fail(resolved.message, kind="invalid_input")
        return None
    if isinstance(resolved, list):
        reporter.fail(missing_key_message(resolved, kf), kind="missing_key")
        return None
    return resolved["ELEVENLABS_API_KEY"]


def _report_remote_create_partial_success(
    reporter: VoicesReporter,
    *,
    voice_id: str,
    slug: str,
    exc: Exception,
    secret: str,
) -> None:
    reporter.fail(
        f"created ElevenLabs voice {voice_id!r} for {slug!r}, but local save failed ({exc}); "
        f"remote voice {voice_id!r} was NOT deleted — delete it in ElevenLabs or reconcile manually",
        kind="other",
        secret=secret,
    )


def _report_post_delete_local_failure(
    reporter: VoicesReporter,
    *,
    voice_id: str,
    action: str,
    exc: Exception,
    secret: str,
) -> None:
    reporter.fail(
        f"deleted ElevenLabs voice {voice_id} remotely, but local {action} failed ({exc})",
        kind="other",
        secret=secret,
    )


def _validate_printable(
    value: str,
    *,
    flag: str,
    reporter: VoicesReporter,
    min_len: int = 1,
    max_len: int | None = None,
) -> str | None:
    if not value.isprintable():
        reporter.fail(f"{flag} must be a printable line of text")
        return None
    stripped = value.strip()
    if len(stripped) < min_len:
        if min_len == 1:
            reporter.fail(f"{flag} must be a non-blank line of text")
        else:
            reporter.fail(f"{flag} must be at least {min_len} characters (got {len(stripped)})")
        return None
    if max_len is not None and len(stripped) > max_len:
        reporter.fail(f"{flag} must be at most {max_len} characters (got {len(stripped)})")
        return None
    return stripped


def _check_regular_or_absent(path: Path) -> str | None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return f"could not inspect {path}"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return f"{path} exists and is not a regular file"
    return None


def _check_design_out_dir(out_dir_str: str, environ: Mapping[str, str]) -> Path | str:
    if not out_dir_str.strip():
        return "--out-dir path must not be blank"
    out_dir = Path(out_dir_str)
    try:
        st = os.lstat(out_dir)
    except FileNotFoundError:
        return f"--out-dir directory does not exist: {out_dir}"
    except OSError:
        return f"could not inspect --out-dir {out_dir}"
    if stat.S_ISLNK(st.st_mode):
        return f"--out-dir must not be a symlink: {out_dir}"
    if not stat.S_ISDIR(st.st_mode):
        return f"--out-dir is not a directory: {out_dir}"

    try:
        dir_resolved = out_dir.resolve()
        voices_root = voices_dir(environ).resolve()
    except OSError:
        return f"could not resolve path safety for {out_dir}"
    if dir_resolved.is_relative_to(voices_root) or voices_root.is_relative_to(dir_resolved):
        return "--out-dir must not overlap the voice library directory"

    kf = key_file_path(environ)
    key_candidates = [kf]
    try:
        key_candidates.append(kf.resolve())
    except OSError:
        pass
    try:
        key_candidates.append(Path(os.path.realpath(kf)))
    except OSError:
        pass
    for root_cand in (out_dir, dir_resolved):
        for key_cand in key_candidates:
            if key_file_overlap(root_cand, key_cand):
                return "--out-dir must not overlap the active key file"

    manifest_err = _check_regular_or_absent(out_dir / _DESIGN_MANIFEST_NAME)
    if manifest_err is not None:
        return manifest_err

    try:
        entries = list(os.scandir(out_dir))
    except OSError:
        return f"could not scan --out-dir {out_dir}"
    for entry in entries:
        if _PREVIEW_WAV_RE.fullmatch(entry.name):
            if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                return f"unsafe existing preview file in --out-dir: {entry.path}"

    return out_dir


def _atomic_write_file(dest: Path, data: bytes, *, prefix: str) -> str | None:
    err = _check_regular_or_absent(dest)
    if err is not None:
        return err
    temp: str | None = None
    try:
        fd, temp = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=dest.parent)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, 0o666 & ~_current_umask())
        os.replace(temp, dest)
        temp = None
        return None
    except OSError:
        return f"could not write {dest}"
    finally:
        if temp is not None:
            try:
                os.unlink(temp)
            except OSError:
                pass


def _refuse_if_already_linked(
    slug: str, environ: Mapping[str, str], reporter: VoicesReporter
) -> bool:
    try:
        existing = get_voice(slug, environ)
    except VoiceNotFoundError:
        return False
    if existing.elevenlabs is not None:
        reporter.fail(
            f"voice {slug!r} is already linked to ElevenLabs voice "
            f"{existing.elevenlabs.voice_id!r}; run "
            f"`scenevoice voices unlink {slug} --provider elevenlabs [--delete-remote]` first"
        )
        return True
    return False


def _read_regular_json_file(path: Path) -> dict[str, Any] | str:
    try:
        lst = os.lstat(path)
    except FileNotFoundError:
        return f"manifest not found: {path}"
    except OSError as exc:
        return f"cannot inspect manifest {path}: {exc}"
    if stat.S_ISLNK(lst.st_mode) or not stat.S_ISREG(lst.st_mode):
        return f"manifest must be a regular non-symlink file: {path}"
    if lst.st_size > _MAX_MANIFEST_BYTES:
        return f"manifest exceeds size limit: {path}"

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return f"manifest not found: {path}"
    except OSError as exc:
        return f"cannot open manifest {path}: {exc}"
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            return f"manifest must be a regular file: {path}"
        if fst.st_size > _MAX_MANIFEST_BYTES:
            return f"manifest exceeds size limit: {path}"
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(_MAX_MANIFEST_BYTES + 1)
    except OSError as exc:
        return f"cannot read manifest {path}: {exc}"
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > _MAX_MANIFEST_BYTES:
        return f"manifest exceeds size limit: {path}"
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return f"invalid manifest JSON in {path}: {exc}"
    if not isinstance(doc, dict):
        return f"manifest in {path} must be a JSON object"
    return doc


def _parse_design_manifest(
    design_dir_str: str,
    pick: int,
) -> tuple[Path, str, str | None, str, str, str] | str:
    """Validate DESIGN_DIR and design.json offline; return (dir, prompt, transcript, gen_id, file, sha256)."""
    if not design_dir_str.strip():
        return "DESIGN_DIR must not be blank"
    design_dir = Path(design_dir_str)
    try:
        st = os.lstat(design_dir)
    except FileNotFoundError:
        return f"design directory does not exist: {design_dir}"
    except OSError:
        return f"could not inspect design directory: {design_dir}"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return f"design directory must be a non-symlink directory: {design_dir}"

    manifest_path = design_dir / _DESIGN_MANIFEST_NAME
    doc = _read_regular_json_file(manifest_path)
    if isinstance(doc, str):
        return doc

    if doc.get("provider") != "elevenlabs":
        return f"manifest provider must be 'elevenlabs', got {doc.get('provider')!r}"

    raw_prompt = doc.get("design_prompt")
    if not isinstance(raw_prompt, str) or not raw_prompt.isprintable():
        return "manifest design_prompt must be a printable string"
    design_prompt = raw_prompt.strip()
    if (
        len(design_prompt) < el_voices.VOICE_DESCRIPTION_MIN_CHARS
        or len(design_prompt) > el_voices.VOICE_DESCRIPTION_MAX_CHARS
    ):
        return (
            f"manifest design_prompt must be {el_voices.VOICE_DESCRIPTION_MIN_CHARS}.."
            f"{el_voices.VOICE_DESCRIPTION_MAX_CHARS} characters"
        )

    raw_transcript = doc.get("transcript")
    transcript: str | None = None
    if raw_transcript is not None:
        if not isinstance(raw_transcript, str) or not raw_transcript.isprintable():
            return "manifest transcript must be a printable string or null"
        stripped_t = raw_transcript.strip()
        transcript = stripped_t or None

    previews = doc.get("previews")
    if not isinstance(previews, list) or not previews:
        return "manifest previews must be a non-empty list"
    if pick < 1 or pick > len(previews):
        return f"--pick {pick} out of range (manifest has {len(previews)} previews)"

    item = previews[pick - 1]
    if not isinstance(item, dict):
        return f"manifest preview {pick} must be a JSON object"
    if "index" in item and item["index"] != pick:
        return f"manifest preview {pick} has mismatched index {item['index']!r}"

    raw_gen_id = item.get("generated_voice_id")
    if not isinstance(raw_gen_id, str) or not raw_gen_id.strip() or not raw_gen_id.isprintable():
        return f"manifest preview {pick} missing valid generated_voice_id"
    gen_id = raw_gen_id.strip()

    raw_sha = item.get("sha256")
    if not isinstance(raw_sha, str) or not _SHA256_HEX_RE.fullmatch(raw_sha):
        return f"manifest preview {pick} missing valid sha256"

    raw_file = item.get("file")
    if (
        not isinstance(raw_file, str)
        or not raw_file.strip()
        or not raw_file.isprintable()
        or "/" in raw_file
        or "\\" in raw_file
        or raw_file in (".", "..")
        or Path(raw_file).name != raw_file
    ):
        return f"manifest preview {pick} file must be a plain filename inside DESIGN_DIR"

    return design_dir, design_prompt, transcript, gen_id, raw_file, raw_sha


def run_voices_design_elevenlabs(args: argparse.Namespace) -> int:
    reporter = VoicesReporter(getattr(args, "progress", "text"))
    if args.out is not None:
        return reporter.fail("--out cannot be used with --provider elevenlabs (use --out-dir)")
    has_slug = args.slug is not None
    has_out_dir = args.out_dir is not None
    if has_slug and has_out_dir:
        return reporter.fail("specify either SLUG or --out-dir, not both")
    if not has_slug and not has_out_dir:
        return reporter.fail("specify either SLUG to save or --out-dir DIR to preview")
    if has_out_dir and args.name is not None:
        return reporter.fail("--name cannot be used with --out-dir")
    if has_out_dir and args.force:
        return reporter.fail("--force cannot be used with --out-dir")
    if has_out_dir and args.save_remote:
        return reporter.fail("--save-remote cannot be used with --out-dir")

    prompt = _validate_printable(
        args.prompt,
        flag="--prompt",
        reporter=reporter,
        min_len=el_voices.VOICE_DESCRIPTION_MIN_CHARS,
        max_len=el_voices.VOICE_DESCRIPTION_MAX_CHARS,
    )
    if prompt is None:
        return 1

    sample_text: str | None = None
    if args.text is not None:
        sample_text = _validate_printable(
            args.text,
            flag="--text",
            reporter=reporter,
            min_len=el_voices.DESIGN_TEXT_MIN_CHARS,
            max_len=el_voices.DESIGN_TEXT_MAX_CHARS,
        )
        if sample_text is None:
            return 1

    model_id = el_voices.DEFAULT_DESIGN_MODEL_ID
    if args.model is not None:
        checked_model = _validate_printable(args.model, flag="--model", reporter=reporter)
        if checked_model is None:
            return 1
        model_id = checked_model

    display_name: str | None = None
    if args.name is not None:
        display_name = _validate_printable(args.name, flag="--name", reporter=reporter)
        if display_name is None:
            return 1

    out_dir_target: Path | None = None
    if has_out_dir:
        checked_dir = _check_design_out_dir(args.out_dir, os.environ)
        if isinstance(checked_dir, str):
            return reporter.fail(checked_dir)
        out_dir_target = checked_dir
    else:
        check_add_voice_target(
            args.slug,
            name=display_name,
            source="design",
            transcript=sample_text,
            design_prompt=prompt,
            force=bool(args.force),
            env=os.environ,
        )
        if args.save_remote and args.force and _refuse_if_already_linked(args.slug, os.environ, reporter):
            return 1

    raw_key = _resolve_elevenlabs_key(os.environ, reporter)
    if raw_key is None:
        return 1

    try:
        result = el_voices.design_elevenlabs_voice(
            raw_key,
            prompt,
            text=sample_text,
            model_id=model_id,
        )
    except ProviderError as exc:
        return reporter.fail_provider_error(exc, secret=raw_key)

    if has_out_dir:
        assert out_dir_target is not None
        try:
            st = os.lstat(out_dir_target)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                return reporter.fail(
                    f"--out-dir is no longer a safe directory: {out_dir_target}",
                    kind="other",
                    secret=raw_key,
                )
        except OSError:
            return reporter.fail(
                f"could not re-verify --out-dir: {out_dir_target}",
                kind="other",
                secret=raw_key,
            )

        preview_entries: list[dict[str, Any]] = []
        for idx, preview in enumerate(result.previews, start=1):
            fname = f"preview-{idx}.wav"
            write_err = _atomic_write_file(
                out_dir_target / fname, preview.wav_bytes, prefix=f".preview-{idx}-"
            )
            if write_err is not None:
                return reporter.fail(write_err, kind="other", secret=raw_key)
            preview_entries.append(
                {
                    "index": idx,
                    "file": fname,
                    "generated_voice_id": preview.generated_voice_id,
                    "duration_s": preview.duration_s,
                    "sha256": preview.sha256,
                }
            )

        manifest = {
            "provider": "elevenlabs",
            "design_prompt": prompt,
            "transcript": result.transcript,
            "previews": preview_entries,
        }
        manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        write_err = _atomic_write_file(
            out_dir_target / _DESIGN_MANIFEST_NAME, manifest_bytes, prefix=".design-json-"
        )
        if write_err is not None:
            return reporter.fail(write_err, kind="other", secret=raw_key)

        print(json.dumps({"dir": str(out_dir_target.resolve()), **manifest}, ensure_ascii=False))
        return 0

    first = result.previews[0]
    effective_name = display_name if display_name is not None else args.slug

    if not args.save_remote:
        record = add_normalized_voice_bytes(
            args.slug,
            first.wav_bytes,
            name=effective_name,
            source="design",
            transcript=result.transcript,
            design_prompt=prompt,
            force=bool(args.force),
            env=os.environ,
        )
        print(json.dumps(record_to_dict(record), ensure_ascii=False))
        return 0

    try:
        created = el_voices.create_elevenlabs_designed_voice(
            raw_key,
            voice_name=effective_name,
            voice_description=prompt,
            generated_voice_id=first.generated_voice_id,
        )
    except ProviderError as exc:
        return reporter.fail_provider_error(exc, secret=raw_key)

    try:
        record = add_normalized_voice_bytes(
            args.slug,
            first.wav_bytes,
            name=effective_name,
            source="design",
            transcript=result.transcript,
            design_prompt=prompt,
            elevenlabs=ElevenLabsVoiceLink(voice_id=created.voice_id, ref_sha256=first.sha256),
            force=bool(args.force),
            env=os.environ,
        )
    except (VoiceLibraryError, OSError) as exc:
        _report_remote_create_partial_success(
            reporter,
            voice_id=created.voice_id,
            slug=args.slug,
            exc=exc,
            secret=raw_key,
        )
        return 1

    print(json.dumps(record_to_dict(record), ensure_ascii=False))
    return 0


def run_voices_save_design(args: argparse.Namespace) -> int:
    reporter = VoicesReporter(getattr(args, "progress", "text"))
    display_name: str | None = None
    if args.name is not None:
        display_name = _validate_printable(args.name, flag="--name", reporter=reporter)
        if display_name is None:
            return 1

    parsed = _parse_design_manifest(args.design_dir, args.pick)
    if isinstance(parsed, str):
        return reporter.fail(parsed)
    design_dir, design_prompt, transcript, gen_id, file_name, expected_sha256 = parsed

    effective_name = display_name if display_name is not None else args.slug
    check_add_voice_target(
        args.slug,
        name=effective_name,
        source="design",
        transcript=transcript,
        design_prompt=design_prompt,
        force=bool(args.force),
        env=os.environ,
    )
    if args.force and _refuse_if_already_linked(args.slug, os.environ, reporter):
        return 1

    wav_path = design_dir / file_name
    wav_bytes = read_wav_file_bytes(wav_path, label="preview WAV", error_cls=VoiceAudioError)
    if wav_path.resolve().parent != design_dir.resolve():
        return reporter.fail(f"preview WAV escapes design directory: {wav_path}")
    verified = verify_normalized_wav_bytes(wav_bytes)
    if verified.sha256 != expected_sha256:
        return reporter.fail(
            f"preview WAV {file_name!r} sha256 mismatch "
            f"(expected {expected_sha256}, got {verified.sha256})"
        )

    raw_key = _resolve_elevenlabs_key(os.environ, reporter)
    if raw_key is None:
        return 1

    try:
        created = el_voices.create_elevenlabs_designed_voice(
            raw_key,
            voice_name=effective_name,
            voice_description=design_prompt,
            generated_voice_id=gen_id,
        )
    except ProviderError as exc:
        return reporter.fail_provider_error(exc, secret=raw_key)

    try:
        record = add_normalized_voice_bytes(
            args.slug,
            wav_bytes,
            name=effective_name,
            source="design",
            transcript=transcript,
            design_prompt=design_prompt,
            elevenlabs=ElevenLabsVoiceLink(voice_id=created.voice_id, ref_sha256=verified.sha256),
            force=bool(args.force),
            env=os.environ,
        )
    except (VoiceLibraryError, OSError) as exc:
        _report_remote_create_partial_success(
            reporter,
            voice_id=created.voice_id,
            slug=args.slug,
            exc=exc,
            secret=raw_key,
        )
        return 1

    print(json.dumps(record_to_dict(record), ensure_ascii=False))
    return 0


def run_voices_upload(args: argparse.Namespace) -> int:
    reporter = VoicesReporter(getattr(args, "progress", "text"))
    override_name: str | None = None
    if args.name is not None:
        override_name = _validate_printable(args.name, flag="--name", reporter=reporter)
        if override_name is None:
            return 1

    record = get_voice(args.slug, os.environ)
    if record.elevenlabs is not None:
        return reporter.fail(
            f"voice {args.slug!r} is already linked to ElevenLabs voice "
            f"{record.elevenlabs.voice_id!r}; run "
            f"`scenevoice voices unlink {args.slug} --provider elevenlabs [--delete-remote]` first"
        )

    wav_path = voice_wav_path(args.slug, os.environ)
    wav_bytes = read_wav_file_bytes(wav_path, label="reference.wav", error_cls=VoiceLibraryError)
    live_sha256 = hashlib.sha256(wav_bytes).hexdigest()
    if live_sha256 != record.sha256:
        return reporter.fail(
            f"reference.wav for voice {args.slug!r} does not match voice.json sha256 "
            "(local file modified)"
        )

    raw_key = _resolve_elevenlabs_key(os.environ, reporter)
    if raw_key is None:
        return 1

    upload_name = override_name if override_name is not None else record.name
    try:
        uploaded = el_voices.upload_elevenlabs_ivc(
            raw_key,
            name=upload_name,
            wav_bytes=wav_bytes,
            description=record.design_prompt,
            remove_background_noise=bool(args.remove_background_noise),
        )
    except ProviderError as exc:
        return reporter.fail_provider_error(exc, secret=raw_key)

    try:
        updated = set_voice_elevenlabs(
            args.slug,
            ElevenLabsVoiceLink(voice_id=uploaded.voice_id, ref_sha256=live_sha256),
            env=os.environ,
        )
    except (VoiceLibraryError, OSError) as exc:
        _report_remote_create_partial_success(
            reporter,
            voice_id=uploaded.voice_id,
            slug=args.slug,
            exc=exc,
            secret=raw_key,
        )
        return 1

    if uploaded.requires_verification:
        if reporter.is_json:
            reporter.note("requires_verification", secret=raw_key)
        else:
            reporter.note(
                f"ElevenLabs voice {uploaded.voice_id} requires account verification before use",
                secret=raw_key,
            )

    print(json.dumps(record_to_dict(updated), ensure_ascii=False))
    return 0


def run_voices_unlink(args: argparse.Namespace) -> int:
    reporter = VoicesReporter(getattr(args, "progress", "text"))
    record = get_voice(args.slug, os.environ)
    if record.elevenlabs is None:
        return reporter.fail(f"voice {args.slug!r} is not linked to an ElevenLabs voice")

    if args.delete_remote:
        raw_key = _resolve_elevenlabs_key(os.environ, reporter)
        if raw_key is None:
            return 1
        try:
            el_voices.delete_elevenlabs_voice(raw_key, record.elevenlabs.voice_id)
        except ProviderError as exc:
            return reporter.fail_provider_error(exc, secret=raw_key)
        try:
            updated = clear_voice_elevenlabs(args.slug, os.environ)
        except (VoiceLibraryError, OSError) as exc:
            _report_post_delete_local_failure(
                reporter,
                voice_id=record.elevenlabs.voice_id,
                action="unlink",
                exc=exc,
                secret=raw_key,
            )
            return 1
    else:
        updated = clear_voice_elevenlabs(args.slug, os.environ)

    print(json.dumps(record_to_dict(updated), ensure_ascii=False))
    return 0


def run_voices_remove_remote(args: argparse.Namespace) -> int:
    reporter = VoicesReporter(getattr(args, "progress", "text"))
    record = check_remove_voice(args.slug, os.environ)
    if record.elevenlabs is None:
        return reporter.fail(
            f"voice {args.slug!r} is not linked to an ElevenLabs voice "
            "(omit --delete-remote to remove locally)"
        )

    raw_key = _resolve_elevenlabs_key(os.environ, reporter)
    if raw_key is None:
        return 1

    try:
        el_voices.delete_elevenlabs_voice(raw_key, record.elevenlabs.voice_id)
    except ProviderError as exc:
        return reporter.fail_provider_error(exc, secret=raw_key)

    try:
        remove_voice(args.slug, os.environ)
    except (VoiceLibraryError, OSError) as exc:
        _report_post_delete_local_failure(
            reporter,
            voice_id=record.elevenlabs.voice_id,
            action="remove",
            exc=exc,
            secret=raw_key,
        )
        return 1

    reporter.ok(f"removed {args.slug}", secret=raw_key)
    return 0
