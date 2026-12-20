"""Hosted ElevenLabs Voice Library mutation routes (`save-remote`, `upload`, `unlink`, remote `delete`)."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Mapping
from pathlib import Path

from scenevoice import voices
from scenevoice.voices.schema import record_to_dict

from .busy_message import busy_message
from .error_envelope import error_envelope
from .job_runner import JobRunner
from .json_response import json_response
from .regular_file import regular_file
from .request import Request
from .response import Response
from .route_table import Handler
from .voice_design_routes import (
    ELEVENLABS_VOICES_TIMEOUT_SECONDS,
    PREVIEW_ID_RE,
    PREVIEW_NOT_FOUND,
    DesignPreviewStore,
    extract_voices_failure,
    opt_printable,
    rmtree_quiet,
    run_voices_cli_json,
    voices_dir_overlaps_key_file,
)

_SAVE_REMOTE_ALLOWED_KEYS = frozenset({"preview_id", "slug", "name", "force", "confirm"})
_SAVE_REMOTE_REQUIRED_KEYS = frozenset({"preview_id", "slug", "confirm"})
_SAVE_REMOTE_CONFIRM_KEYS = frozenset({"preview_id", "slug", "save_remote"})

_UPLOAD_ALLOWED_KEYS = frozenset({"name", "remove_background_noise", "confirm"})
_UPLOAD_CONFIRM_KEYS = frozenset({"slug", "sha256"})

_UNLINK_LOCAL_KEYS = frozenset({"delete_remote"})
_UNLINK_REMOTE_KEYS = frozenset({"delete_remote", "confirm"})
_DELETE_REMOTE_KEYS = frozenset({"delete_remote", "confirm"})
_VOICE_ID_CONFIRM_KEYS = frozenset({"slug", "voice_id"})

_BAD_REQUEST = "Send a valid voice request."
_CHANGED = "The voice request changed before it started. Try again."
_CORRUPT_MESSAGE = "Voice library entry is corrupted."
_NOT_FOUND_MESSAGE = "Voice not found."
_KEY_FILE_OVERLAP_MESSAGE = "Voice library cannot overlap the active key file."
_PREVIEW_CHANGED = "Preview audio changed; generate a new preview."
_CLI_FAILED = "SceneVoice could not finish updating the voice."


def _parse_voice_stdout(data: bytes) -> dict[str, object] | None:
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("slug"), str):
        return None
    return payload


def _cli_result_or_error(
    result: tuple[int, bool, bytes | None, list[dict[str, object]]] | Response,
) -> tuple[bytes, list[dict[str, object]]] | Response:
    if isinstance(result, Response):
        return result
    code, timed_out, stdout_data, events = result
    if timed_out or stdout_data is None:
        return error_envelope("cli_failed", _CLI_FAILED)
    if code != 0:
        failure = extract_voices_failure(events)
        if failure is not None:
            return json_response(200, {"ok": False, "failure": failure})
        return error_envelope("cli_failed", _CLI_FAILED)
    return stdout_data, events


def post_save_remote(
    *,
    env: Mapping[str, str],
    runner: JobRunner,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
    voices_lock: threading.Lock,
    preview_store: DesignPreviewStore,
    timeout: float = ELEVENLABS_VOICES_TIMEOUT_SECONDS,
) -> Handler:
    def handle(request: Request) -> Response:
        body = request.json_body
        if not isinstance(body, dict) or not (_SAVE_REMOTE_REQUIRED_KEYS <= set(body) <= _SAVE_REMOTE_ALLOWED_KEYS):
            return error_envelope("bad_request", _BAD_REQUEST)
        preview_id, slug = body["preview_id"], body["slug"]
        force = body.get("force", False)
        if not isinstance(preview_id, str) or not isinstance(slug, str) or type(force) is not bool:
            return error_envelope("bad_request", _BAD_REQUEST)
        ok_name, name = opt_printable(body.get("name"))
        if not ok_name:
            return error_envelope("bad_request", _BAD_REQUEST)
        try:
            voices.validate_slug(slug)
        except voices.InvalidVoiceSlugError as exc:
            return error_envelope("bad_request", str(exc))

        confirm = body["confirm"]
        if not isinstance(confirm, dict) or set(confirm) != _SAVE_REMOTE_CONFIRM_KEYS:
            return error_envelope("bad_request", _BAD_REQUEST)
        c_pid, c_slug, c_remote = confirm["preview_id"], confirm["slug"], confirm["save_remote"]
        if not isinstance(c_pid, str) or not isinstance(c_slug, str) or type(c_remote) is not bool:
            return error_envelope("bad_request", _BAD_REQUEST)
        if c_pid != preview_id or c_slug != slug or c_remote is not True:
            return error_envelope("changed", _CHANGED)

        if PREVIEW_ID_RE.fullmatch(preview_id) is None:
            return error_envelope("not_found", PREVIEW_NOT_FOUND)

        with runner.exclusive_operation("voice_library") as admitted:
            if admitted is None:
                return error_envelope("busy", busy_message(runner.busy_reason()))
            with voices_lock:
                if voices_dir_overlaps_key_file(env, key_file):
                    return error_envelope("not_allowed", _KEY_FILE_OVERLAP_MESSAGE)
                found = preview_store.get_locked(preview_id)
                if found is None or found[0].provider != "elevenlabs":
                    return error_envelope("not_found", PREVIEW_NOT_FOUND)
                batch, item = found
                manifest_ok = regular_file(launch_dir, "voice-design", batch.batch_id, "design.json", key_file=key_file)
                wav_path = regular_file(launch_dir, "voice-design", batch.batch_id, item.path.name, key_file=key_file)
                if manifest_ok is None or wav_path is None:
                    return error_envelope("not_found", PREVIEW_NOT_FOUND)
                try:
                    raw = voices.read_wav_file_bytes(wav_path, label="preview WAV")
                except voices.VoiceAudioError as exc:
                    if isinstance(exc.__cause__, FileNotFoundError):
                        return error_envelope("not_found", PREVIEW_NOT_FOUND)
                    return error_envelope("changed", _PREVIEW_CHANGED)
                if hashlib.sha256(raw).hexdigest() != item.sha256:
                    return error_envelope("changed", _PREVIEW_CHANGED)
                if not force:
                    try:
                        voices.check_add_voice_target(slug, name=name, source="design", force=False, env=env)
                    except voices.VoiceAlreadyExistsError:
                        return error_envelope("not_allowed", f"Voice '{slug}' already exists.")
                    except voices.VoiceCorruptError:
                        return error_envelope("internal_error", _CORRUPT_MESSAGE)
                preview_store.in_flight_slug = slug
                preview_store.in_flight_save_remote = True

            try:
                argv = [
                    "voices",
                    "save-design",
                    slug,
                    os.path.abspath(batch.batch_dir),
                    "--pick",
                    str(item.index),
                    "--provider",
                    "elevenlabs",
                ]
                if name is not None:
                    argv.append(f"--name={name}")
                if force:
                    argv.append("--force")
                argv.extend(["--progress", "json"])

                raw_res = run_voices_cli_json(
                    runner=runner,
                    argv=argv,
                    timeout=timeout,
                    env=env,
                    launch_dir=launch_dir,
                    workspace=workspace,
                    key_file=key_file,
                )
                checked = _cli_result_or_error(raw_res)
                if isinstance(checked, Response):
                    return checked
                stdout_data, _ = checked
                voice_dict = _parse_voice_stdout(stdout_data)
                if voice_dict is None:
                    return error_envelope("cli_failed", _CLI_FAILED)
                with voices_lock:
                    preview_store.clear_batch_locked(batch.batch_id)
                    rmtree_quiet(batch.batch_dir)
                return json_response(200, {"ok": True, "voice": voice_dict})
            finally:
                with voices_lock:
                    preview_store.in_flight_slug = None
                    preview_store.in_flight_save_remote = False

    return handle


def post_elevenlabs_upload(
    *,
    slug: str,
    env: Mapping[str, str],
    runner: JobRunner,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
    voices_lock: threading.Lock,
    preview_store: DesignPreviewStore,
    timeout: float = ELEVENLABS_VOICES_TIMEOUT_SECONDS,
) -> Handler:
    def handle(request: Request) -> Response:
        try:
            voices.validate_slug(slug)
        except voices.InvalidVoiceSlugError:
            return error_envelope("not_found", _NOT_FOUND_MESSAGE)

        body = request.json_body
        if not isinstance(body, dict) or "confirm" not in body or not set(body) <= _UPLOAD_ALLOWED_KEYS:
            return error_envelope("bad_request", _BAD_REQUEST)
        ok_name, name = opt_printable(body.get("name"))
        remove_bg = body.get("remove_background_noise", False)
        if not ok_name or type(remove_bg) is not bool:
            return error_envelope("bad_request", _BAD_REQUEST)
        confirm = body["confirm"]
        if not isinstance(confirm, dict) or set(confirm) != _UPLOAD_CONFIRM_KEYS:
            return error_envelope("bad_request", _BAD_REQUEST)
        c_slug, c_sha = confirm["slug"], confirm["sha256"]
        if not isinstance(c_slug, str) or not isinstance(c_sha, str):
            return error_envelope("bad_request", _BAD_REQUEST)

        with runner.exclusive_operation("voice_library") as admitted:
            if admitted is None:
                return error_envelope("busy", busy_message(runner.busy_reason()))
            with voices_lock:
                if voices_dir_overlaps_key_file(env, key_file):
                    return error_envelope("not_allowed", _KEY_FILE_OVERLAP_MESSAGE)
                try:
                    record = voices.get_voice(slug, env)
                except voices.VoiceNotFoundError:
                    return error_envelope("not_found", _NOT_FOUND_MESSAGE)
                except voices.VoiceCorruptError:
                    return error_envelope("internal_error", _CORRUPT_MESSAGE)
                if record.elevenlabs is not None:
                    return error_envelope("not_allowed", f"Voice '{slug}' is already linked to ElevenLabs.")
                if c_slug != slug or c_sha != record.sha256:
                    return error_envelope("changed", _CHANGED)
                preview_store.in_flight_slug = slug

            try:
                argv = ["voices", "upload", slug, "--provider", "elevenlabs"]
                if name is not None:
                    argv.append(f"--name={name}")
                if remove_bg:
                    argv.append("--remove-background-noise")
                argv.extend(["--progress", "json"])

                raw_res = run_voices_cli_json(
                    runner=runner,
                    argv=argv,
                    timeout=timeout,
                    env=env,
                    launch_dir=launch_dir,
                    workspace=workspace,
                    key_file=key_file,
                )
                checked = _cli_result_or_error(raw_res)
                if isinstance(checked, Response):
                    return checked
                stdout_data, events = checked
                voice_dict = _parse_voice_stdout(stdout_data)
                if voice_dict is None:
                    return error_envelope("cli_failed", _CLI_FAILED)
                requires_verification = any(
                    ev.get("command") == "voices"
                    and ev.get("type") == "note"
                    and ev.get("message") == "requires_verification"
                    for ev in events
                )
                return json_response(
                    200,
                    {"ok": True, "voice": voice_dict, "requires_verification": requires_verification},
                )
            finally:
                with voices_lock:
                    preview_store.in_flight_slug = None

    return handle


def post_elevenlabs_unlink(
    *,
    slug: str,
    env: Mapping[str, str],
    runner: JobRunner,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
    voices_lock: threading.Lock,
    preview_store: DesignPreviewStore,
    timeout: float = ELEVENLABS_VOICES_TIMEOUT_SECONDS,
) -> Handler:
    def handle(request: Request) -> Response:
        try:
            voices.validate_slug(slug)
        except voices.InvalidVoiceSlugError:
            return error_envelope("not_found", _NOT_FOUND_MESSAGE)

        body = request.json_body
        if not isinstance(body, dict):
            return error_envelope("bad_request", _BAD_REQUEST)
        delete_remote = body.get("delete_remote", False)
        if type(delete_remote) is not bool:
            return error_envelope("bad_request", _BAD_REQUEST)

        c_slug = ""
        c_vid = ""
        if not delete_remote:
            if not set(body) <= _UNLINK_LOCAL_KEYS:
                return error_envelope("bad_request", _BAD_REQUEST)
        else:
            if set(body) != _UNLINK_REMOTE_KEYS:
                return error_envelope("bad_request", _BAD_REQUEST)
            confirm = body["confirm"]
            if not isinstance(confirm, dict) or set(confirm) != _VOICE_ID_CONFIRM_KEYS:
                return error_envelope("bad_request", _BAD_REQUEST)
            raw_slug, raw_vid = confirm["slug"], confirm["voice_id"]
            if not isinstance(raw_slug, str) or not isinstance(raw_vid, str):
                return error_envelope("bad_request", _BAD_REQUEST)
            c_slug, c_vid = raw_slug, raw_vid

        with runner.exclusive_operation("voice_library") as admitted:
            if admitted is None:
                return error_envelope("busy", busy_message(runner.busy_reason()))
            if not delete_remote:
                with voices_lock:
                    if voices_dir_overlaps_key_file(env, key_file):
                        return error_envelope("not_allowed", _KEY_FILE_OVERLAP_MESSAGE)
                    try:
                        record = voices.get_voice(slug, env)
                    except voices.VoiceNotFoundError:
                        return error_envelope("not_found", _NOT_FOUND_MESSAGE)
                    except voices.VoiceCorruptError:
                        return error_envelope("internal_error", _CORRUPT_MESSAGE)
                    if record.elevenlabs is None:
                        return error_envelope("not_allowed", f"Voice '{slug}' is not linked to ElevenLabs.")
                    try:
                        updated = voices.clear_voice_elevenlabs(slug, env)
                    except voices.VoiceNotFoundError:
                        return error_envelope("not_found", _NOT_FOUND_MESSAGE)
                    except voices.VoiceCorruptError:
                        return error_envelope("internal_error", _CORRUPT_MESSAGE)
                return json_response(200, {"ok": True, "voice": record_to_dict(updated)})

            with voices_lock:
                if voices_dir_overlaps_key_file(env, key_file):
                    return error_envelope("not_allowed", _KEY_FILE_OVERLAP_MESSAGE)
                try:
                    record = voices.get_voice(slug, env)
                except voices.VoiceNotFoundError:
                    return error_envelope("not_found", _NOT_FOUND_MESSAGE)
                except voices.VoiceCorruptError:
                    return error_envelope("internal_error", _CORRUPT_MESSAGE)
                if record.elevenlabs is None:
                    return error_envelope("not_allowed", f"Voice '{slug}' is not linked to ElevenLabs.")
                if c_slug != slug or c_vid != record.elevenlabs.voice_id:
                    return error_envelope("changed", _CHANGED)
                preview_store.in_flight_slug = slug

            try:
                argv = ["voices", "unlink", slug, "--provider", "elevenlabs", "--delete-remote", "--progress", "json"]
                raw_res = run_voices_cli_json(
                    runner=runner,
                    argv=argv,
                    timeout=timeout,
                    env=env,
                    launch_dir=launch_dir,
                    workspace=workspace,
                    key_file=key_file,
                )
                checked = _cli_result_or_error(raw_res)
                if isinstance(checked, Response):
                    return checked
                stdout_data, _ = checked
                voice_dict = _parse_voice_stdout(stdout_data)
                if voice_dict is None:
                    return error_envelope("cli_failed", _CLI_FAILED)
                return json_response(200, {"ok": True, "voice": voice_dict})
            finally:
                with voices_lock:
                    preview_store.in_flight_slug = None

    return handle


def post_voice_delete_remote(
    *,
    slug: str,
    env: Mapping[str, str],
    runner: JobRunner,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
    voices_lock: threading.Lock,
    preview_store: DesignPreviewStore,
    timeout: float = ELEVENLABS_VOICES_TIMEOUT_SECONDS,
) -> Handler:
    def handle(request: Request) -> Response:
        try:
            voices.validate_slug(slug)
        except voices.InvalidVoiceSlugError:
            return error_envelope("not_found", _NOT_FOUND_MESSAGE)

        body = request.json_body
        if not isinstance(body, dict) or set(body) != _DELETE_REMOTE_KEYS:
            return error_envelope("bad_request", _BAD_REQUEST)
        delete_remote = body["delete_remote"]
        if type(delete_remote) is not bool or delete_remote is not True:
            return error_envelope("bad_request", _BAD_REQUEST)
        confirm = body["confirm"]
        if not isinstance(confirm, dict) or set(confirm) != _VOICE_ID_CONFIRM_KEYS:
            return error_envelope("bad_request", _BAD_REQUEST)
        c_slug, c_vid = confirm["slug"], confirm["voice_id"]
        if not isinstance(c_slug, str) or not isinstance(c_vid, str):
            return error_envelope("bad_request", _BAD_REQUEST)

        with runner.exclusive_operation("voice_library") as admitted:
            if admitted is None:
                return error_envelope("busy", busy_message(runner.busy_reason()))
            with voices_lock:
                if voices_dir_overlaps_key_file(env, key_file):
                    return error_envelope("not_allowed", _KEY_FILE_OVERLAP_MESSAGE)
                try:
                    record = voices.check_remove_voice(slug, env)
                except voices.VoiceNotFoundError:
                    return error_envelope("not_found", _NOT_FOUND_MESSAGE)
                except voices.VoiceCorruptError:
                    return error_envelope("internal_error", _CORRUPT_MESSAGE)
                if record.elevenlabs is None:
                    return error_envelope("not_allowed", f"Voice '{slug}' is not linked to ElevenLabs.")
                if c_slug != slug or c_vid != record.elevenlabs.voice_id:
                    return error_envelope("changed", _CHANGED)
                preview_store.in_flight_slug = slug

            try:
                argv = ["voices", "remove", slug, "--delete-remote", "--progress", "json"]
                raw_res = run_voices_cli_json(
                    runner=runner,
                    argv=argv,
                    timeout=timeout,
                    env=env,
                    launch_dir=launch_dir,
                    workspace=workspace,
                    key_file=key_file,
                )
                checked = _cli_result_or_error(raw_res)
                if isinstance(checked, Response):
                    return checked
                return json_response(200, {"ok": True, "deleted": slug})
            finally:
                with voices_lock:
                    preview_store.in_flight_slug = None

    return handle
