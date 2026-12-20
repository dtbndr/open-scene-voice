"""CLI handlers for `scenevoice voices {list,add,show,remove,design}`."""

from __future__ import annotations

import argparse
import json
import os
import stat
import tempfile
from collections.abc import Mapping
from pathlib import Path

from scenevoice.cli.voices_elevenlabs import (
    run_voices_design_elevenlabs,
    run_voices_remove_remote,
    run_voices_save_design,
    run_voices_unlink,
    run_voices_upload,
)
from scenevoice.cli.voices_progress import VoicesReporter
from scenevoice.keys.key_file_path import key_file_path
from scenevoice.tools.local_http import (
    LocalHttpError,
    design_local_http,
    find_local_http_design,
)
from scenevoice.tools.settings import LOCAL_HTTP_DESIGN_MODEL
from scenevoice.voices import (
    VoiceLibraryError,
    add_voice,
    add_voice_bytes,
    check_add_voice_target,
    get_voice,
    list_voices,
    normalize_wav_bytes,
    remove_voice,
    voices_dir,
)
from scenevoice.voices.schema import record_to_dict

_DEFAULT_DESIGN_SAMPLE_TEXT = (
    "The morning sun rose quietly over the harbor, casting warm golden light across the calm water."
)


def _current_umask() -> int:
    mask = os.umask(0)
    try:
        return mask
    finally:
        os.umask(mask)


def _check_design_out_target(out_path: str, environ: Mapping[str, str]) -> Path | str:
    """Validate preview `--out`: non-blank, existing parent, absent/regular, never key file or Voice Library."""
    if not out_path.strip():
        return "--out path must not be blank"
    out = Path(out_path)
    if not out.parent.is_dir():
        return f"parent directory does not exist: {out.parent}"
    try:
        mode = os.lstat(out).st_mode
    except FileNotFoundError:
        pass
    except OSError:
        return f"could not check {out}"
    else:
        if not stat.S_ISREG(mode):
            return f"{out} exists and is not a regular file"

    key_path = key_file_path(environ)
    try:
        if out.resolve() == key_path.resolve():
            return "--out must not target the active key file"
    except OSError:
        pass
    try:
        if out.exists() and key_path.exists() and os.path.samefile(out, key_path):
            return "--out must not target the active key file"
    except OSError:
        pass

    try:
        voices_root = voices_dir(environ).resolve()
        out_resolved = out.resolve()
        parent_resolved = out.parent.resolve()
    except OSError:
        return f"could not resolve path safety for {out}"
    if out_resolved.is_relative_to(voices_root) or parent_resolved.is_relative_to(voices_root):
        return "--out must not target the voice library directory"

    return out


def _write_preview_wav(out: Path, wav: bytes) -> str | None:
    """Atomically write preview WAV bytes to `out` with fsync and umask-derived permissions."""
    temp: str | None = None
    try:
        fd, temp = tempfile.mkstemp(prefix=".design-", suffix=".tmp", dir=out.parent)
        with os.fdopen(fd, "wb") as handle:
            handle.write(wav)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, 0o666 & ~_current_umask())
        os.replace(temp, out)
        temp = None
        return None
    except OSError:
        return f"could not write {out}"
    finally:
        if temp is not None:
            try:
                os.unlink(temp)
            except OSError:
                pass


