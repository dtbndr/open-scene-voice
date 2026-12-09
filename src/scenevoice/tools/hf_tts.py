"""On-demand `scenevoice-hf-tts` companion wrapper: offline discovery, `--check`, and hardened loopback lifecycle."""

from __future__ import annotations

import collections
import contextlib
import json
import queue
import re
import subprocess
import sys
import threading
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Self

from scenevoice.tools.detect import find_command
from scenevoice.tools.hf_cache import find_hf_snapshot
from scenevoice.tools.local_http import (
    LOCAL_HTTP_TIMEOUT,
    LocalHttpError,
    local_http_url_problem,
    synthesize_local_http,
)
from scenevoice.tools.run import run_tool, smoke_folder, tool_env
from scenevoice.tools.settings import HF_TTS_MODEL, resolve_setting, setting_problem

if TYPE_CHECKING:
    from scenevoice.tools.checks import ToolStatus

HF_TTS_COMMAND = "scenevoice-hf-tts"
HF_TTS_STARTUP_TIMEOUT = 180.0
HF_TTS_SHUTDOWN_GRACE = 5.0

_READY_RE = re.compile(r"^READY (http://127\.0\.0\.1:(\d+))$")
_STDERR_MAX_LINES = 50
_STDERR_LINE_BYTES = 1024
_EXCERPT_LIMIT = 200
_CREATE_SUSPENDED = 0x00000004


def _create_kill_on_close_job() -> int:
    from scenevoice.web.spawn_run import _create_kill_on_close_job as _impl

    return _impl()


def _assign_process_to_job(job_handle: int, process_handle: int) -> None:
    from scenevoice.web.spawn_run import _assign_process_to_job as _impl

    _impl(job_handle, process_handle)


def _resume_process_threads(pid: int) -> None:
    from scenevoice.web.spawn_run import _resume_process_threads as _impl

    _impl(pid)


def _terminate_job(job_handle: int) -> bool:
    from scenevoice.web.running_child import _terminate_job as _impl

    return _impl(job_handle)


def _close_handle(handle: int) -> None:
    from scenevoice.web.running_child import _close_handle as _impl

    _impl(handle)


@dataclass(frozen=True)
class HfTts:
    """Absolute command path and configured model ref (local folder, HF URL, or `<org>/<repo>`)."""

    command: str
    model: str


def _has_config(snapshot: Path) -> bool:
    return (snapshot / "config.json").is_file()


def _extract_hf_repo_id(model_ref: str) -> str:
    if "://" not in model_ref:
        return model_ref
    parsed = urllib.parse.urlsplit(model_ref)
    url_path = parsed.path[:-1] if parsed.path.endswith("/") else parsed.path
    return url_path.lstrip("/")


def find_hf_tts(
    environ: Mapping[str, str],
    *,
    own_bin: Path | None = None,
    allow_tools_file: bool = True,
) -> HfTts | str:
    """Presence only (runs nothing, zero downloads): resolve `scenevoice-hf-tts` and cached/local model."""
    command = find_command(HF_TTS_COMMAND, environ, own_bin=own_bin)
    if command.path is None:
        return str(command.problem)

    if allow_tools_file:
        setting = resolve_setting(HF_TTS_MODEL, environ)
        if setting.value is None:
            return setting.problem or f"{HF_TTS_MODEL} is not set. Run: scenevoice tools set {HF_TTS_MODEL} MODEL"
        model_ref = setting.value
    else:
        raw = environ.get(HF_TTS_MODEL, "")
        if not raw.strip():
            return f"{HF_TTS_MODEL} is not set"
        problem = setting_problem(HF_TTS_MODEL, raw)
        if problem is not None:
            return problem
        model_ref = raw

    if Path(model_ref).is_absolute():
        if not Path(model_ref).is_dir():
            return f"the HF TTS model folder {model_ref} was not found"
        return HfTts(command.path, model_ref)

    repo_id = _extract_hf_repo_id(model_ref)
    try:
        snapshot = find_hf_snapshot(environ, repo_id, is_valid=_has_config)
    except OSError:
        snapshot = None
    if snapshot is None:
        return f"HF TTS model {repo_id} is not cached in the Hugging Face cache"
    return HfTts(command.path, model_ref)


def _parse_check_speakers(stdout: bytes) -> tuple[str, ...] | None:
    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("ok") is not True:
        return None
    speakers = data.get("speakers")
    if not isinstance(speakers, list) or not all(isinstance(s, str) for s in speakers):
        return None
    return tuple(speakers)


def check_hf_tts(
    environ: Mapping[str, str],
    *,
    timeout: float = 30.0,
    own_bin: Path | None = None,
) -> ToolStatus:
    """Offline check: verifies presence first, then runs `scenevoice-hf-tts --check` and parses speakers."""
    from scenevoice.tools.checks import ToolStatus

    found = find_hf_tts(environ, own_bin=own_bin)
    if isinstance(found, str):
        path = find_command(HF_TTS_COMMAND, environ, own_bin=own_bin).path
        return ToolStatus(False, path, found)

    argv = [found.command, "--model", found.model, "--backend", "auto", "--check"]
    with smoke_folder() as folder:
        result = run_tool(argv, environ=environ, cwd=folder, timeout=timeout)
    if not result.ok:
        return ToolStatus(False, found.command, str(result.problem))

    speakers = _parse_check_speakers(result.stdout)
    if speakers is None:
        return ToolStatus(False, found.command, f"`{HF_TTS_COMMAND}` wrote output SceneVoice cannot read")
    return ToolStatus(True, found.command, None, speakers=speakers)


