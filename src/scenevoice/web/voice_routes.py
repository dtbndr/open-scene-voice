"""Route table, CRUD, audio streaming, and key_file guard for `/api/voices`."""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from scenevoice import voices
from scenevoice.tools.local_http import LocalHttpDesign, find_local_http_design
from scenevoice.voices import VoiceSource, add_normalized_voice_bytes
from scenevoice.voices.normalize import MAX_WAV_BYTES
from scenevoice.voices.schema import record_to_dict

from . import voice_design_routes as design_routes
from . import voice_elevenlabs_routes as elevenlabs_routes
from .busy_message import busy_message
from .dispatch import with_body_cap
from .error_envelope import error_envelope
from .job_runner import JobRunner
from .json_response import json_response
from .request import Request
from .response import Response
from .route_table import Handler
from .serve_audio import _serve as serve_wav_file

VOICES_CREATE_BODY_CAP = 36 * 1024 * 1024
_CREATE_ALLOWED_KEYS = frozenset({"slug", "name", "source", "transcript", "wav_base64", "preview_id", "force"})
_UPLOAD_SOURCES = frozenset({"upload", "record"})
_PREVIEW_WAV_RE = re.compile(r"/api/voices/design/previews/(?P<id>[^/]+)\.wav")
_VOICE_AUDIO_RE = re.compile(r"/api/voices/(?P<slug>[^/]+)/audio\.wav")
_VOICE_EL_UPLOAD_RE = re.compile(r"/api/voices/(?P<slug>[^/]+)/elevenlabs/upload")
_VOICE_EL_UNLINK_RE = re.compile(r"/api/voices/(?P<slug>[^/]+)/elevenlabs/unlink")
_VOICE_DELETE_RE = re.compile(r"/api/voices/(?P<slug>[^/]+)/delete")
_VOICE_ITEM_RE = re.compile(r"/api/voices/(?P<slug>[^/]+)")

_BAD_REQUEST = "Send a valid voice request."
_CORRUPT_MESSAGE = "Voice library entry is corrupted."
_NOT_FOUND_MESSAGE = "Voice not found."
_KEY_FILE_OVERLAP_MESSAGE = "Voice library cannot overlap the active key file."
_PREVIEW_CHANGED = "Preview audio changed; generate a new preview."


@dataclass(frozen=True)
class _CreateRequest:
    slug: str
    name: str
    source: VoiceSource
    transcript: str | None
    raw_wav: bytes | None
    preview_id: str | None
    force: bool


def _voices_dir_overlaps_key_file(env: Mapping[str, str], key_file: Path | None) -> bool:
    return design_routes.voices_dir_overlaps_key_file(env, key_file)


def _design_readiness(env: Mapping[str, str]) -> dict[str, object]:
    found = find_local_http_design(env)
    if isinstance(found, LocalHttpDesign):
        return {"configured": True, "url": found.base_url, "model": found.model, "problem": None}
    return {"configured": False, "url": None, "model": None, "problem": found}


