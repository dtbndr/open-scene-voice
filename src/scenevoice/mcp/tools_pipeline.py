"""Pipeline MCP tools: plan, pack, and beats."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations

from scenevoice.runtime import WorkspaceError, write_file_atomic_safe

from .confirm import confirm_hosted_call
from .tools_common import (
    McpDeps,
    build_envelope,
    check_key_present,
    fail_cli,
    fail_tool,
    handle_confirm_outcome,
    parse_json_stdout,
    read_workspace_bytes_or_fail,
    sha256_bytes,
    stage_dir,
    verify_dir_for_cli,
    write_staged_file,
)
from .workspace import validate_relative_path, workspace_write_json

_LOCAL_WRITE = ToolAnnotations(read_only_hint=False, open_world_hint=False)
_OPEN_WORLD_NON_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, open_world_hint=True, destructive_hint=False)


def register_pipeline_tools(server: MCPServer, deps: McpDeps) -> None:
    """Register plan, pack, and beats tools."""

    @server.tool(
        name="plan",
        description="Validate a workspace script and produce a scene plan JSON (optionally saving to a .json path).",
        annotations=_LOCAL_WRITE,
    )
    async def plan(script_path: str, out_plan_path: str | None = None) -> dict[str, Any]:
        rel_script, script_bytes = read_workspace_bytes_or_fail(deps, script_path)
        if out_plan_path is not None:
            try:
                parts, _ = validate_relative_path(
                    deps.workspace.root_handle, out_plan_path, protected_files=deps.protected_files
                )
            except (WorkspaceError, OSError) as exc:
                fail_tool(deps, str(exc))
            if Path(parts[-1]).suffix.lower() != ".json":
                fail_tool(deps, "out_plan_path must end with .json")

        try:
            with stage_dir(deps) as sdir:
                staged = write_staged_file(sdir, Path(rel_script).name or "script.md", script_bytes)
                result = await deps.runner.run(["plan", "--progress", "json", str(staged)], mutating=False)
        except OSError as exc:
            fail_tool(deps, str(exc))
        parsed = parse_json_stdout(deps, result, "plan failed")
        if out_plan_path is not None:
            try:
                async with deps.runner.mutating_lock:
                    rel_out = workspace_write_json(
                        deps.workspace.root_handle,
                        out_plan_path,
                        json.dumps(parsed, indent=2, ensure_ascii=False) + "\n",
                        protected_files=deps.protected_files,
                    )
            except (WorkspaceError, OSError) as exc:
                fail_tool(deps, str(exc))
            return {"ok": True, "command": "plan", "plan": parsed, "out_plan_path": rel_out}
        return {"ok": True, "command": "plan", "plan": parsed}

    @server.tool(
        name="pack",
        description="Write scene_manifest.csv (and optional editor timeline) in a workspace pack directory.",
        annotations=_LOCAL_WRITE,
    )
    async def pack(plan_path: str, pack_dir: str, editor: str | None = None) -> dict[str, Any]:
        _, plan_bytes = read_workspace_bytes_or_fail(deps, plan_path)
        async with deps.runner.mutating_lock:
            rel_dir, logical_dir = verify_dir_for_cli(deps, pack_dir, must_exist=True)
            argv = ["pack", "--progress", "json"]
            if editor is not None:
                argv.extend(["--editor", editor])
            argv.append(str(logical_dir))
            result = await deps.runner.run(argv, mutating=False, stdin_bytes=plan_bytes)
        if result.returncode != 0:
            fail_cli(deps, result, "pack failed")
        return build_envelope(deps, "pack", result.stderr, target_key="dir", target_rel=rel_dir)

    @server.tool(
        name="beats",
        description="Split a workspace script's scenes into visual beats via one hosted OpenRouter call (never overwrites).",
        annotations=_OPEN_WORLD_NON_DESTRUCTIVE,
    )
    async def beats(
        ctx: Context,
        script_path: str,
        out_path: str,
        model: str,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        rel_script, script_bytes = read_workspace_bytes_or_fail(deps, script_path)
        try:
            out_parts, logical_out = validate_relative_path(
                deps.workspace.root_handle, out_path, protected_files=deps.protected_files
            )
            rel_out = "/".join(out_parts)
            try:
                os.lstat(logical_out)
            except FileNotFoundError:
                pass
            else:
                fail_tool(deps, f"Output file already exists: {rel_out}")
        except (WorkspaceError, OSError) as exc:
            fail_tool(deps, str(exc))

        await check_key_present(deps, "OPENROUTER_API_KEY")
        script_hash = sha256_bytes(script_bytes)
        args_map = {"script_path": rel_script, "out_path": rel_out, "model": model}
        summary = {"command": "beats", "provider": "openrouter", "model": model, "hosted": True, "hosted_requests": 1, "out_path": rel_out}
        outcome = await confirm_hosted_call(
            ctx=ctx, store=deps.confirm_store, tool_name="beats", args=args_map,
            input_files_sha256=script_hash,
            message=f"Approve paid OpenRouter beats call using {model}?",
            summary=summary, confirm_token=confirm_token,
        )
        gate_resp = handle_confirm_outcome(deps, outcome)
        if gate_resp is not None:
            return gate_resp

        async with deps.runner.mutating_lock:
            try:
                os.lstat(logical_out)
            except FileNotFoundError:
                pass
            except OSError as exc:
                fail_tool(deps, str(exc))
            else:
                fail_tool(deps, f"Output file already exists: {rel_out}")
            _, cur_bytes = read_workspace_bytes_or_fail(deps, rel_script)
            if sha256_bytes(cur_bytes) != script_hash:
                fail_tool(deps, "beats aborted: script changed after confirmation")
            try:
                with stage_dir(deps) as sdir:
                    staged_script = write_staged_file(sdir, Path(rel_script).name or "script.md", script_bytes)
                    staged_out = sdir / "beats.json"
                    res = await deps.runner.run(
                        ["beats", "--progress", "json", f"--model={model}", "--out", str(staged_out), str(staged_script)],
                        mutating=False,
                    )
                    if staged_out.is_file():
                        write_file_atomic_safe(
                            deps.workspace.root_handle, rel_out, staged_out.read_bytes(),
                            protected_files=deps.protected_files, create_parents=True, exclusive=True,
                        )
            except (WorkspaceError, OSError) as exc:
                fail_tool(deps, str(exc))
            if res.returncode != 0:
                fail_cli(deps, res, "beats failed")
            return build_envelope(deps, "beats", res.stderr, target_key="out_path", target_rel=rel_out)
