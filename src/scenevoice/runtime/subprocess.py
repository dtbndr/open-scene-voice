import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from scenevoice.tools.win_job import (
    CREATE_SUSPENDED as _CREATE_SUSPENDED,
)
from scenevoice.tools.win_job import (
    assign_process_to_job as _assign_process_to_job,
)
from scenevoice.tools.win_job import (
    close_handle as _close_handle,
)
from scenevoice.tools.win_job import (
    create_kill_on_close_job as _create_kill_on_close_job,
)
from scenevoice.tools.win_job import (
    resume_process_threads as _resume_process_threads,
)
from scenevoice.tools.win_job import (
    terminate_job as _terminate_job,
)

_POLL_SECONDS = 0.005
_SIGKILL: int | None = getattr(signal, "SIGKILL", None)


def cli_argv_prefix() -> list[str]:
    """Argv prefix that runs the CLI in an isolated, UTF-8 child interpreter."""
    return [sys.executable, "-I", "-X", "utf8", "-m", "scenevoice"]


@dataclass(frozen=True)
class CliResult:
    """Outcome of one child run; returncode -1 with empty output marks a timeout or undecodable output."""

    returncode: int
    stdout: str
    stderr: str
    timed_out: bool


# (CLI arguments, stdin bytes or None) -> result; the cwd, environment and prefix are already bound.
CliRunner = Callable[[Sequence[str], bytes | None], CliResult]


def run_cli(
    args: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    stdin: bytes | None = None,
    prefix: Sequence[str] | None = None,
    timeout: float = 30.0,
) -> CliResult:
    """Run the CLI as a child with an argument list and no shell; the stdin bytes never leave this call."""
    argv = [*(prefix if prefix is not None else cli_argv_prefix()), *args]
    try:
        done = subprocess.run(
            argv,
            shell=False,
            cwd=cwd,
            env=dict(env),
            input=stdin,
            stdin=None if stdin is not None else subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CliResult(-1, "", "", True)
    try:
        return CliResult(done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8"), False)
    except UnicodeDecodeError:
        return CliResult(-1, "", "", False)


class RunningChild:
    """One child in its own process group (or Windows Job Object), signalled only while it has not been reaped.

    Every `poll`, reap and group signal happens under one lock, so a signal can never reach a recycled pid. When
    `wait` sees the leader exit it kills whatever is left in the group (a stray grandchild would hold the pipes
    open and outlive the job) before anyone else can look at the child again; `exited` is set after that.
    """

    def __init__(self, proc: "subprocess.Popen[bytes]", *, job_handle: int | None = None) -> None:
        self.proc = proc
        self.exited = threading.Event()
        self._lock = threading.Lock()
        self._job_handle = job_handle

    def signal_group(self, sig: int | None) -> bool:
        """Send `sig` to the child's group if it is still unreaped; whether a signal was sent."""
        with self._lock:
            if self.proc.returncode is not None:
                return False
            return self._send(sig)

    def _kill_win32(self) -> bool:
        if self._job_handle is not None:
            return _terminate_job(self._job_handle)
        try:
            self.proc.kill()
        except OSError:
            return False
        return True

    def _close_job(self) -> None:
        handle = self._job_handle
        if handle is not None:
            self._job_handle = None
            _close_handle(handle)

    def _send(self, sig: int | None) -> bool:
        if sys.platform == "win32":
            if sig == signal.SIGINT:
                ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
                if ctrl_break is not None:
                    try:
                        self.proc.send_signal(ctrl_break)
                        return True
                    except OSError:
                        return self._kill_win32()
            return self._kill_win32()
        if sig is None:
            return False
        try:
            os.killpg(self.proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return False
        return True

    def wait(self) -> int:
        """Block until the leader exits, sweep its group, and return the exit code."""
        while True:
            with self._lock:
                code = self.proc.poll()
                if code is not None:
                    self._send(_SIGKILL)
                    self._close_job()
                    break
            time.sleep(_POLL_SECONDS)
        self.exited.set()
        return code


def spawn_run(
    argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdin_pipe: bool = False
) -> RunningChild:
    """Start one CLI run: no shell, optional stdin pipe, piped output, and its own process group (or Windows Job Object)."""
    stdin_target = subprocess.PIPE if stdin_pipe else subprocess.DEVNULL
    if sys.platform == "win32":
        job_handle = _create_kill_on_close_job()
        proc: subprocess.Popen[bytes] | None = None
        try:
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) | _CREATE_SUSPENDED
            proc = subprocess.Popen(
                list(argv),
                shell=False,
                cwd=cwd,
                env=dict(env),
                stdin=stdin_target,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )
            _assign_process_to_job(job_handle, int(proc._handle))  # type: ignore[attr-defined]
            _resume_process_threads(proc.pid)
        except OSError:
            if proc is not None:
                proc.kill()
            _close_handle(job_handle)
            raise
        return RunningChild(proc, job_handle=job_handle)

    proc = subprocess.Popen(
        list(argv),
        shell=False,
        cwd=cwd,
        env=dict(env),
        stdin=stdin_target,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    return RunningChild(proc)


def stop_process_group(child: RunningChild, delay: float) -> None:
    """Interrupt the child's group, and kill it if the child has not exited `delay` seconds later.

    Blocks until the child has exited or the kill went out; the owner of `child` reaps it.
    """
    child.signal_group(signal.SIGINT)
    if not child.exited.wait(delay):
        child.signal_group(_SIGKILL)