def _parse_create_request(body: object) -> _CreateRequest | Response:
    if not isinstance(body, dict) or not set(body) <= _CREATE_ALLOWED_KEYS:
        return error_envelope("bad_request", _BAD_REQUEST)
    slug, force = body.get("slug"), body.get("force", False)
    if not isinstance(slug, str) or type(force) is not bool:
        return error_envelope("bad_request", _BAD_REQUEST)
    for key in ("name", "transcript", "wav_base64", "preview_id"):
        if body.get(key) is not None and not isinstance(body.get(key), str):
            return error_envelope("bad_request", _BAD_REQUEST)

    wav_b64 = cast(str | None, body.get("wav_base64"))
    preview_id = cast(str | None, body.get("preview_id"))
    if (wav_b64 is not None) == (preview_id is not None):
        return error_envelope("bad_request", _BAD_REQUEST)
    try:
        voices.validate_slug(slug)
    except voices.InvalidVoiceSlugError as exc:
        return error_envelope("bad_request", str(exc))

    name_raw = cast(str | None, body.get("name"))
    resolved_name = name_raw.strip() if name_raw is not None and name_raw.strip() else slug
    transcript_raw = cast(str | None, body.get("transcript"))
    resolved_transcript = transcript_raw.strip() or None if transcript_raw is not None else None
    source_raw = body.get("source")

    if wav_b64 is not None:
        if not isinstance(source_raw, str) or source_raw not in _UPLOAD_SOURCES:
            return error_envelope("bad_request", _BAD_REQUEST)
        if not wav_b64.isascii():
            return error_envelope("bad_request", "wav_base64 must be valid ASCII base64.")
        try:
            raw_wav = base64.b64decode(wav_b64, validate=True)
        except (binascii.Error, ValueError):
            return error_envelope("bad_request", "wav_base64 must be valid ASCII base64.")
        if not raw_wav or len(raw_wav) > MAX_WAV_BYTES:
            return error_envelope("bad_request", f"WAV audio must be between 1 byte and {MAX_WAV_BYTES} bytes.")
        return _CreateRequest(slug, resolved_name, cast(VoiceSource, source_raw), resolved_transcript, raw_wav, None, force)

    assert preview_id is not None
    if source_raw is not None and source_raw != "design":
        return error_envelope("bad_request", _BAD_REQUEST)
    if design_routes.PREVIEW_ID_RE.fullmatch(preview_id) is None:
        return error_envelope("not_found", design_routes.PREVIEW_NOT_FOUND)
    return _CreateRequest(slug, resolved_name, "design", resolved_transcript, None, preview_id, force)


def _get_voices(env: Mapping[str, str], voices_lock: threading.Lock) -> Handler:
    def handle(request: Request) -> Response:
        try:
            with voices_lock:
                records = voices.list_voices(env)
        except voices.VoiceCorruptError:
            return error_envelope("internal_error", _CORRUPT_MESSAGE)
        return json_response(200, {"voices": [record_to_dict(r) for r in records], "design": _design_readiness(env)})

    return handle


def _post_voices(
    *, env: Mapping[str, str], runner: JobRunner, key_file: Path | None, voices_lock: threading.Lock, preview_store: design_routes.DesignPreviewStore
) -> Handler:
    def _create_locked(req: _CreateRequest) -> Response:
        if preview_store.in_flight_slug == req.slug or (
            req.preview_id is not None and preview_store.in_flight_save_remote
        ):
            return error_envelope("busy", busy_message("voice_library"))
        if _voices_dir_overlaps_key_file(env, key_file):
            return error_envelope("not_allowed", _KEY_FILE_OVERLAP_MESSAGE)
        try:
            if req.raw_wav is not None:
                record = voices.add_voice_bytes(
                    req.slug, req.raw_wav, name=req.name, source=req.source, transcript=req.transcript, force=req.force, env=env
                )
                return json_response(201, {"voice": record_to_dict(record)})

            assert req.preview_id is not None
            found = preview_store.get_locked(req.preview_id)
            if found is None:
                return error_envelope("not_found", design_routes.PREVIEW_NOT_FOUND)
            batch, item = found
            try:
                raw = voices.read_wav_file_bytes(item.path, label="preview WAV")
            except voices.VoiceAudioError as exc:
                if isinstance(exc.__cause__, FileNotFoundError):
                    return error_envelope("not_found", design_routes.PREVIEW_NOT_FOUND)
                return error_envelope("changed", _PREVIEW_CHANGED)
            if hashlib.sha256(raw).hexdigest() != item.sha256:
                return error_envelope("changed", _PREVIEW_CHANGED)

            resolved_transcript = req.transcript if req.transcript is not None else batch.text
            try:
                record = add_normalized_voice_bytes(
                    req.slug, raw, name=req.name, source="design", transcript=resolved_transcript, design_prompt=batch.prompt, force=req.force, env=env
                )
            except voices.VoiceAudioError:
                return error_envelope("changed", _PREVIEW_CHANGED)
            design_routes.rmtree_quiet(batch.batch_dir)
            preview_store.clear_batch_locked(batch.batch_id)
            return json_response(201, {"voice": record_to_dict(record)})
        except voices.InvalidVoiceSlugError as exc:
            return error_envelope("bad_request", str(exc))
        except voices.VoiceAlreadyExistsError:
            return error_envelope("not_allowed", f"Voice '{req.slug}' already exists.")
        except voices.VoiceAudioError as exc:
            return error_envelope("bad_request", str(exc))
        except voices.VoiceCorruptError:
            return error_envelope("internal_error", _CORRUPT_MESSAGE)
        except voices.VoiceLibraryError as exc:
            return error_envelope("bad_request", str(exc))

    def handle(request: Request) -> Response:
        parsed = _parse_create_request(request.json_body)
        if isinstance(parsed, Response):
            return parsed
        if parsed.force:
            with runner.exclusive_operation("voice_library") as admitted:
                if admitted is None:
                    return error_envelope("busy", busy_message(runner.busy_reason()))
                with voices_lock:
                    return _create_locked(parsed)
        with voices_lock:
            return _create_locked(parsed)

    return with_body_cap(handle, VOICES_CREATE_BODY_CAP)