def _parse_ready_url(line: str) -> str | None:
    match = _READY_RE.fullmatch(line)
    if match is None:
        return None
    url = match.group(1)
    port = int(match.group(2))
    if not (1 <= port <= 65535) or local_http_url_problem(url) is not None:
        return None
    return url


def _drain_stderr(stream: IO[bytes], bucket: collections.deque[str]) -> None:
    try:
        while True:
            chunk = stream.readline(_STDERR_LINE_BYTES)
            if not chunk:
                break
            cleaned = "".join(c for c in chunk.decode("utf-8", errors="replace").strip() if c.isprintable())
            if cleaned:
                bucket.append(cleaned[:_EXCERPT_LIMIT])
    except (OSError, ValueError):
        pass


def _read_first_line(stream: IO[bytes], target: queue.Queue[bytes | None]) -> None:
    try:
        line = stream.readline(_STDERR_LINE_BYTES)
        target.put(line if line else None)
    except (OSError, ValueError):
        target.put(None)


class HfTtsProcess:
    """Managed on-demand `scenevoice-hf-tts` loopback server subprocess."""

    def __init__(
        self,
        command: str,
        model: str,
        *,
        environ: Mapping[str, str],
        cwd: Path | None = None,
        startup_timeout: float = HF_TTS_STARTUP_TIMEOUT,
        shutdown_grace: float = HF_TTS_SHUTDOWN_GRACE,
    ) -> None:
        if not Path(command).is_absolute():
            raise ValueError("a tool must be run by its absolute path")
        self._model = model
        self._shutdown_grace = shutdown_grace
        self._closed = False
        self._base_url: str | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._job_handle: int | None = None
        self._stderr_lines: collections.deque[str] = collections.deque(maxlen=_STDERR_MAX_LINES)
        self._stderr_thread: threading.Thread | None = None
        self._stdout_thread: threading.Thread | None = None

        argv = [command, "--model", model, "--port", "0", "--backend", "auto"]
        popen_kwargs: dict[str, Any] = {}
        try:
            if sys.platform == "win32":
                self._job_handle = _create_kill_on_close_job()
                popen_kwargs["creationflags"] = _CREATE_SUSPENDED
            self._proc = subprocess.Popen(
                argv,
                shell=False,
                cwd=cwd,
                env=tool_env(environ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                **popen_kwargs,
            )
            if self._job_handle is not None:
                _assign_process_to_job(self._job_handle, int(self._proc._handle))  # type: ignore[attr-defined]
                _resume_process_threads(self._proc.pid)
            assert self._proc.stdout is not None and self._proc.stderr is not None
            self._stderr_thread = threading.Thread(target=_drain_stderr, args=(self._proc.stderr, self._stderr_lines), daemon=True)
            self._stderr_thread.start()

            ready_queue: queue.Queue[bytes | None] = queue.Queue(maxsize=1)
            self._stdout_thread = threading.Thread(target=_read_first_line, args=(self._proc.stdout, ready_queue), daemon=True)
            self._stdout_thread.start()

            try:
                raw_line = ready_queue.get(timeout=startup_timeout)
            except queue.Empty as exc:
                msg = f"`{HF_TTS_COMMAND}` did not become ready within {startup_timeout:g} seconds{self._stderr_detail()}"
                raise RuntimeError(msg) from exc

            if raw_line is None:
                if self._stderr_thread is not None:
                    self._stderr_thread.join(timeout=0.5)
                raise RuntimeError(f"`{HF_TTS_COMMAND}` exited before becoming ready{self._stderr_detail()}")

            text = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            url = _parse_ready_url(text)
            if url is None:
                raise RuntimeError(f"`{HF_TTS_COMMAND}` emitted an invalid READY line")
            self._base_url = url
        except BaseException:
            self.close()
            raise

    def _stderr_detail(self) -> str:
        if not self._stderr_lines:
            return ""
        return f": {self._stderr_lines[-1]}"

    @property
    def base_url(self) -> str:
        return self._base_url or ""

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        job_handle = self._job_handle
        self._job_handle = None
        if job_handle is not None:
            with contextlib.suppress(OSError):
                _terminate_job(job_handle)
            with contextlib.suppress(OSError):
                _close_handle(job_handle)
        proc = self._proc
        if proc is not None:
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    proc.terminate()
                try:
                    proc.wait(timeout=self._shutdown_grace)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(OSError):
                        proc.kill()
                    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                        proc.wait(timeout=5.0)
        if self._stderr_thread is not None:
            self._stderr_thread.join(timeout=2.0)
        if self._stdout_thread is not None:
            self._stdout_thread.join(timeout=2.0)
        if proc is not None:
            if proc.stdout is not None and (self._stdout_thread is None or not self._stdout_thread.is_alive()):
                with contextlib.suppress(OSError):
                    proc.stdout.close()
            if proc.stderr is not None and (self._stderr_thread is None or not self._stderr_thread.is_alive()):
                with contextlib.suppress(OSError):
                    proc.stderr.close()

    def synthesize(
        self,
        voice: str,
        text: str,
        *,
        instruction: str | None = None,
        timeout: float = LOCAL_HTTP_TIMEOUT,
    ) -> bytes | LocalHttpError:
        """Synthesize one scene via the running `scenevoice-hf-tts` loopback server."""
        if self._closed or self._base_url is None:
            return LocalHttpError(f"`{HF_TTS_COMMAND}` process is closed", status=None, kind="provider_down")
        return synthesize_local_http(self._base_url, self._model, voice, text, instruction=instruction, timeout=timeout)
