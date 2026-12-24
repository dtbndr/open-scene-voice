"""Local MCP server factory wiring SceneVoice tools onto MCPServer."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from scenevoice.runtime import KEY_FILE_MESSAGE, WorkspaceKeyFileError, key_file_overlap

from .confirm import ConfirmStore
from .runner import McpRunner
from .tools_common import McpDeps
from .tools_inspect import register_inspect_tools
from .tools_pipeline import register_pipeline_tools
from .tools_synth_align import register_synth_align_tools
from .tools_voices import register_voices_tools
from .tools_voices_design import register_voices_design_tools
from .workspace import McpWorkspace


@dataclass(frozen=True)
class McpServerBundle:
    """Typed bundle exposing the MCPServer, subprocess runner, and confirm store."""

    server: MCPServer
    runner: McpRunner
    confirm_store: ConfirmStore


def _merge_protected_files(
    protected_files: Sequence[Path | None],
    key_file: Path | None,
    tools_file: Path | None,
) -> tuple[Path, ...]:
    merged: list[Path] = []
    for p in (*protected_files, key_file, tools_file):
        if p is not None and p not in merged:
            merged.append(p)
    return tuple(merged)


def create_mcp_server(
    workspace: Path,
    *,
    protected_files: Sequence[Path | None] = (),
    key_file: Path | None = None,
    tools_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
    clock: Callable[[], float] | None = None,
    argv_prefix: Sequence[str] | None = None,
) -> McpServerBundle:
    """Create a configured SceneVoice MCPServer bundle confined to `workspace`."""
    all_protected = _merge_protected_files(protected_files, key_file, tools_file)
    for pf in all_protected:
        if key_file_overlap(workspace, pf):
            raise WorkspaceKeyFileError(KEY_FILE_MESSAGE)

    ws = McpWorkspace.open(workspace, key_file=key_file, tools_file=tools_file)
    try:
        for pf in all_protected:
            if key_file_overlap(ws.root, os.path.realpath(pf)):
                raise WorkspaceKeyFileError(KEY_FILE_MESSAGE)
        runner = McpRunner(
            workspace=ws.root,
            root_handle=ws.root_handle,
            environ=dict(os.environ) if environ is None else environ,
            key_file=key_file,
            tools_file=tools_file,
            argv_prefix=argv_prefix,
        )
    except BaseException:
        ws.close()
        raise

    store = ConfirmStore(clock=time.monotonic if clock is None else clock)
    server = MCPServer("scenevoice")
    deps = McpDeps(
        workspace=ws,
        protected_files=all_protected,
        runner=runner,
        confirm_store=store,
    )
    register_inspect_tools(server, deps)
    register_pipeline_tools(server, deps)
    register_synth_align_tools(server, deps)
    register_voices_tools(server, deps)
    register_voices_design_tools(server, deps)
    return McpServerBundle(server=server, runner=runner, confirm_store=store)