def _delete_voice(
    *, slug: str, env: Mapping[str, str], runner: JobRunner, key_file: Path | None, voices_lock: threading.Lock
) -> Handler:
    def handle(request: Request) -> Response:
        try:
            voices.validate_slug(slug)
        except voices.InvalidVoiceSlugError:
            return error_envelope("not_found", _NOT_FOUND_MESSAGE)

        with runner.exclusive_operation("voice_library") as admitted:
            if admitted is None:
                return error_envelope("busy", busy_message(runner.busy_reason()))
            with voices_lock:
                if _voices_dir_overlaps_key_file(env, key_file):
                    return error_envelope("not_allowed", _KEY_FILE_OVERLAP_MESSAGE)
                try:
                    voices.remove_voice(slug, env)
                except voices.VoiceNotFoundError:
                    return error_envelope("not_found", _NOT_FOUND_MESSAGE)
                except voices.VoiceCorruptError:
                    return error_envelope("internal_error", _CORRUPT_MESSAGE)
        return json_response(200, {"deleted": slug})

    return handle


def _get_voice_audio(*, slug: str, env: Mapping[str, str], key_file: Path | None, voices_lock: threading.Lock) -> Handler:
    def handle(request: Request) -> Response:
        try:
            voices.validate_slug(slug)
        except voices.InvalidVoiceSlugError:
            return error_envelope("not_found", _NOT_FOUND_MESSAGE)
        try:
            with voices_lock:
                path = voices.voice_wav_path(slug, env)
        except voices.VoiceNotFoundError:
            return error_envelope("not_found", _NOT_FOUND_MESSAGE)
        except voices.VoiceCorruptError:
            return error_envelope("internal_error", _CORRUPT_MESSAGE)
        return serve_wav_file(path, request.header("range"), key_file, None)

    return handle


