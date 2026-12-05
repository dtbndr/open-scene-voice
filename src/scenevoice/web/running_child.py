import ctypes
import os
import signal
import subprocess
import sys
import threading
import time

_POLL_SECONDS = 0.005
_SIGKILL: int | None = getattr(signal, "SIGKILL", None)


def _terminate_job(job_handle: int) -> bool:
    if sys.platform != "win32":
        return False
    kernel32 = ctypes.windll.kernel32
    kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel32.TerminateJobObject.restype = ctypes.c_int
    return bool(kernel32.TerminateJobObject(ctypes.c_void_p(job_handle), 1))


def _close_handle(handle: int) -> None:
    if sys.platform != "win32":
        return
    kernel32 = ctypes.windll.kernel32
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.CloseHandle(ctypes.c_void_p(handle))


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
