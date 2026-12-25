"""Read-only inspection and workspace file MCP tools."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from scenevoice.runtime import WorkspaceError

from .tools_common import (
    McpDeps,
    fail_tool,
    parse_json_stdout,
    scrub_keys_status,
    scrub_tools_payload,
    validate_slug,
)
from .workspace import (
    validate_relative_path,
    workspace_list,
    workspace_read_text,
    workspace_write_script,
)

_READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
_LOCAL_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, open_world_hint=False, destructive_hint=True)


def register_inspect_tools(server: MCPServer, deps: McpDeps) -> None:
    """Register read-only inspection tools and `workspace_write_script`."""

    @server.tool(
        name="keys_status",
        description="Show which hosted API keys are saved (values and host file paths are never returned).",
        annotations=_READ_ONLY,
    )
    async def keys_status() -> dict[str, Any]:
        result = await deps.runner.run(["keys", "status"], mutating=False)
        payload = parse_json_stdout(deps, result, "keys status failed")
        if not isinstance(payload, dict):
            fail_tool(deps, "keys status returned unexpected payload")
        return scrub_keys_status(payload)

    @server.tool(
        name="tools_status",
        description="Show which local tools are present and their configured settings (host paths scrubbed).",
        annotations=_READ_ONLY,
    )
    async def tools_status() -> dict[str, Any]:
        result = await deps.runner.run(["tools", "status"], mutating=False)
        payload = parse_json_stdout(deps, result, "tools status failed")
        if not isinstance(payload, dict):
            fail_tool(deps, "tools status returned unexpected payload")
        return scrub_tools_payload(deps, payload)

    @server.tool(
        name="tools_check",
        description="Probe local tools (or a single named tool) for readiness (host paths scrubbed).",
        annotations=_READ_ONLY,
    )
    async def tools_check(tool: str | None = None) -> dict[str, Any]:
        argv = ["tools", "check"]
        if tool is not None:
            argv.append(f"--tool={tool}")
        result = await deps.runner.run(argv, mutating=False)
        payload = parse_json_stdout(deps, result, "tools check failed")
        if not isinstance(payload, dict):
            fail_tool(deps, "tools check returned unexpected payload")
        return scrub_tools_payload(deps, payload)

    @server.tool(
        name="voices_list",
        description="List saved voices in the per-user Voice Library.",
        annotations=_READ_ONLY,
    )
    async def voices_list() -> dict[str, Any]:
        result = await deps.runner.run(["voices", "list"], mutating=False)
        payload = parse_json_stdout(deps, result, "voices list failed")
        if not isinstance(payload, list):
            fail_tool(deps, "voices list returned unexpected payload")
        return {"voices": payload}

    @server.tool(
        name="voices_show",
        description="Show metadata for one saved voice by slug.",
        annotations=_READ_ONLY,
    )
    async def voices_show(slug: str) -> dict[str, Any]:
        validate_slug(deps, slug)
        result = await deps.runner.run(["voices", "show", slug], mutating=False)
        payload = parse_json_stdout(deps, result, f"voices show {slug} failed")
        if not isinstance(payload, dict):
            fail_tool(deps, f"voices show {slug} returned unexpected payload")
        return payload

    @server.tool(
        name="workspace_list",
        description="List safe regular files under a workspace-relative directory.",
        annotations=_READ_ONLY,
    )
    async def mcp_workspace_list(rel_dir: str = ".") -> dict[str, Any]:
        try:
            parts, _ = validate_relative_path(
                deps.workspace.root_handle,
                rel_dir,
                protected_files=deps.protected_files,
                allow_root=True,
            )
            rel = "/".join(parts) if parts else "."
            files = workspace_list(
                deps.workspace.root_handle,
                rel,
                protected_files=deps.protected_files,
            )
            return {"dir": rel, "files": files}
        except (WorkspaceError, FileNotFoundError, OSError) as exc:
            fail_tool(deps, str(exc))

    @server.tool(
        name="workspace_read_text",
        description="Read a UTF-8 .md, .json, or .csv file inside the workspace.",
        annotations=_READ_ONLY,
    )
    async def mcp_workspace_read_text(rel_path: str) -> dict[str, Any]:
        try:
            parts, _ = validate_relative_path(
                deps.workspace.root_handle,
                rel_path,
                protected_files=deps.protected_files,
            )
            rel = "/".join(parts)
            content = workspace_read_text(
                deps.workspace.root_handle,
                rel,
                protected_files=deps.protected_files,
            )
            return {"path": rel, "content": content}
        except (WorkspaceError, FileNotFoundError, OSError) as exc:
            fail_tool(deps, str(exc))

    @server.tool(
        name="workspace_write_script",
        description="Atomically write a UTF-8 .md script file inside the workspace.",
        annotations=_LOCAL_DESTRUCTIVE,
    )
    async def mcp_workspace_write_script(rel_path: str, content: str) -> dict[str, Any]:
        try:
            async with deps.runner.mutating_lock:
                rel = workspace_write_script(
                    deps.workspace.root_handle,
                    rel_path,
                    content,
                    protected_files=deps.protected_files,
                )
            return {"ok": True, "path": rel}
        except (WorkspaceError, OSError) as exc:
            fail_tool(deps, str(exc))
