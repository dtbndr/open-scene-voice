"""Discovery and on-demand loopback server lifecycle for the `scenevoice-local` companion."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from scenevoice.tools.detect import Found, find_command
from scenevoice.tools.local_http import local_http_url_problem, normalize_local_http_url
from scenevoice.tools.run import run_tool, smoke_folder, tool_env
from scenevoice.tools.settings import LOCAL_TTS_MODEL, resolve_setting
from scenevoice.tools.win_job import (
    CREATE_SUSPENDED,
    assign_process_to_job,
    close_handle,
    create_kill_on_close_job,
    resume_process_threads,
    terminate_job,
)

LOCAL_STARTER_TOOL = "scenevoice-local"
LOCAL_STARTER_PROBE_TIMEOUT = 15.0
LOCAL_STARTER_STARTUP_TIMEOUT = 60.0
LOCAL_STARTER_CLOSE_GRACE = 5.0

_STDERR_TAIL_BYTES = 16 * 1024
_READY_LINE_MAX_BYTES = 4096
_EXCERPT_CHARS = 300


class LocalStarterError(RuntimeError):
    """Raised when the local starter server cannot start or fails its READY handshake."""


@dataclass(frozen=True)
class LocalStarterModel:
    """One discovered local TTS model (`path` is internal; omitted from wire dicts)."""

    id: str
    pack: str | None
    path: str
    model_type: str
    speakers: tuple[str, ...]
    default_speaker: str | None
    supports_cloning: bool = False
    requires_espeak: bool = True

    def to_wire_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "pack": self.pack,
            "model_type": self.model_type,
            "speakers": list(self.speakers),
            "default_speaker": self.default_speaker,
            "supports_cloning": self.supports_cloning,
            "requires_espeak": self.requires_espeak,
        }


@dataclass(frozen=True)
class LocalStarterProbe:
    """Structured offline probe result from `scenevoice-local status --json`."""

    installed: bool
    available: bool
    binary_path: str | None
    message: str | None
    data_dir: str | None = None
    espeak_data_dir: str | None = None
    espeak_ready: bool = False
    default_tts: str | None = None
    models: tuple[LocalStarterModel, ...] = ()
    asr_ready: bool = False
    custom_model: LocalStarterModel | None = None
    custom_error: str | None = None


def _one_line_printable(text: str, *, limit: int = _EXCERPT_CHARS) -> str:
    cleaned = "".join(ch if ch.isprintable() and not ch.isspace() else " " for ch in text)
    return " ".join(cleaned.split())[:limit]


def _parse_model(raw: object) -> LocalStarterModel | None:
    if not isinstance(raw, dict):
        return None
    model_id = raw.get("id")
    path = raw.get("path")
    model_type = raw.get("model_type")
    speakers = raw.get("speakers")
    default_speaker = raw.get("default_speaker")
    pack = raw.get("pack")
    raw_cloning = raw.get("supports_cloning", False)
    raw_espeak = raw.get("requires_espeak", True)
    if not isinstance(raw_cloning, bool) or not isinstance(raw_espeak, bool):
        return None
    supports_cloning = raw_cloning
    requires_espeak = raw_espeak
    default_speaker_ok = (
        (isinstance(default_speaker, str) and bool(default_speaker.strip()))
        or (default_speaker is None and supports_cloning)
    )
    if (
        not isinstance(model_id, str)
        or not model_id.strip()
        or not isinstance(path, str)
        or not isinstance(model_type, str)
        or not isinstance(speakers, list)
        or not all(isinstance(s, str) and s.strip() for s in speakers)
        or not default_speaker_ok
        or (pack is not None and not isinstance(pack, str))
    ):
        return None
    return LocalStarterModel(
        id=model_id,
        pack=pack,
        path=path,
        model_type=model_type,
        speakers=tuple(speakers),
        default_speaker=default_speaker,
        supports_cloning=supports_cloning,
        requires_espeak=requires_espeak,
    )


def find_local_starter(environ: Mapping[str, str]) -> Found:
    """Resolve the fixed `scenevoice-local` binary on PATH (never `own_bin`, never arbitrary command)."""
    return find_command(LOCAL_STARTER_TOOL, environ)


def _decode_ws69_status(raw: bytes) -> dict[str, Any] | None:
    if not raw.strip():
        return None
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("tts_models"), list) or not isinstance(data.get("asr"), dict):
        return None
    return data


def probe_local_starter(
    environ: Mapping[str, str],
    *,
    timeout: float = LOCAL_STARTER_PROBE_TIMEOUT,
) -> LocalStarterProbe:
    """Run `scenevoice-local status --json` strictly offline and parse TTS/ASR readiness."""
    found = find_local_starter(environ)
    if found.path is None:
        return LocalStarterProbe(
            installed=False,
            available=False,
            binary_path=None,
            message=found.problem or f"`{LOCAL_STARTER_TOOL}` was not found on PATH",
        )

    custom_setting = resolve_setting(LOCAL_TTS_MODEL, environ)
    argv = [found.path, "status", "--json"]
    if custom_setting.value is not None:
        argv.append(f"--tts-model={custom_setting.value.strip()}")

    with smoke_folder() as folder:
        result = run_tool(argv, environ=environ, cwd=folder, timeout=timeout)

    # WS69 exits 1 while printing valid JSON (`ok: false`, `error: "..."`) when `--tts-model` is invalid.
    payload = _decode_ws69_status(result.stdout)
    if payload is None:
        return LocalStarterProbe(
            installed=True,
            available=False,
            binary_path=found.path,
            message=result.problem or f"`{LOCAL_STARTER_TOOL}` status returned invalid JSON",
        )

    espeak_ready = payload.get("espeak_ready") is True
    asr_raw = payload["asr"]
    asr_ready = isinstance(asr_raw, dict) and asr_raw.get("ready") is True
    models = tuple(m for m in (_parse_model(item) for item in payload["tts_models"]) if m is not None)

    custom_model: LocalStarterModel | None = None
    if custom_setting.value is not None and "selected_tts" in payload:
        custom_model = _parse_model(payload.get("selected_tts"))

    custom_error: str | None = None
    if custom_setting.problem is not None:
        custom_error = _one_line_printable(custom_setting.problem)
    elif payload.get("ok") is False:
        raw_err = payload.get("error")
        custom_error = _one_line_printable(str(raw_err)) if isinstance(raw_err, str) and raw_err.strip() else (
            f"Invalid {LOCAL_TTS_MODEL}"
        )

    tts_ready = any(not m.requires_espeak or espeak_ready for m in models) or (
        custom_model is not None and (not custom_model.requires_espeak or espeak_ready)
    )
    available = tts_ready or asr_ready

    message: str | None = None
    if not available:
        if (models or custom_model is not None) and not espeak_ready:
            message = "espeak-ng-data is not ready; run `scenevoice-local setup`."
        elif custom_error:
            message = custom_error
        else:
            message = "No local voice packs or ASR models are cached yet. Run `scenevoice-local setup`."

    data_dir = payload.get("data_dir") if isinstance(payload.get("data_dir"), str) else None
    espeak_dir = payload.get("espeak_data_dir") if isinstance(payload.get("espeak_data_dir"), str) else None
    default_tts = payload.get("default_tts") if isinstance(payload.get("default_tts"), str) else None

    return LocalStarterProbe(
        installed=True,
        available=available,
        binary_path=found.path,
        message=message,
        data_dir=data_dir,
        espeak_data_dir=espeak_dir,
        espeak_ready=espeak_ready,
        default_tts=default_tts,
        models=models,
        asr_ready=asr_ready,
        custom_model=custom_model,
        custom_error=custom_error,
    )


class LocalStarterServer:
    """On-demand `scenevoice-local serve` child with loopback READY validation and bounded teardown."""

    def __init__(
        self,
        *,
        mode: Literal["tts", "asr"],
        environ: Mapping[str, str],
        tts_model: str | None = None,
        cwd: Path | None = None,
        startup_timeout: float = LOCAL_STARTER_STARTUP_TIMEOUT,
        close_grace: float = LOCAL_STARTER_CLOSE_GRACE,
    ) -> None:
        if mode not in ("tts", "asr"):
            raise ValueError(f"unsupported mode: {mode!r}")
        self._mode = mode
        self._environ = dict(environ)
        self._tts_model = tts_model
        self._cwd = cwd
        self._startup_timeout = startup_timeout
        self._close_grace = close_grace
        self._proc: subprocess.Popen[bytes] | None = None
        self._job_handle: int | None = None
        self._base_url: str | None = None
        self._stderr_lock = threading.Lock()
        self._stderr_tail = bytearray()
        self._stderr_thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        if self._base_url is None:
            raise LocalStarterError("LocalStarterServer has not been started")
        return self._base_url

    def _drain_stderr(self, stream: Any) -> None:
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                with self._stderr_lock:
                    self._stderr_tail.extend(chunk)
                    if len(self._stderr_tail) > _STDERR_TAIL_BYTES:
                        del self._stderr_tail[: len(self._stderr_tail) - _STDERR_TAIL_BYTES]
        except OSError:
            pass

    def _stderr_excerpt(self) -> str:
        with self._stderr_lock:
            raw = bytes(self._stderr_tail)
        lines = [line.strip() for line in raw.decode("utf-8", errors="replace").splitlines() if line.strip()]
        if not lines:
            return ""
        return _one_line_printable(lines[-1], limit=_EXCERPT_CHARS)

    def _spawn(self, argv: list[str], env: dict[str, str]) -> subprocess.Popen[bytes]:
        if sys.platform == "win32":
            new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            job_handle: int | None = None
            try:
                job_handle = create_kill_on_close_job()
            except OSError:
                job_handle = None

            if job_handle is not None:
                proc: subprocess.Popen[bytes] | None = None
                try:
                    proc = subprocess.Popen(
                        argv,
                        shell=False,
                        cwd=self._cwd,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        creationflags=new_group | CREATE_SUSPENDED,
                    )
                    try:
                        assign_process_to_job(job_handle, int(proc._handle))  # type: ignore[attr-defined]
                    except OSError:
                        # Safe fallback when already inside a non-nestable Job Object.
                        close_handle(job_handle)
                        job_handle = None
                    resume_process_threads(proc.pid)
                except OSError:
                    if proc is not None:
                        try:
                            proc.kill()
                            proc.wait(timeout=5.0)
                        except OSError:
                            pass
                    if job_handle is not None:
                        close_handle(job_handle)
                    raise
                self._job_handle = job_handle
                return proc

            return subprocess.Popen(
                argv,
                shell=False,
                cwd=self._cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=new_group,
            )

        return subprocess.Popen(
            argv,
            shell=False,
            cwd=self._cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=False,
        )

    def _read_ready_line(self, proc: subprocess.Popen[bytes]) -> bytes | None:
        line_box: list[bytes] = []
        err_box: list[OSError] = []

        def _reader() -> None:
            try:
                if proc.stdout is not None:
                    line_box.append(proc.stdout.readline(_READY_LINE_MAX_BYTES))
            except OSError as exc:
                err_box.append(exc)

        thread = threading.Thread(target=_reader, daemon=True)
        thread.start()
        thread.join(self._startup_timeout)
        if thread.is_alive():
            return None
        if err_box:
            return b""
        return line_box[0] if line_box else b""

    def start(self) -> str:
        """Launch `scenevoice-local serve` and wait for a validated loopback `READY <url>` line."""
        if self._base_url is not None:
            return self._base_url

        found = find_local_starter(self._environ)
        if found.path is None:
            raise LocalStarterError(found.problem or f"`{LOCAL_STARTER_TOOL}` was not found on PATH")
        if not Path(found.path).is_absolute():
            raise LocalStarterError(f"`{LOCAL_STARTER_TOOL}` must be resolved to an absolute path")

        argv = [found.path, "serve", "--mode", self._mode, "--port", "0"]
        if self._mode == "tts" and self._tts_model is not None:
            argv.append(f"--tts-model={self._tts_model}")

        try:
            proc = self._spawn(argv, tool_env(self._environ))
        except OSError as exc:
            raise LocalStarterError(
                f"Could not start `{LOCAL_STARTER_TOOL}`: {_one_line_printable(str(exc))}"
            ) from exc

        self._proc = proc
        self._stderr_thread = threading.Thread(target=self._drain_stderr, args=(proc.stderr,), daemon=True)
        self._stderr_thread.start()

        try:
            raw_line = self._read_ready_line(proc)
            if raw_line is None:
                excerpt = self._stderr_excerpt()
                detail = f": {excerpt}" if excerpt else ""
                raise LocalStarterError(
                    f"`{LOCAL_STARTER_TOOL}` did not become ready within {self._startup_timeout:g}s{detail}"
                )
            if not raw_line:
                if self._stderr_thread is not None:
                    self._stderr_thread.join(0.5)
                code = proc.poll()
                excerpt = self._stderr_excerpt()
                detail = f": {excerpt}" if excerpt else ""
                status = f"exited with code {code}" if code is not None else "closed stdout before READY"
                raise LocalStarterError(f"`{LOCAL_STARTER_TOOL}` {status}{detail}")

            line = raw_line.decode("utf-8", errors="replace").strip()
            parts = line.split()
            if len(parts) != 2 or parts[0] != "READY":
                excerpt = self._stderr_excerpt()
                detail = f" ({excerpt})" if excerpt else ""
                raise LocalStarterError(
                    f"`{LOCAL_STARTER_TOOL}` emitted malformed READY line: {_one_line_printable(line)}{detail}"
                )

            url = parts[1]
            url_problem = local_http_url_problem(url, setting_name="READY URL")
            normalized = normalize_local_http_url(url) if url_problem is None else None
            if url_problem is not None or normalized is None:
                raise LocalStarterError(
                    url_problem or f"`{LOCAL_STARTER_TOOL}` emitted non-loopback READY URL"
                )

            self._base_url = normalized
            return normalized
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """Gracefully stop the child, escalate on timeout, close handles/pipes, and always reap."""
        proc = self._proc
        self._proc = None
        self._base_url = None
        job_handle = self._job_handle
        self._job_handle = None

        if proc is not None:
            try:
                if proc.poll() is None:
                    self._send_graceful_stop(proc)
                    try:
                        proc.wait(timeout=self._close_grace)
                    except subprocess.TimeoutExpired:
                        self._force_kill(proc, job_handle)
                        try:
                            proc.wait(timeout=5.0)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait()
                else:
                    proc.wait()
            finally:
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass

        if self._stderr_thread is not None:
            self._stderr_thread.join(1.0)
            self._stderr_thread = None

        if job_handle is not None:
            close_handle(job_handle)

    @staticmethod
    def _send_graceful_stop(proc: subprocess.Popen[bytes]) -> None:
        if sys.platform == "win32":
            ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
            if ctrl_break is not None:
                try:
                    proc.send_signal(ctrl_break)
                    return
                except OSError:
                    pass
        try:
            proc.terminate()
        except OSError:
            pass

    @staticmethod
    def _force_kill(proc: subprocess.Popen[bytes], job_handle: int | None) -> None:
        if sys.platform == "win32" and job_handle is not None:
            terminate_job(job_handle)
        try:
            proc.kill()
        except OSError:
            pass

    def __enter__(self) -> LocalStarterServer:
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
