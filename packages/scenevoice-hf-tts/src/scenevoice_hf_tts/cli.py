"""CLI entrypoint, OS fd-1 stdout isolation, READY line, and graceful shutdown."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import signal
import sys
import threading
from collections.abc import Callable, Sequence
from types import FrameType
from typing import Any, NoReturn, Protocol, TextIO

from scenevoice_hf_tts.backends import BackendError, TtsBackend, load_backend
from scenevoice_hf_tts.resolve import (
    ModelSpec,
    ResolveError,
    has_spacy_model,
    resolve_model,
)
from scenevoice_hf_tts.server import create_server


class ServingHandle(Protocol):
    @property
    def server_port(self) -> int: ...

    def serve_forever(self) -> None: ...

    def shutdown(self) -> None: ...

    def server_close(self) -> None: ...


ServerFactory = Callable[[ModelSpec, TtsBackend, int], ServingHandle]


class _ArgParseError(ValueError):
    """Raised by _CliParser so main() emits a single-line stderr message."""


class _CliParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _ArgParseError(message)


def _single_line(message: str) -> str:
    return " ".join(str(message).splitlines()).strip()


_BACKEND_REQUIRED_PACKAGES: dict[str, tuple[str, ...]] = {
    "kokoro": ("kokoro", "torch"),
    "mlx-audio": ("mlx_audio",),
    "qwen-tts": ("qwen_tts",),
    "transformers": ("transformers", "torch"),
}


def _check_backend_packages(spec: ModelSpec) -> None:
    for pkg in _BACKEND_REQUIRED_PACKAGES.get(spec.backend, ()):
        if importlib.util.find_spec(pkg) is None:
            raise BackendError(f"Missing optional dependency '{pkg}' for backend '{spec.backend}'")
    if spec.backend == "mlx-audio" and spec.model_type == "kokoro":
        if importlib.util.find_spec("misaki") is None:
            raise BackendError("Missing optional dependency 'misaki' for MLX Kokoro")
    if spec.model_type == "kokoro" and any(s.startswith(("a", "b")) for s in spec.speakers):
        if not has_spacy_model("en_core_web_sm"):
            raise BackendError(
                "Missing spaCy English model 'en_core_web_sm' required for Kokoro English voices"
            )


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = _CliParser(prog="scenevoice-hf-tts", description="Offline Hugging Face TTS loopback server")
    parser.add_argument("--model", required=True, help="Cached HF URL, <org>/<repo>, or local snapshot directory")
    parser.add_argument("--port", type=int, default=0, help="Loopback TCP port (0..65535; default 0 for ephemeral)")
    parser.add_argument(
        "--backend",
        choices=("auto", "kokoro", "mlx-audio", "qwen-tts", "transformers"),
        default="auto",
        help="Runtime backend selection (default: auto)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate model and backend availability offline, print JSON metadata, and exit",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not (0 <= args.port <= 65535):
        raise _ArgParseError(f"--port must be between 0 and 65535 (got {args.port})")
    return args


def _stop_signals() -> list[int]:
    sigs: list[int] = [signal.SIGINT, signal.SIGTERM]
    sigbreak = getattr(signal, "SIGBREAK", None)
    if sigbreak is not None:
        sigs.append(int(sigbreak))
    return sigs


def main(argv: Sequence[str] | None = None, *, server_factory: ServerFactory | None = None) -> int:
    """Parse arguments, isolate stdout fd 1, load model offline, bind server, emit READY, and serve."""
    try:
        args = _parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    except _ArgParseError as exc:
        sys.stderr.write(f"error: {_single_line(str(exc))}\n")
        sys.stderr.flush()
        return 2

    sys.stdout.flush()
    sys.stderr.flush()

    ready_out: TextIO
    owns_ready_out = False
    saved_stdout_fd: int | None = None
    stdout_fd: int | None = None

    try:
        stdout_fd = sys.stdout.fileno()
        stderr_fd = sys.stderr.fileno()
    except (AttributeError, OSError, io.UnsupportedOperation):
        ready_out = sys.stdout
    else:
        saved_stdout_fd = os.dup(stdout_fd)
        ready_fd = os.dup(stdout_fd)
        ready_out = os.fdopen(ready_fd, "w", encoding="utf-8", closefd=True)
        owns_ready_out = True
        os.dup2(stderr_fd, stdout_fd)

    server: ServingHandle | None = None
    previous_handlers: dict[int, Any] = {}

    try:
        with contextlib.redirect_stdout(sys.stderr):
            spec = resolve_model(args.model, backend=args.backend)
            if args.check:
                _check_backend_packages(spec)
                payload = {
                    "ok": True,
                    "model": spec.model_id,
                    "backend": spec.backend,
                    "speakers": list(spec.speakers),
                    "supports_instructions": spec.supports_instructions,
                }
                ready_out.write(json.dumps(payload) + "\n")
                ready_out.flush()
                return 0
            backend = load_backend(spec)
            factory: ServerFactory = server_factory if server_factory is not None else create_server
            server = factory(spec, backend, args.port)

            shutdown_started = threading.Event()

            def _handle_stop(signum: int, frame: FrameType | None) -> None:
                if shutdown_started.is_set():
                    return
                shutdown_started.set()
                assert server is not None
                threading.Thread(target=server.shutdown, daemon=True).start()

            if threading.current_thread() is threading.main_thread():
                for sig in _stop_signals():
                    previous_handlers[sig] = signal.signal(sig, _handle_stop)

            ready_out.write(f"READY http://127.0.0.1:{server.server_port}\n")
            ready_out.flush()

            server.serve_forever()
        return 0
    except (ResolveError, BackendError, OSError) as exc:
        sys.stderr.write(f"error: {_single_line(str(exc))}\n")
        sys.stderr.flush()
        return 1
    finally:
        try:
            for sig, handler in previous_handlers.items():
                if handler is not None:
                    signal.signal(sig, handler)
            if server is not None:
                server.server_close()
            with contextlib.suppress(BrokenPipeError, OSError):
                sys.stdout.flush()
            with contextlib.suppress(BrokenPipeError, OSError):
                sys.stderr.flush()
            try:
                with contextlib.suppress(BrokenPipeError, OSError):
                    ready_out.flush()
            finally:
                if owns_ready_out:
                    with contextlib.suppress(BrokenPipeError, OSError):
                        ready_out.close()
        finally:
            if saved_stdout_fd is not None and stdout_fd is not None:
                os.dup2(saved_stdout_fd, stdout_fd)
                os.close(saved_stdout_fd)
