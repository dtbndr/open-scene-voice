import subprocess
import sys
from collections.abc import Mapping, Sequence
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

from .running_child import RunningChild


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
