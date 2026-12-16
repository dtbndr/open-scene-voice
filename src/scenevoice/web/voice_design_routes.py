"""VoiceDesign preview registry, CLI runner, and digest-bound preview streaming."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from scenevoice.voices import VoiceAudioError, read_wav_file_bytes

from .audition_routes import _run_child_bounded
from .busy_message import busy_message
from .drain_pipes import drain_pipes
from .error_envelope import error_envelope
from .job_runner import JobRunner
from .json_response import json_response
from .progress_vocabulary import MESSAGE_LIMIT
from .regular_file import regular_file
from .request import Request
from .response import Response
from .route_table import Handler
from .scrub_text import scrub_text
from .serve_audio import _serve as serve_wav_file

PREVIEW_ID_RE = re.compile(r"[0-9a-f]{32}", re.ASCII)
PREVIEW_NOT_FOUND = "Preview not found or expired."
_SHA256_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
_ALLOWED_KEYS = frozenset({"prompt", "text", "model"})
_FAIL_PREFIX = "scenevoice voices: FAIL "
_PIPE_GRACE = 30.0
_BAD_REQUEST = "Send a valid voice design request."
_CLI_FAILED = "SceneVoice could not finish designing the voice."


@dataclass(frozen=True)
class DesignPreview:
    """Server-held record for the active VoiceDesign preview WAV."""

    id: str
    path: Path
    sha256: str
    duration_s: float
    prompt: str
    text: str


class DesignPreviewStore:
    """Single-slot preview registry synchronized by the shared `voices_lock`."""

    def __init__(self, voices_lock: threading.Lock) -> None:
        self._lock = voices_lock
        self._current: DesignPreview | None = None

    def get_locked(self, preview_id: str) -> DesignPreview | None:
        return self._current if self._current is not None and self._current.id == preview_id else None

    def get(self, preview_id: str) -> DesignPreview | None:
        with self._lock:
            return self.get_locked(preview_id)

    def clear_locked(self, preview_id: str) -> None:
        if self._current is not None and self._current.id == preview_id:
            self._current = None

    def replace(self, entry: DesignPreview, design_dir: Path) -> None:
        with self._lock:
            try:
                for item in design_dir.iterdir():
                    if item.name != entry.path.name and item.name.endswith(".wav"):
                        unlink_quiet(item)
            except OSError:
                pass
            self._current = entry


def unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _ensure_design_dir(launch_dir: Path) -> Path:
    design_dir = launch_dir / "voice-design"
    design_dir.mkdir(mode=0o700, exist_ok=True)
    if os.name != "nt":
        os.chmod(design_dir, 0o700)
    return design_dir


def _opt_printable(value: object) -> tuple[bool, str | None]:
    if value is None:
        return True, None
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        return False, None
    return True, value.strip()


def _parse_design_request(body: object) -> tuple[str, str | None, str | None] | None:
    if not isinstance(body, dict) or "prompt" not in body or not set(body) <= _ALLOWED_KEYS:
        return None
    prompt = body["prompt"]
    if not isinstance(prompt, str) or not prompt.strip() or not prompt.isprintable():
        return None
    ok_text, text = _opt_printable(body.get("text"))
    ok_model, model = _opt_printable(body.get("model"))
    if not ok_text or not ok_model:
        return None
    return prompt.strip(), text, model


def _build_design_argv(prompt: str, text: str | None, model: str | None, target: Path) -> list[str]:
    argv = ["voices", "design", f"--prompt={prompt}"]
    if text is not None:
        argv.append(f"--text={text}")
    if model is not None:
        argv.append(f"--model={model}")
    argv.append(f"--out={os.path.abspath(target)}")
    return argv


def _parse_preview_stdout(data: bytes) -> tuple[float, str, str, str] | None:
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    path_val, duration_raw = payload.get("path"), payload.get("duration_s")
    sha256, transcript, design_prompt = payload.get("sha256"), payload.get("transcript"), payload.get("design_prompt")
    if not isinstance(path_val, str) or not path_val:
        return None
    if isinstance(duration_raw, bool) or not isinstance(duration_raw, (int, float)):
        return None
    duration_s = float(duration_raw)
    if not math.isfinite(duration_s) or duration_s <= 0:
        return None
    if not isinstance(sha256, str) or _SHA256_RE.fullmatch(sha256) is None:
        return None
    if not isinstance(transcript, str) or not isinstance(design_prompt, str):
        return None
    return duration_s, sha256, transcript, design_prompt


def _extract_cli_fail(
    stderr_lines: list[str], *, launch_dir: Path, workspace: Path, key_file: Path | None
) -> str | None:
    for line in reversed(stderr_lines):
        if line.startswith(_FAIL_PREFIX):
            scrubbed = scrub_text(
                line[len(_FAIL_PREFIX) :].strip(),
                project_dir=None,
                project_id=None,
                launch_dir=launch_dir,
                workspace=workspace,
                key_file=key_file,
            )[:MESSAGE_LIMIT].strip()
            if scrubbed:
                return scrubbed
    return None


def post_voice_design(
    *,
    runner: JobRunner,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
    preview_store: DesignPreviewStore,
    timeout: float = 120.0,
) -> Handler:
    def handle(request: Request) -> Response:
        parsed = _parse_design_request(request.json_body)
        if parsed is None:
            return error_envelope("bad_request", _BAD_REQUEST)
        prompt, text, model = parsed

        with runner.exclusive_operation("voice_design") as admitted:
            if admitted is None:
                return error_envelope("busy", busy_message(runner.busy_reason()))
            try:
                design_dir = _ensure_design_dir(launch_dir)
            except OSError:
                return error_envelope("cli_failed", _CLI_FAILED)

            preview_id = uuid.uuid4().hex
            target = design_dir / f"{preview_id}.wav"
            try:
                child = runner.spawn_audition(_build_design_argv(prompt, text, model, target), stdin_pipe=False)
            except OSError:
                return error_envelope("cli_failed", _CLI_FAILED)
            if child is None:
                return error_envelope("busy", busy_message("stopping"))

            stderr_lines: list[str] = []
            drain = drain_pipes(child.proc.stdout, child.proc.stderr, stderr_lines.append)  # type: ignore[arg-type]
            captured, drain_timed_out = None, False
            try:
                code, timed_out = _run_child_bounded(runner, child, timeout)
            finally:
                try:
                    captured = drain.join(_PIPE_GRACE)
                except TimeoutError:
                    drain_timed_out = True
                runner.end_audition_run()

            if timed_out or drain_timed_out or captured is None:
                unlink_quiet(target)
                return error_envelope("cli_failed", _CLI_FAILED)

            if code != 0:
                unlink_quiet(target)
                fail_msg = _extract_cli_fail(
                    stderr_lines, launch_dir=launch_dir, workspace=workspace, key_file=key_file
                )
                if fail_msg is not None:
                    return json_response(200, {"ok": False, "failure": {"message": fail_msg}})
                return error_envelope("cli_failed", _CLI_FAILED)

            parsed_out = _parse_preview_stdout(captured.data)
            verified_path = regular_file(launch_dir, "voice-design", f"{preview_id}.wav", key_file=key_file)
            if parsed_out is None or verified_path is None:
                unlink_quiet(target)
                return error_envelope("cli_failed", _CLI_FAILED)
            duration_s, sha256, transcript, design_prompt = parsed_out
            try:
                raw = read_wav_file_bytes(verified_path, label="preview WAV")
            except VoiceAudioError:
                unlink_quiet(target)
                return error_envelope("cli_failed", _CLI_FAILED)
            if hashlib.sha256(raw).hexdigest() != sha256:
                unlink_quiet(target)
                return error_envelope("cli_failed", _CLI_FAILED)

            entry = DesignPreview(preview_id, verified_path, sha256, duration_s, design_prompt, transcript)
            preview_store.replace(entry, design_dir)
            return json_response(
                200,
                {
                    "ok": True,
                    "id": preview_id,
                    "audio_url": f"/api/voices/design/previews/{preview_id}.wav",
                    "duration_s": duration_s,
                    "sha256": sha256,
                    "transcript": transcript,
                    "design_prompt": design_prompt,
                },
            )

    return handle


def get_design_preview_wav(
    *, launch_dir: Path, preview_id: str, key_file: Path | None, preview_store: DesignPreviewStore
) -> Handler:
    def handle(request: Request) -> Response:
        if PREVIEW_ID_RE.fullmatch(preview_id) is None:
            return error_envelope("not_found", PREVIEW_NOT_FOUND)
        entry = preview_store.get(preview_id)
        if entry is None:
            return error_envelope("not_found", PREVIEW_NOT_FOUND)
        path = regular_file(launch_dir, "voice-design", f"{preview_id}.wav", key_file=key_file)
        if path is None:
            return error_envelope("not_found", PREVIEW_NOT_FOUND)
        return serve_wav_file(path, request.header("range"), key_file, entry.sha256)

    return handle
