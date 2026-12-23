import os
import re
import threading
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from scenevoice.markup import (
    MarkupError,
    SpokenSegment,
    compile_segments,
    parse_markup,
    supports_native_pauses,
)

from .busy_message import busy_message
from .drain_pipes import drain_pipes
from .error_envelope import error_envelope
from .failure_from_events import failure_from_events
from .job_runner import JobRunner
from .json_response import json_response
from .parse_event_line import parse_event_line
from .progress_vocabulary import MESSAGE_LIMIT
from .regular_file import regular_file
from .request import Request
from .response import Response
from .route_table import Handler
from .running_child import RunningChild
from .scrub_text import scrub_text
from .serve_audio import NOT_FOUND as AUDIO_NOT_FOUND
from .serve_audio import _serve as serve_wav_file
from .stop_process_group import stop_process_group
from .valid_text import valid_text
from .wav_seconds import wav_seconds

AUDITION_MAX_CHARS = 1000  # mirrors scenevoice.synth.SPEAK_MAX_CHARS; pinned by drift test
_AUDITION_WAV = re.compile(r"/api/audition/(?P<id>[^/]+)\.wav")
_AUDITION_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)
_REQUIRED_KEYS = frozenset({"text", "model", "voice", "confirm"})
_ALLOWED_KEYS = frozenset({"text", "model", "voice", "confirm", "instruction"})
_CONFIRM_KEYS = frozenset({"characters", "model"})
_CHECK_KEYS = frozenset({"text", "model"})
_PIPE_GRACE = 30.0
_BAD_REQUEST = "Send a valid audition request."
_CHANGED = "The audition text or model changed before it started. Try again."
_CLI_FAILED = "SceneVoice could not finish the audition."


@dataclass(frozen=True)
class _AuditionRequest:
    text: str
    model: str
    voice: str
    instruction: str | None
    confirm_characters: int
    confirm_model: str


def _parse_audition_request(body: object) -> _AuditionRequest | None:
    if not isinstance(body, dict):
        return None
    keys = set(body)
    if not _REQUIRED_KEYS <= keys or not keys <= _ALLOWED_KEYS:
        return None
    text, model, voice = body["text"], body["model"], body["voice"]
    if not valid_text(text) or not isinstance(text, str) or not text.strip() or len(text) > AUDITION_MAX_CHARS:
        return None
    if not valid_text(model) or not isinstance(model, str) or not valid_text(voice) or not isinstance(voice, str):
        return None
    instruction: str | None = None
    if "instruction" in body:
        raw = body["instruction"]
        if not valid_text(raw) or not isinstance(raw, str) or not raw.strip():
            return None
        instruction = raw
    confirm = body["confirm"]
    if not isinstance(confirm, dict) or set(confirm) != _CONFIRM_KEYS:
        return None
    confirm_chars, confirm_model = confirm["characters"], confirm["model"]
    if type(confirm_chars) is not int or confirm_chars < 0:
        return None
    if not valid_text(confirm_model) or not isinstance(confirm_model, str):
        return None
    return _AuditionRequest(text, model, voice, instruction, confirm_chars, confirm_model)


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _ensure_audition_dir(launch_dir: Path) -> Path:
    audition_dir = launch_dir / "audition"
    audition_dir.mkdir(mode=0o700, exist_ok=True)
    if os.name != "nt":
        os.chmod(audition_dir, 0o700)
    return audition_dir


def _build_speak_argv(parsed: _AuditionRequest, target: Path) -> list[str]:
    argv = ["speak", f"--model={parsed.model}", f"--voice={parsed.voice}", "--out", os.path.abspath(target)]
    if parsed.instruction is not None:
        argv.append(f"--instruction={parsed.instruction}")
    return [*argv, "--progress", "json"]


def _write_stdin(child: RunningChild, text: str) -> None:
    stdin = child.proc.stdin
    if stdin is None:
        return
    try:
        stdin.write(text.encode("utf-8"))
        stdin.flush()
    except (BrokenPipeError, OSError):
        pass
    finally:
        try:
            stdin.close()
        except OSError:
            pass


def _run_child_bounded(runner: JobRunner, child: RunningChild, timeout: float) -> tuple[int, bool]:
    timed_out = threading.Event()
    stopper_lock = threading.Lock()
    stoppers: list[threading.Thread] = []

    def on_timeout() -> None:
        timed_out.set()
        stopper = threading.Thread(target=stop_process_group, args=(child, runner.kill_delay), daemon=True)
        with stopper_lock:
            stoppers.append(stopper)
        stopper.start()

    timer = threading.Timer(timeout, on_timeout)
    timer.daemon = True
    timer.start()
    try:
        code = child.wait()
    finally:
        timer.cancel()
        if timer.is_alive():
            timer.join()
        with stopper_lock:
            active_stoppers = list(stoppers)
        for stopper in active_stoppers:
            stopper.join()
    return code, timed_out.is_set()


