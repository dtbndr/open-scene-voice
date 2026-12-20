"""VoiceDesign multi-preview batch registry, CLI runners (`local-http` and `elevenlabs`), and digest-bound streaming."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import stat
import threading
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from scenevoice import voices
from scenevoice.voices import VoiceAudioError, read_wav_file_bytes

from .audition_routes import _run_child_bounded
from .busy_message import busy_message
from .drain_pipes import drain_pipes
from .error_envelope import error_envelope
from .job_runner import JobRunner
from .json_response import json_response
from .key_file_overlap import key_file_overlap
from .known_kind import known_kind
from .parse_event_line import parse_event_line
from .plain_int import plain_int
from .progress_vocabulary import FIXED_FAILURE, MESSAGE_LIMIT
from .regular_file import regular_file
from .request import Request
from .response import Response
from .route_table import Handler
from .scrub_text import scrub_text
from .serve_audio import _serve as serve_wav_file

PREVIEW_ID_RE = re.compile(r"[0-9a-f]{32}", re.ASCII)
PREVIEW_NOT_FOUND = "Preview not found or expired."
# Mirrored from scenevoice.synth.elevenlabs_voices (pinned by drift test; web routes never import synth).
ELEVENLABS_PROMPT_MIN_CHARS = 20
ELEVENLABS_PROMPT_MAX_CHARS = 1000
ELEVENLABS_TEXT_MIN_CHARS = 100
ELEVENLABS_TEXT_MAX_CHARS = 1000
ELEVENLABS_VOICES_TIMEOUT_SECONDS = 180.0
PARTIAL_SUCCESS_PREFIXES = ("created ElevenLabs voice ", "deleted ElevenLabs voice ")

_SHA256_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
_LOCAL_ALLOWED_KEYS = frozenset({"provider", "prompt", "text", "model"})
_EL_ALLOWED_KEYS = frozenset({"provider", "prompt", "text", "model", "confirm"})
_EL_CONFIRM_KEYS = frozenset({"provider", "prompt", "text", "model"})
_FAIL_PREFIX = "scenevoice voices: FAIL "
_PIPE_GRACE = 30.0
_BAD_REQUEST = "Send a valid voice design request."
_CHANGED = "The voice design request changed before it started. Try again."
_CLI_FAILED = "SceneVoice could not finish designing the voice."


@dataclass(frozen=True)
class DesignPreviewItem:
    """One server-held preview WAV inside a `DesignPreviewBatch`."""

    id: str
    index: int
    path: Path
    sha256: str
    duration_s: float


@dataclass(frozen=True)
class DesignPreviewBatch:
    """Server-held multi-preview batch living under `<launch_dir>/voice-design/<batch-id>/`."""

    batch_id: str
    batch_dir: Path
    provider: str
    prompt: str
    text: str
    items: tuple[DesignPreviewItem, ...]

    def item_by_id(self, preview_id: str) -> DesignPreviewItem | None:
        for item in self.items:
            if item.id == preview_id:
                return item
        return None


class DesignPreviewStore:
    """Single-slot preview batch registry and in-flight mutation tracker synchronized by `voices_lock`."""

    def __init__(self, voices_lock: threading.Lock) -> None:
        self._lock = voices_lock
        self._current: DesignPreviewBatch | None = None
        self.in_flight_slug: str | None = None
        self.in_flight_save_remote: bool = False

    def get_locked(self, preview_id: str) -> tuple[DesignPreviewBatch, DesignPreviewItem] | None:
        if self._current is None:
            return None
        item = self._current.item_by_id(preview_id)
        return (self._current, item) if item is not None else None

    def get(self, preview_id: str) -> tuple[DesignPreviewBatch, DesignPreviewItem] | None:
        with self._lock:
            return self.get_locked(preview_id)

    def clear_batch_locked(self, batch_id: str) -> None:
        if self._current is not None and self._current.batch_id == batch_id:
            self._current = None

    def replace(self, batch: DesignPreviewBatch, design_dir: Path) -> None:
        with self._lock:
            try:
                for entry in design_dir.iterdir():
                    if entry.name != batch.batch_id:
                        rmtree_quiet(entry)
            except OSError:
                pass
            self._current = batch


def unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def rmtree_quiet(path: Path) -> None:
    try:
        st = os.lstat(path)
    except OSError:
        return
    if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
        shutil.rmtree(path, ignore_errors=True)
    else:
        unlink_quiet(path)


def voices_dir_overlaps_key_file(env: Mapping[str, str], key_file: Path | None) -> bool:
    if key_file is None:
        return False
    root = voices.voices_dir(env)
    roots, keys = {root}, {key_file}
    for path, bucket in ((root, roots), (key_file, keys)):
        try:
            bucket.add(path.resolve())
        except OSError:
            pass
    return any(key_file_overlap(r, k) for r in roots for k in keys)


def opt_printable(value: object) -> tuple[bool, str | None]:
    if value is None:
        return True, None
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        return False, None
    return True, value.strip()


def scrub_voice_text(
    text: str,
    *,
    voices_root: Path,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
) -> str:
    """Scrub `key_file`, `voices_root`, `launch_dir`, and `workspace` longest-first."""
    ordered = sorted((voices_root, launch_dir, workspace), key=lambda p: len(str(p)), reverse=True)
    step1 = scrub_text(
        text,
        project_dir=None,
        project_id=None,
        launch_dir=ordered[0],
        workspace=ordered[1],
        key_file=key_file,
    )
    return scrub_text(
        step1,
        project_dir=None,
        project_id=None,
        launch_dir=ordered[2],
        workspace=ordered[2],
        key_file=key_file,
    )


def extract_voices_failure(events: Sequence[Mapping[str, object]]) -> dict[str, object] | None:
    """Project the last `fail` event into `{kind, message, status}`, or None if no `fail` event exists."""
    last = next((ev for ev in reversed(events) if ev.get("type") == "fail"), None)
    if last is None:
        return None
    kind = known_kind(last.get("kind"))
    status = plain_int(last.get("status"))
    raw_msg = last.get("message")
    msg = raw_msg.strip() if isinstance(raw_msg, str) else ""
    forward = False
    if msg:
        if kind == "invalid_input":
            forward = True
        elif kind == "other" and any(msg.startswith(prefix) for prefix in PARTIAL_SUCCESS_PREFIXES):
            forward = True
    return {"kind": kind, "message": msg if forward else FIXED_FAILURE, "status": status}


def run_voices_cli_json(
    *,
    runner: JobRunner,
    argv: list[str],
    timeout: float,
    env: Mapping[str, str],
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
) -> tuple[int, bool, bytes | None, list[dict[str, object]]] | Response:
    """Spawn a voices CLI subprocess under an already-held exclusive slot and collect stdout + parsed JSON events."""
    try:
        child = runner.spawn_audition(argv, stdin_pipe=False)
    except OSError:
        return error_envelope("cli_failed", _CLI_FAILED)
    if child is None:
        return error_envelope("busy", busy_message("stopping"))

    voices_root = voices.voices_dir(env)
    events: list[dict[str, object]] = []

    def on_line(line: str) -> None:
        event = parse_event_line(line)
        if event is None:
            return
        try:
            event["message"] = scrub_voice_text(
                str(event["message"]),
                voices_root=voices_root,
                launch_dir=launch_dir,
                workspace=workspace,
                key_file=key_file,
            )[:MESSAGE_LIMIT]
        except Exception:
            return
        events.append(event)

    drain = drain_pipes(child.proc.stdout, child.proc.stderr, on_line)  # type: ignore[arg-type]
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
        return (code, True, None, events)
    return (code, False, captured.data, events)


def _ensure_design_dir(launch_dir: Path) -> Path:
    design_dir = launch_dir / "voice-design"
    design_dir.mkdir(mode=0o700, exist_ok=True)
    if os.name != "nt":
        os.chmod(design_dir, 0o700)
    return design_dir


def _create_batch_dir(design_dir: Path) -> tuple[str, Path]:
    batch_id = uuid.uuid4().hex
    batch_dir = design_dir / batch_id
    batch_dir.mkdir(mode=0o700, exist_ok=False)
    if os.name != "nt":
        os.chmod(batch_dir, 0o700)
    return batch_id, batch_dir


@dataclass(frozen=True)
class _ParsedDesignRequest:
    provider: str
    prompt: str
    text: str | None
    model: str | None
    confirm_provider: str | None = None
    confirm_prompt: str | None = None
    confirm_text: str | None = None
    confirm_model: str | None = None


def _parse_design_request(body: object) -> _ParsedDesignRequest | Response:
    if not isinstance(body, dict) or "prompt" not in body:
        return error_envelope("bad_request", _BAD_REQUEST)
    provider = body.get("provider", "local-http")
    if not isinstance(provider, str) or provider not in ("local-http", "elevenlabs"):
        return error_envelope("bad_request", _BAD_REQUEST)

    prompt_raw = body["prompt"]
    if not isinstance(prompt_raw, str) or not prompt_raw.strip() or not prompt_raw.isprintable():
        return error_envelope("bad_request", _BAD_REQUEST)
    prompt = prompt_raw.strip()

    ok_text, text = opt_printable(body.get("text"))
    ok_model, model = opt_printable(body.get("model"))
    if not ok_text or not ok_model:
        return error_envelope("bad_request", _BAD_REQUEST)

    if provider == "local-http":
        if not set(body) <= _LOCAL_ALLOWED_KEYS:
            return error_envelope("bad_request", _BAD_REQUEST)
        return _ParsedDesignRequest("local-http", prompt, text, model)

    if not set(body) <= _EL_ALLOWED_KEYS or "confirm" not in body:
        return error_envelope("bad_request", _BAD_REQUEST)
    if len(prompt) < ELEVENLABS_PROMPT_MIN_CHARS or len(prompt) > ELEVENLABS_PROMPT_MAX_CHARS:
        return error_envelope("bad_request", _BAD_REQUEST)
    if text is not None and (len(text) < ELEVENLABS_TEXT_MIN_CHARS or len(text) > ELEVENLABS_TEXT_MAX_CHARS):
        return error_envelope("bad_request", _BAD_REQUEST)

    confirm = body["confirm"]
    if not isinstance(confirm, dict) or set(confirm) != _EL_CONFIRM_KEYS:
        return error_envelope("bad_request", _BAD_REQUEST)
    c_provider, c_prompt, c_text, c_model = (
        confirm["provider"],
        confirm["prompt"],
        confirm["text"],
        confirm["model"],
    )
    if not isinstance(c_provider, str) or not isinstance(c_prompt, str):
        return error_envelope("bad_request", _BAD_REQUEST)
    if c_text is not None and not isinstance(c_text, str):
        return error_envelope("bad_request", _BAD_REQUEST)
    if c_model is not None and not isinstance(c_model, str):
        return error_envelope("bad_request", _BAD_REQUEST)
    return _ParsedDesignRequest(
        "elevenlabs", prompt, text, model, c_provider, c_prompt, c_text, c_model
    )


def _build_local_design_argv(prompt: str, text: str | None, model: str | None, target: Path) -> list[str]:
    argv = ["voices", "design", f"--prompt={prompt}"]
    if text is not None:
        argv.append(f"--text={text}")
    if model is not None:
        argv.append(f"--model={model}")
    argv.append(f"--out={os.path.abspath(target)}")
    return argv


def _build_elevenlabs_design_argv(prompt: str, text: str | None, model: str | None, batch_dir: Path) -> list[str]:
    argv = ["voices", "design", "--provider", "elevenlabs", f"--prompt={prompt}"]
    if text is not None:
        argv.append(f"--text={text}")
    if model is not None:
        argv.append(f"--model={model}")
    argv.extend([f"--out-dir={os.path.abspath(batch_dir)}", "--progress", "json"])
    return argv


def _parse_local_preview_stdout(data: bytes) -> tuple[float, str, str, str] | None:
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


def _parse_elevenlabs_preview_stdout(
    data: bytes,
) -> tuple[str, str, list[tuple[int, str, float, str]]] | None:
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("provider") != "elevenlabs":
        return None
    transcript, design_prompt = payload.get("transcript"), payload.get("design_prompt")
    raw_previews = payload.get("previews")
    if not isinstance(transcript, str) or not isinstance(design_prompt, str):
        return None
    if not isinstance(raw_previews, list) or not raw_previews:
        return None
    parsed: list[tuple[int, str, float, str]] = []
    for expected_idx, item in enumerate(raw_previews, start=1):
        if not isinstance(item, dict):
            return None
        idx = plain_int(item.get("index"))
        fname = item.get("file")
        duration_raw = item.get("duration_s")
        sha256 = item.get("sha256")
        if idx != expected_idx:
            return None
        if (
            not isinstance(fname, str)
            or not fname
            or "/" in fname
            or "\\" in fname
            or fname in (".", "..")
            or Path(fname).name != fname
        ):
            return None
        if isinstance(duration_raw, bool) or not isinstance(duration_raw, (int, float)):
            return None
        duration_s = float(duration_raw)
        if not math.isfinite(duration_s) or duration_s <= 0:
            return None
        if not isinstance(sha256, str) or _SHA256_RE.fullmatch(sha256) is None:
            return None
        parsed.append((idx, fname, duration_s, sha256))
    return transcript, design_prompt, parsed


def _extract_cli_fail(
    stderr_lines: list[str], *, voices_root: Path, launch_dir: Path, workspace: Path, key_file: Path | None
) -> str | None:
    for line in reversed(stderr_lines):
        if line.startswith(_FAIL_PREFIX):
            scrubbed = scrub_voice_text(
                line[len(_FAIL_PREFIX) :].strip(),
                voices_root=voices_root,
                launch_dir=launch_dir,
                workspace=workspace,
                key_file=key_file,
            )[:MESSAGE_LIMIT].strip()
            if scrubbed:
                return scrubbed
    return None


def _handle_local_design(
    parsed: _ParsedDesignRequest,
    *,
    env: Mapping[str, str],
    runner: JobRunner,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
    preview_store: DesignPreviewStore,
    timeout: float,
) -> Response:
    with runner.exclusive_operation("voice_design") as admitted:
        if admitted is None:
            return error_envelope("busy", busy_message(runner.busy_reason()))
        try:
            design_dir = _ensure_design_dir(launch_dir)
            batch_id, batch_dir = _create_batch_dir(design_dir)
        except OSError:
            return error_envelope("cli_failed", _CLI_FAILED)

        preview_id = uuid.uuid4().hex
        target = batch_dir / f"{preview_id}.wav"
        try:
            child = runner.spawn_audition(_build_local_design_argv(parsed.prompt, parsed.text, parsed.model, target), stdin_pipe=False)
        except OSError:
            rmtree_quiet(batch_dir)
            return error_envelope("cli_failed", _CLI_FAILED)
        if child is None:
            rmtree_quiet(batch_dir)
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
            rmtree_quiet(batch_dir)
            return error_envelope("cli_failed", _CLI_FAILED)

        if code != 0:
            rmtree_quiet(batch_dir)
            fail_msg = _extract_cli_fail(
                stderr_lines,
                voices_root=voices.voices_dir(env),
                launch_dir=launch_dir,
                workspace=workspace,
                key_file=key_file,
            )
            if fail_msg is not None:
                return json_response(200, {"ok": False, "failure": {"message": fail_msg}})
            return error_envelope("cli_failed", _CLI_FAILED)

        parsed_out = _parse_local_preview_stdout(captured.data)
        verified_path = regular_file(launch_dir, "voice-design", batch_id, f"{preview_id}.wav", key_file=key_file)
        if parsed_out is None or verified_path is None:
            rmtree_quiet(batch_dir)
            return error_envelope("cli_failed", _CLI_FAILED)
        duration_s, sha256, transcript, design_prompt = parsed_out
        try:
            raw = read_wav_file_bytes(verified_path, label="preview WAV")
        except VoiceAudioError:
            rmtree_quiet(batch_dir)
            return error_envelope("cli_failed", _CLI_FAILED)
        if hashlib.sha256(raw).hexdigest() != sha256:
            rmtree_quiet(batch_dir)
            return error_envelope("cli_failed", _CLI_FAILED)

        item = DesignPreviewItem(preview_id, 1, verified_path, sha256, duration_s)
        batch = DesignPreviewBatch(batch_id, batch_dir, "local-http", design_prompt, transcript, (item,))
        preview_store.replace(batch, design_dir)
        audio_url = f"/api/voices/design/previews/{preview_id}.wav"
        return json_response(
            200,
            {
                "ok": True,
                "provider": "local-http",
                "id": preview_id,
                "audio_url": audio_url,
                "duration_s": duration_s,
                "sha256": sha256,
                "transcript": transcript,
                "design_prompt": design_prompt,
                "previews": [
                    {
                        "id": preview_id,
                        "index": 1,
                        "audio_url": audio_url,
                        "duration_s": duration_s,
                        "sha256": sha256,
                    }
                ],
            },
        )


def _handle_elevenlabs_design(
    parsed: _ParsedDesignRequest,
    *,
    env: Mapping[str, str],
    runner: JobRunner,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
    preview_store: DesignPreviewStore,
    elevenlabs_timeout: float,
) -> Response:
    if (
        parsed.confirm_provider != "elevenlabs"
        or parsed.confirm_prompt != parsed.prompt
        or parsed.confirm_text != parsed.text
        or parsed.confirm_model != parsed.model
    ):
        return error_envelope("changed", _CHANGED)

    with runner.exclusive_operation("voice_design") as admitted:
        if admitted is None:
            return error_envelope("busy", busy_message(runner.busy_reason()))
        try:
            design_dir = _ensure_design_dir(launch_dir)
            batch_id, batch_dir = _create_batch_dir(design_dir)
        except OSError:
            return error_envelope("cli_failed", _CLI_FAILED)

        argv = _build_elevenlabs_design_argv(parsed.prompt, parsed.text, parsed.model, batch_dir)
        result = run_voices_cli_json(
            runner=runner,
            argv=argv,
            timeout=elevenlabs_timeout,
            env=env,
            launch_dir=launch_dir,
            workspace=workspace,
            key_file=key_file,
        )
        if isinstance(result, Response):
            rmtree_quiet(batch_dir)
            return result
        code, timed_out, stdout_data, events = result
        if timed_out or stdout_data is None:
            rmtree_quiet(batch_dir)
            return error_envelope("cli_failed", _CLI_FAILED)

        if code != 0:
            rmtree_quiet(batch_dir)
            failure = extract_voices_failure(events)
            if failure is not None:
                return json_response(200, {"ok": False, "failure": failure})
            return error_envelope("cli_failed", _CLI_FAILED)

        parsed_out = _parse_elevenlabs_preview_stdout(stdout_data)
        manifest_path = regular_file(launch_dir, "voice-design", batch_id, "design.json", key_file=key_file)
        if parsed_out is None or manifest_path is None:
            rmtree_quiet(batch_dir)
            return error_envelope("cli_failed", _CLI_FAILED)

        transcript, design_prompt, raw_items = parsed_out
        items: list[DesignPreviewItem] = []
        for idx, fname, duration_s, sha256 in raw_items:
            verified_path = regular_file(launch_dir, "voice-design", batch_id, fname, key_file=key_file)
            if verified_path is None:
                rmtree_quiet(batch_dir)
                return error_envelope("cli_failed", _CLI_FAILED)
            try:
                raw = read_wav_file_bytes(verified_path, label="preview WAV")
            except VoiceAudioError:
                rmtree_quiet(batch_dir)
                return error_envelope("cli_failed", _CLI_FAILED)
            if hashlib.sha256(raw).hexdigest() != sha256:
                rmtree_quiet(batch_dir)
                return error_envelope("cli_failed", _CLI_FAILED)
            items.append(DesignPreviewItem(uuid.uuid4().hex, idx, verified_path, sha256, duration_s))

        batch = DesignPreviewBatch(batch_id, batch_dir, "elevenlabs", design_prompt, transcript, tuple(items))
        preview_store.replace(batch, design_dir)
        return json_response(
            200,
            {
                "ok": True,
                "provider": "elevenlabs",
                "transcript": transcript,
                "design_prompt": design_prompt,
                "previews": [
                    {
                        "id": item.id,
                        "index": item.index,
                        "audio_url": f"/api/voices/design/previews/{item.id}.wav",
                        "duration_s": item.duration_s,
                        "sha256": item.sha256,
                    }
                    for item in items
                ],
            },
        )


def post_voice_design(
    *,
    env: Mapping[str, str],
    runner: JobRunner,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None,
    preview_store: DesignPreviewStore,
    timeout: float = 120.0,
    elevenlabs_timeout: float = ELEVENLABS_VOICES_TIMEOUT_SECONDS,
) -> Handler:
    def handle(request: Request) -> Response:
        parsed = _parse_design_request(request.json_body)
        if isinstance(parsed, Response):
            return parsed
        if parsed.provider == "local-http":
            return _handle_local_design(
                parsed,
                env=env,
                runner=runner,
                launch_dir=launch_dir,
                workspace=workspace,
                key_file=key_file,
                preview_store=preview_store,
                timeout=timeout,
            )
        return _handle_elevenlabs_design(
            parsed,
            env=env,
            runner=runner,
            launch_dir=launch_dir,
            workspace=workspace,
            key_file=key_file,
            preview_store=preview_store,
            elevenlabs_timeout=elevenlabs_timeout,
        )

    return handle


def get_design_preview_wav(
    *, launch_dir: Path, preview_id: str, key_file: Path | None, preview_store: DesignPreviewStore
) -> Handler:
    def handle(request: Request) -> Response:
        if PREVIEW_ID_RE.fullmatch(preview_id) is None:
            return error_envelope("not_found", PREVIEW_NOT_FOUND)
        found = preview_store.get(preview_id)
        if found is None:
            return error_envelope("not_found", PREVIEW_NOT_FOUND)
        batch, item = found
        path = regular_file(launch_dir, "voice-design", batch.batch_id, item.path.name, key_file=key_file)
        if path is None:
            return error_envelope("not_found", PREVIEW_NOT_FOUND)
        return serve_wav_file(path, request.header("range"), key_file, item.sha256)

    return handle
