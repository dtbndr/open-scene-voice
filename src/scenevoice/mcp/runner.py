"""Non-blocking isolated CLI subprocess runner for the MCP server."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO

from scenevoice.runtime import (
    CliResult,
    RootHandle,
    RunningChild,
    absolute_keys_file,
    absolute_tools_file,
    absolute_voices_dir,
    child_env,
    cli_argv_prefix,
    make_launch_dir,
    remove_launch_dir,
    scrub_text,
    spawn_run,
    stop_process_group,
)


def _drain_stream(stream: IO[bytes] | None, target: list[bytes]) -> None:
    if stream is None:
        return
    try:
        target.append(stream.read())
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _write_stdin(stream: IO[bytes] | None, payload: bytes) -> None:
    if stream is None:
        return
    try:
        stream.write(payload)
        stream.flush()
    except OSError:
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _wait_and_drain(child: RunningChild, stdin_bytes: bytes | None) -> CliResult:
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []

    t_out = threading.Thread(target=_drain_stream, args=(child.proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain_stream, args=(child.proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()

    t_in: threading.Thread | None = None
    if stdin_bytes is not None:
        t_in = threading.Thread(target=_write_stdin, args=(child.proc.stdin, stdin_bytes), daemon=True)
        t_in.start()

    code = child.wait()
    if t_in is not None:
        t_in.join()
    t_out.join()
    t_err.join()

    raw_out = b"".join(out_chunks)
    raw_err = b"".join(err_chunks)
    try:
        return CliResult(code, raw_out.decode("utf-8"), raw_err.decode("utf-8"), False)
    except UnicodeDecodeError:
        return CliResult(-1, "", "", False)


def _stop_and_reap(child: RunningChild, grace_seconds: float) -> None:
    stop_process_group(child, grace_seconds)
    child.wait()


def _path_spellings(path: Path) -> set[str]:
    spellings = {str(path)}
    try:
        spellings.add(str(path.resolve()))
    except (OSError, RuntimeError):
        pass
    return spellings


class McpRunner:
    """Isolated CLI runner with per-server launch_dir, mutating lock, and shutdown cleanup."""

    def __init__(
        self,
        *,
        workspace: Path,
        root_handle: RootHandle,
        environ: Mapping[str, str],
        key_file: Path | None = None,
        tools_file: Path | None = None,
        argv_prefix: Sequence[str] | None = None,
        stop_grace_seconds: float = 2.0,
    ) -> None:
        self._workspace = workspace
        self._root_handle = root_handle
        self._key_file = key_file
        self._tools_file = tools_file
        self._stop_grace_seconds = stop_grace_seconds
        self._argv_prefix = list(argv_prefix) if argv_prefix is not None else cli_argv_prefix()
        self._child_env = absolute_voices_dir(
            absolute_tools_file(absolute_keys_file(child_env(environ)))
        )
        self._launch_dir = make_launch_dir(prefix="scenevoice-mcp-")
        self._mutating_lock = asyncio.Lock()
        self._active_children: set[RunningChild] = set()
        self._children_lock = threading.Lock()

    @property
    def launch_dir(self) -> Path:
        return self._launch_dir

    @property
    def child_env(self) -> dict[str, str]:
        return dict(self._child_env)

    @property
    def mutating_lock(self) -> asyncio.Lock:
        return self._mutating_lock

    async def run(
        self,
        args: Sequence[str],
        *,
        mutating: bool = False,
        stdin_bytes: bytes | None = None,
        timeout: float | None = None,
    ) -> CliResult:
        """Run one isolated CLI child; mutating calls serialize on `mutating_lock`, read-only calls do not."""
        if mutating:
            async with self._mutating_lock:
                return await self._run_unlocked(args, stdin_bytes=stdin_bytes, timeout=timeout)
        return await self._run_unlocked(args, stdin_bytes=stdin_bytes, timeout=timeout)

    async def _run_unlocked(
        self,
        args: Sequence[str],
        *,
        stdin_bytes: bytes | None,
        timeout: float | None,
    ) -> CliResult:
        argv = [*self._argv_prefix, *args]
        child = spawn_run(
            argv,
            cwd=self._launch_dir,
            env=self._child_env,
            stdin_pipe=stdin_bytes is not None,
        )
        with self._children_lock:
            self._active_children.add(child)
        try:
            coro = asyncio.to_thread(_wait_and_drain, child, stdin_bytes)
            if timeout is not None:
                return await asyncio.wait_for(coro, timeout=timeout)
            return await coro
        except TimeoutError:
            await asyncio.shield(asyncio.to_thread(_stop_and_reap, child, self._stop_grace_seconds))
            return CliResult(-1, "", "", True)
        except asyncio.CancelledError:
            await asyncio.shield(asyncio.to_thread(_stop_and_reap, child, self._stop_grace_seconds))
            raise
        finally:
            with self._children_lock:
                self._active_children.discard(child)

    def scrub(self, text: str) -> str:
        """Scrub workspace, launch_dir, key_file, and tools_file paths from error text."""
        if self._tools_file is not None:
            for spelling in sorted(_path_spellings(self._tools_file), key=len, reverse=True):
                if spelling and spelling not in ("/", "\\"):
                    text = text.replace(spelling, "the tools file")
        return scrub_text(
            text,
            project_dir=None,
            project_id=None,
            launch_dir=self._launch_dir,
            workspace=self._workspace,
            key_file=self._key_file,
        )

    async def shutdown(self) -> None:
        """Stop and reap all active children, close RootHandle, and delete the shared launch_dir."""
        with self._children_lock:
            children = list(self._active_children)
            self._active_children.clear()

        if children:
            await asyncio.gather(
                *(asyncio.to_thread(_stop_and_reap, child, self._stop_grace_seconds) for child in children),
                return_exceptions=True,
            )

        self._root_handle.close()
        remove_launch_dir(self._launch_dir)