def _run_voices_design(args: argparse.Namespace, reporter: VoicesReporter) -> int:
    if getattr(args, "out_dir", None) is not None:
        return reporter.fail("--out-dir cannot be used with --provider local-http")
    if getattr(args, "save_remote", False):
        return reporter.fail("--save-remote cannot be used with --provider local-http")
    has_slug = args.slug is not None
    has_out = args.out is not None
    if has_slug and has_out:
        return reporter.fail("specify either SLUG or --out, not both")
    if not has_slug and not has_out:
        return reporter.fail("specify either SLUG to save or --out FILE to preview")
    if has_out and args.name is not None:
        return reporter.fail("--name cannot be used with --out")
    if has_out and args.force:
        return reporter.fail("--force cannot be used with --out")

    if not args.prompt.strip() or not args.prompt.isprintable():
        return reporter.fail("--prompt must be a non-blank line of text")
    prompt = args.prompt.strip()

    if args.text is not None:
        if not args.text.strip() or not args.text.isprintable():
            return reporter.fail("--text must be a non-blank line of text")
        sample_text = args.text.strip()
    else:
        sample_text = _DEFAULT_DESIGN_SAMPLE_TEXT

    if args.model is not None and (not args.model.strip() or not args.model.isprintable()):
        return reporter.fail("--model must be a non-blank line of text")

    preview_target: Path | None = None
    if has_slug:
        check_add_voice_target(
            args.slug,
            name=args.name,
            source="design",
            transcript=sample_text,
            design_prompt=prompt,
            force=bool(args.force),
            env=os.environ,
        )
    else:
        checked = _check_design_out_target(args.out, os.environ)
        if isinstance(checked, str):
            return reporter.fail(checked)
        preview_target = checked

    found = find_local_http_design(os.environ, model_override=args.model)
    if isinstance(found, str):
        return reporter.fail(found)

    raw_wav = design_local_http(found.base_url, found.model, sample_text, prompt)
    if isinstance(raw_wav, LocalHttpError):
        msg = raw_wav.message
        if raw_wav.status is not None and 400 <= raw_wav.status <= 599 and not found.model_explicit:
            msg = (
                f"{msg} (hint: set {LOCAL_HTTP_DESIGN_MODEL} or pass --model "
                "to specify your VoiceDesign model)"
            )
        return reporter.fail_local_http_error(raw_wav, msg)

    if has_slug:
        record = add_voice_bytes(
            args.slug,
            raw_wav,
            name=args.name,
            source="design",
            transcript=sample_text,
            design_prompt=prompt,
            force=bool(args.force),
            env=os.environ,
        )
        print(json.dumps(record_to_dict(record), ensure_ascii=False))
        return 0

    assert preview_target is not None
    normalized = normalize_wav_bytes(raw_wav)
    write_err = _write_preview_wav(preview_target, normalized.wav_bytes)
    if write_err is not None:
        return reporter.fail(write_err, kind="other")

    preview = {
        "path": str(preview_target.resolve()),
        "duration_s": normalized.duration_s,
        "sha256": normalized.sha256,
        "transcript": sample_text,
        "design_prompt": prompt,
    }
    print(json.dumps(preview, ensure_ascii=False))
    return 0


def run_voices_command(args: argparse.Namespace) -> int:
    reporter = VoicesReporter(getattr(args, "progress", "text"))
    try:
        if args.voices_command == "list":
            records = list_voices(os.environ)
            print(json.dumps([record_to_dict(r) for r in records], ensure_ascii=False))
            return 0

        if args.voices_command == "add":
            transcript = args.transcript.strip() or None if args.transcript is not None else None
            design_prompt = (
                args.design_prompt.strip() or None if args.design_prompt is not None else None
            )
            record = add_voice(
                args.slug,
                args.wav_path,
                name=args.name,
                source=args.source,
                transcript=transcript,
                design_prompt=design_prompt,
                force=bool(args.force),
                env=os.environ,
            )
            print(json.dumps(record_to_dict(record), ensure_ascii=False))
            return 0

        if args.voices_command == "show":
            record = get_voice(args.slug, os.environ)
            print(json.dumps(record_to_dict(record), ensure_ascii=False))
            return 0

        if args.voices_command == "remove":
            if getattr(args, "delete_remote", False):
                return run_voices_remove_remote(args)
            remove_voice(args.slug, os.environ)
            reporter.ok(f"removed {args.slug}")
            return 0

        if args.voices_command == "design":
            if getattr(args, "provider", "local-http") == "elevenlabs":
                return run_voices_design_elevenlabs(args)
            return _run_voices_design(args, reporter)

        if args.voices_command == "save-design":
            return run_voices_save_design(args)

        if args.voices_command == "upload":
            return run_voices_upload(args)

        if args.voices_command == "unlink":
            return run_voices_unlink(args)
    except VoiceLibraryError as exc:
        return reporter.fail(str(exc), kind="invalid_input")

    return reporter.fail(f"unknown voices subcommand: {args.voices_command!r}")
