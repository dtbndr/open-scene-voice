"""CLI entry point for `scenevoice mcp [--workspace DIR]` over stdio."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from collections.abc import Mapping
from pathlib import Path

from scenevoice.keys.key_file_path import key_file_path
from scenevoice.mcp.server import McpServerBundle, create_mcp_server
from scenevoice.runtime import (
    KEY_FILE_MESSAGE,
    WorkspaceError,
    WorkspaceKeyFileError,
    absolute_keys_file,
    absolute_tools_file,
    key_file_overlap,
    real_root,
    resolve_workspace,
)
from scenevoice.tools.settings import tools_file_path


def _configure_stderr_logging() -> None:
    """Route all logging strictly to sys.stderr so stdout carries only JSON-RPC frames."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    if root.level == logging.NOTSET:
        root.setLevel(logging.WARNING)
    for name in ("mcp", "anyio", "dotenv", "dotenv.main"):
        lib_logger = logging.getLogger(name)
        for existing in list(lib_logger.handlers):
            lib_logger.removeHandler(existing)
        lib_logger.propagate = True
        lib_logger.setLevel(logging.WARNING)


def resolve_mcp_startup(
    workspace_arg: str | None,
    environ: Mapping[str, str],
) -> tuple[Path, Path, Path]:
    """Resolve and validate `(workspace, key_file, tools_file)` before opening the workspace."""
    if workspace_arg is not None:
        raw = workspace_arg.strip()
        if not raw or raw.startswith("~") or not Path(raw).is_absolute():
            raise WorkspaceError("--workspace must be an absolute path.")
        workspace = Path(raw)
    else:
        workspace = resolve_workspace(environ)

    key_file = key_file_path(absolute_keys_file(environ))
    tools_file = tools_file_path(absolute_tools_file(environ))

    for protected in (key_file, tools_file):
        if key_file_overlap(workspace, protected):
            raise WorkspaceKeyFileError(KEY_FILE_MESSAGE)

    resolved = real_root(workspace, key_file=key_file)
    if key_file_overlap(resolved, os.path.realpath(tools_file)):
        raise WorkspaceKeyFileError(KEY_FILE_MESSAGE)

    return workspace, key_file, tools_file


async def _serve_stdio(bundle: McpServerBundle) -> None:
    """Run the stdio MCP server loop and always shut down children, RootHandle, and launch_dir."""
    loop = asyncio.get_running_loop()
    serve_task = asyncio.create_task(bundle.server.run_stdio_async())
    installed_signals: list[signal.Signals] = []

    def _request_stop() -> None:
        if not serve_task.done():
            serve_task.cancel()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
            installed_signals.append(sig)
        except (NotImplementedError, RuntimeError, ValueError):
            pass

    try:
        await serve_task
    except asyncio.CancelledError:
        pass
    finally:
        for sig in installed_signals:
            try:
                loop.add_signal_handler(sig, lambda: None)
            except (NotImplementedError, RuntimeError, ValueError):
                pass
        try:
            await bundle.runner.shutdown()
        finally:
            for sig in installed_signals:
                try:
                    loop.remove_signal_handler(sig)
                except (NotImplementedError, RuntimeError, ValueError):
                    pass


def run_mcp_command(
    args: argparse.Namespace,
    *,
    environ: Mapping[str, str] | None = None,
) -> int:
    """Start the local SceneVoice MCP server over stdio."""
    _configure_stderr_logging()
    env = os.environ if environ is None else environ
    try:
        workspace, key_file, tools_file = resolve_mcp_startup(args.workspace, env)
        bundle = create_mcp_server(
            workspace,
            protected_files=(key_file, tools_file),
            key_file=key_file,
            tools_file=tools_file,
            environ=env,
        )
    except (WorkspaceError, OSError) as error:
        print(f"scenevoice mcp: {error}", file=sys.stderr)
        return 1

    try:
        asyncio.run(_serve_stdio(bundle))
    except KeyboardInterrupt:
        pass
    return 0