def _post_audition(
    runner: JobRunner, launch_dir: Path, workspace: Path, key_file: Path | None, timeout: float
) -> Handler:
    def handle(request: Request) -> Response:
        parsed = _parse_audition_request(request.json_body)
        if parsed is None:
            return error_envelope("bad_request", _BAD_REQUEST)
        if parsed.confirm_characters != len(parsed.text) or parsed.confirm_model != parsed.model:
            return error_envelope("changed", _CHANGED)

        admission = runner.admit_audition()
        if admission is None:
            return error_envelope("busy", busy_message(runner.busy_reason()))

        try:
            try:
                audition_dir = _ensure_audition_dir(launch_dir)
            except OSError:
                return error_envelope("cli_failed", _CLI_FAILED)

            clip_id = uuid.uuid4().hex
            target = audition_dir / f"{clip_id}.wav"
            try:
                child = runner.spawn_audition(_build_speak_argv(parsed, target), stdin_pipe=True)
            except OSError:
                return error_envelope("cli_failed", _CLI_FAILED)
            if child is None:
                return error_envelope("busy", busy_message("stopping"))

            events: list[dict[str, object]] = []

            def on_line(line: str) -> None:
                event = parse_event_line(line)
                if event is None:
                    return
                try:
                    event["message"] = scrub_text(
                        str(event["message"]),
                        project_dir=None,
                        project_id=None,
                        launch_dir=launch_dir,
                        workspace=workspace,
                        key_file=key_file,
                    )[:MESSAGE_LIMIT]
                except Exception:
                    return
                events.append(event)

            drain = drain_pipes(child.proc.stdout, child.proc.stderr, on_line)  # type: ignore[arg-type]
            _write_stdin(child, parsed.text)
            try:
                code, timed_out = _run_child_bounded(runner, child, timeout)
            finally:
                try:
                    drain.join(_PIPE_GRACE)
                except TimeoutError:
                    pass
                runner.end_audition_run()

            if timed_out:
                _unlink_quiet(target)
                return error_envelope("cli_failed", _CLI_FAILED)

            if code != 0:
                _unlink_quiet(target)
                if not any(event.get("type") == "fail" for event in events):
                    return error_envelope("cli_failed", _CLI_FAILED)
                raw = failure_from_events(events, outcome="failed", message=None)
                assert raw is not None
                failure = {"kind": raw["kind"], "message": raw["message"], "status": raw["status"]}
                return json_response(200, {"ok": False, "failure": failure})

            duration = wav_seconds(target, key_file)
            if duration is None:
                _unlink_quiet(target)
                return error_envelope("cli_failed", _CLI_FAILED)

            for entry in audition_dir.iterdir():
                if entry.name != target.name and entry.name.endswith(".wav"):
                    _unlink_quiet(entry)

            return json_response(
                200,
                {"ok": True, "id": clip_id, "audio_url": f"/api/audition/{clip_id}.wav", "duration_s": duration},
            )
        finally:
            runner.release_audition(admission)

    return handle


def _parse_audition_check_request(body: object) -> tuple[str, str] | None:
    if not isinstance(body, dict) or set(body) != _CHECK_KEYS:
        return None
    text, model = body["text"], body["model"]
    if not valid_text(text) or not isinstance(text, str) or not text.strip() or len(text) > AUDITION_MAX_CHARS:
        return None
    if not valid_text(model) or not isinstance(model, str):
        return None
    return text, model


def _post_audition_check() -> Handler:
    def handle(request: Request) -> Response:
        checked = _parse_audition_check_request(request.json_body)
        if checked is None:
            return error_envelope("bad_request", _BAD_REQUEST)
        text, model = checked
        parsed = parse_markup(text)
        if isinstance(parsed, MarkupError):
            return json_response(200, {"ok": False, "message": parsed.message})
        compiled = compile_segments(parsed, model)
        pause_requests = (
            1
            if supports_native_pauses(model)
            else sum(1 for seg in compiled.segments if isinstance(seg, SpokenSegment) and seg.text.strip())
        )
        return json_response(
            200,
            {
                "ok": True,
                "unsupported_tags": list(compiled.unsupported_tags),
                "pause_requests": pause_requests,
            },
        )

    return handle


def _get_audition_wav(launch_dir: Path, audition_id: str, key_file: Path | None) -> Handler:
    def handle(request: Request) -> Response:
        if _AUDITION_ID.fullmatch(audition_id) is None:  # refused before any filesystem call
            return error_envelope("not_found", AUDIO_NOT_FOUND)
        path = regular_file(launch_dir, "audition", f"{audition_id}.wav", key_file=key_file)
        if path is None:
            return error_envelope("not_found", AUDIO_NOT_FOUND)
        return serve_wav_file(path, request.header("range"), key_file, None)

    return handle


class AuditionRoutes(Mapping[str, Mapping[str, Handler]]):
    """Route table for `/api/audition`, `/api/audition/check`, and `/api/audition/{id}.wav`."""

    def __init__(
        self,
        *,
        runner: JobRunner,
        launch_dir: Path,
        workspace: Path,
        key_file: Path | None,
        timeout: float = 120.0,
    ) -> None:
        self._runner = runner
        self._launch_dir = launch_dir
        self._workspace = workspace
        self._key_file = key_file
        self._timeout = timeout

    def __getitem__(self, path: str) -> Mapping[str, Handler]:
        if path == "/api/audition":
            return {"POST": _post_audition(self._runner, self._launch_dir, self._workspace, self._key_file, self._timeout)}
        if path == "/api/audition/check":
            return {"POST": _post_audition_check()}
        found = _AUDITION_WAV.fullmatch(path)
        if found:
            return {"GET": _get_audition_wav(self._launch_dir, found.group("id"), self._key_file)}
        raise KeyError(path)

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0


def register_audition_routes(
    *,
    runner: JobRunner,
    launch_dir: Path,
    workspace: Path,
    key_file: Path | None = None,
    timeout: float = 120.0,
) -> AuditionRoutes:
    return AuditionRoutes(
        runner=runner, launch_dir=launch_dir, workspace=workspace, key_file=key_file, timeout=timeout
    )