class VoiceRoutes(Mapping[str, Mapping[str, Handler]]):
    """Route table for `/api/voices`, `/api/voices/{slug}`, `/api/voices/{slug}/audio.wav`, and VoiceDesign."""

    def __init__(
        self, *, env: Mapping[str, str], runner: JobRunner, launch_dir: Path, workspace: Path,
        key_file: Path | None, voices_lock: threading.Lock, timeout: float = 120.0,
        elevenlabs_timeout: float = design_routes.ELEVENLABS_VOICES_TIMEOUT_SECONDS,
    ) -> None:
        self._env, self._runner, self._launch_dir = env, runner, launch_dir
        self._workspace, self._key_file, self._voices_lock, self._timeout = workspace, key_file, voices_lock, timeout
        self._elevenlabs_timeout = elevenlabs_timeout
        self._preview_store = design_routes.DesignPreviewStore(voices_lock)

    def __getitem__(self, path: str) -> Mapping[str, Handler]:
        if path == "/api/voices":
            return {
                "GET": _get_voices(self._env, self._voices_lock),
                "POST": _post_voices(env=self._env, runner=self._runner, key_file=self._key_file, voices_lock=self._voices_lock, preview_store=self._preview_store),
            }
        if path == "/api/voices/design":
            return {
                "POST": design_routes.post_voice_design(env=self._env, runner=self._runner, launch_dir=self._launch_dir, workspace=self._workspace, key_file=self._key_file, preview_store=self._preview_store, timeout=self._timeout, elevenlabs_timeout=self._elevenlabs_timeout),
                "DELETE": _delete_voice(slug="design", env=self._env, runner=self._runner, key_file=self._key_file, voices_lock=self._voices_lock),
            }
        if path == "/api/voices/design/save-remote":
            return {
                "POST": elevenlabs_routes.post_save_remote(env=self._env, runner=self._runner, launch_dir=self._launch_dir, workspace=self._workspace, key_file=self._key_file, voices_lock=self._voices_lock, preview_store=self._preview_store, timeout=self._elevenlabs_timeout),
            }
        if found := _PREVIEW_WAV_RE.fullmatch(path):
            return {"GET": design_routes.get_design_preview_wav(launch_dir=self._launch_dir, preview_id=found.group("id"), key_file=self._key_file, preview_store=self._preview_store)}
        if found := _VOICE_AUDIO_RE.fullmatch(path):
            return {"GET": _get_voice_audio(slug=found.group("slug"), env=self._env, key_file=self._key_file, voices_lock=self._voices_lock)}
        if found := _VOICE_EL_UPLOAD_RE.fullmatch(path):
            return {"POST": elevenlabs_routes.post_elevenlabs_upload(slug=found.group("slug"), env=self._env, runner=self._runner, launch_dir=self._launch_dir, workspace=self._workspace, key_file=self._key_file, voices_lock=self._voices_lock, preview_store=self._preview_store, timeout=self._elevenlabs_timeout)}
        if found := _VOICE_EL_UNLINK_RE.fullmatch(path):
            return {"POST": elevenlabs_routes.post_elevenlabs_unlink(slug=found.group("slug"), env=self._env, runner=self._runner, launch_dir=self._launch_dir, workspace=self._workspace, key_file=self._key_file, voices_lock=self._voices_lock, preview_store=self._preview_store, timeout=self._elevenlabs_timeout)}
        if found := _VOICE_DELETE_RE.fullmatch(path):
            return {"POST": elevenlabs_routes.post_voice_delete_remote(slug=found.group("slug"), env=self._env, runner=self._runner, launch_dir=self._launch_dir, workspace=self._workspace, key_file=self._key_file, voices_lock=self._voices_lock, preview_store=self._preview_store, timeout=self._elevenlabs_timeout)}
        if found := _VOICE_ITEM_RE.fullmatch(path):
            return {"DELETE": _delete_voice(slug=found.group("slug"), env=self._env, runner=self._runner, key_file=self._key_file, voices_lock=self._voices_lock)}
        raise KeyError(path)

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0


def register_voice_routes(
    *, env: Mapping[str, str], runner: JobRunner, launch_dir: Path, workspace: Path,
    key_file: Path | None = None, voices_lock: threading.Lock | None = None, timeout: float = 120.0,
    elevenlabs_timeout: float = design_routes.ELEVENLABS_VOICES_TIMEOUT_SECONDS,
) -> VoiceRoutes:
    return VoiceRoutes(
        env=env, runner=runner, launch_dir=launch_dir, workspace=workspace,
        key_file=key_file, voices_lock=voices_lock if voices_lock is not None else threading.Lock(),
        timeout=timeout, elevenlabs_timeout=elevenlabs_timeout,
    )
