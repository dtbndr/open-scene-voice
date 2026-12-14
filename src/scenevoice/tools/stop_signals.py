"""Shared main-thread stop-signal guard (`SIGINT`, `SIGTERM`, Windows `SIGBREAK`) for clean teardown."""

from __future__ import annotations

import signal
import threading
from types import FrameType


class StopSignals:
    """Main-thread stop-signal guard (`SIGINT`, `SIGTERM`, Windows `SIGBREAK`) for clean provider/aligner teardown."""

    def __init__(self) -> None:
        self._previous: dict[signal.Signals, object] = {}
        self._latched = False

    def install(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return
        sigs: list[signal.Signals] = [signal.SIGINT, signal.SIGTERM]
        if hasattr(signal, "SIGBREAK"):
            sigs.append(signal.SIGBREAK)
        for sig in sigs:
            self._previous[sig] = signal.signal(sig, self._on_signal)

    def latch(self) -> None:
        if not self._previous:
            return
        self._latched = True
        for sig in self._previous:
            signal.signal(sig, self._ignore)

    def restore(self) -> None:
        for sig, prev in self._previous.items():
            if prev is not None:
                signal.signal(sig, prev)  # type: ignore[arg-type]
        self._previous.clear()

    def _on_signal(self, signum: int, frame: FrameType | None) -> None:
        if self._latched:
            return
        self.latch()
        raise KeyboardInterrupt

    def _ignore(self, signum: int, frame: FrameType | None) -> None:
        return None
