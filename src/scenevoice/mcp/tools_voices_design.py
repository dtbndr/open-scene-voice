"""Voice Design MCP tools: voices_design and voices_save_design."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations

from scenevoice.runtime import WorkspaceError, write_file_atomic_safe

from .confirm import confirm_hosted_call
from .tools_common import (
    MAX_AUDIO_HASH_BYTES,
    McpDeps,
    check_key_present,
    combine_hashes,
    fail_tool,
    handle_confirm_outcome,
    parse_json_stdout,
    read_workspace_bytes_or_fail,
    sha256_bytes,
    stage_dir,
    validate_slug,
    verify_dir_for_cli,
    write_staged_file,
)
from .workspace import validate_writable_file_target

_OPEN_WORLD_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, open_world_hint=True, destructive_hint=True)


def _read_design_pick(deps: McpDeps, design_rel: str, pick: int) -> tuple[bytes, str, bytes, str]:
    """Safely read design.json and the picked preview WAV via dir_fd, returning (manifest_bytes, fname, wav_bytes, hash)."""
    manifest_rel = "design.json" if design_rel == "." else f"{design_rel}/design.json"
    _, manifest_bytes = read_workspace_bytes_or_fail(deps, manifest_rel)
    try:
        doc = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        fail_tool(deps, "design.json is not valid UTF-8 JSON")
    if not isinstance(doc, dict):
        fail_tool(deps, "design.json must be a JSON object")
    previews = doc.get("previews")
    if not isinstance(previews, list) or pick < 1 or pick > len(previews):
        fail_tool(deps, f"pick {pick} out of range for design.json previews")
    item = previews[pick - 1]
    fname = item.get("file") if isinstance(item, dict) else None
    if (
        not isinstance(fname, str)
        or not fname.strip()
        or "/" in fname
        or "\\" in fname
        or fname in (".", "..")
        or fname.lower() == "design.json"
        or Path(fname).name != fname
    ):
        fail_tool(deps, f"Invalid preview filename in design.json for pick {pick}")
    wav_rel = fname if design_rel == "." else f"{design_rel}/{fname}"
    _, wav_bytes = read_workspace_bytes_or_fail(deps, wav_rel, max_bytes=MAX_AUDIO_HASH_BYTES)
    digest = combine_hashes(
        [("manifest", sha256_bytes(manifest_bytes)), ("file", fname), ("wav", sha256_bytes(wav_bytes))]
    )
    return manifest_bytes, fname, wav_bytes, digest


def register_voices_design_tools(server: MCPServer, deps: McpDeps) -> None:
    """Register voices_design and voices_save_design."""

    @server.tool(
        name="voices_design",
        description="Design a reference voice via local-http (free) or elevenlabs (hosted confirmation required).",
        annotations=_OPEN_WORLD_DESTRUCTIVE,
    )
    async def voices_design(
        ctx: Context,
        prompt: str,
        provider: str = "local-http",
        slug: str | None = None,
        text: str | None = None,
        out_path: str | None = None,
        out_dir: str | None = None,
        save_remote: bool = False,
        name: str | None = None,
        model: str | None = None,
        force: bool = False,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        if provider not in ("local-http", "elevenlabs"):
            fail_tool(deps, f"Unsupported provider: {provider}")
        if slug is not None:
            validate_slug(deps, slug)

        def common_flags() -> list[str]:
            flags = [f"--provider={provider}", f"--prompt={prompt}", "--progress", "json"]
            if text is not None:
                flags.append(f"--text={text}")
            if name is not None:
                flags.append(f"--name={name}")
            if model is not None:
                flags.append(f"--model={model}")
            if force:
                flags.append("--force")
            return flags

        if provider == "local-http":
            if out_dir is not None:
                fail_tool(deps, "out_dir cannot be used with provider='local-http'")
            if save_remote:
                fail_tool(deps, "save_remote cannot be used with provider='local-http'")
            if slug is not None and out_path is not None:
                fail_tool(deps, "specify either slug or out_path, not both")
            if slug is None and out_path is None:
                fail_tool(deps, "specify either slug or out_path")
            if out_path is not None and name is not None:
                fail_tool(deps, "name cannot be used with out_path")
            if out_path is not None and force:
                fail_tool(deps, "force cannot be used with out_path")
            argv = ["voices", "design"]
            if slug is not None:
                argv.append(slug)
            if out_path is not None:
                try:
                    parts, _ = validate_writable_file_target(
                        deps.workspace.root_handle, out_path, protected_files=deps.protected_files
                    )
                except (WorkspaceError, OSError) as exc:
                    fail_tool(deps, str(exc))
                rel_out = "/".join(parts)
                with stage_dir(deps) as sdir:
                    staged_out = sdir / "preview.wav"
                    argv.extend(["--out", str(staged_out), *common_flags()])
                    async with deps.runner.mutating_lock:
                        try:
                            validate_writable_file_target(
                                deps.workspace.root_handle, rel_out, protected_files=deps.protected_files
                            )
                        except (WorkspaceError, OSError) as exc:
                            fail_tool(deps, str(exc))
                        res = await deps.runner.run(argv, mutating=False)
                        payload = parse_json_stdout(deps, res, "voices design failed")
                        try:
                            write_file_atomic_safe(
                                deps.workspace.root_handle, rel_out, staged_out.read_bytes(),
                                protected_files=deps.protected_files, create_parents=True,
                            )
                        except (WorkspaceError, OSError) as exc:
                            fail_tool(deps, str(exc))
                if isinstance(payload, dict):
                    payload["path"] = rel_out
                    return payload
                fail_tool(deps, "voices design returned unexpected payload")
            argv.extend(common_flags())
            res = await deps.runner.run(argv, mutating=True)
            payload = parse_json_stdout(deps, res, "voices design failed")
            if not isinstance(payload, dict):
                fail_tool(deps, "voices design returned unexpected payload")
            return payload

        if out_path is not None:
            fail_tool(deps, "out_path cannot be used with provider='elevenlabs' (use out_dir)")
        if slug is not None and out_dir is not None:
            fail_tool(deps, "specify either slug or out_dir, not both")
        if slug is None and out_dir is None:
            fail_tool(deps, "specify either slug or out_dir")
        if out_dir is not None and save_remote:
            fail_tool(deps, "save_remote cannot be used with out_dir")

        await check_key_present(deps, "ELEVENLABS_API_KEY")
        rel_out_dir: str | None = None
        logical_out_dir: Path | None = None
        if out_dir is not None:
            rel_out_dir, logical_out_dir = verify_dir_for_cli(deps, out_dir, must_exist=True)

        args_map = {
            "provider": provider, "prompt": prompt, "slug": slug, "text": text,
            "out_dir": rel_out_dir, "save_remote": save_remote, "name": name, "model": model, "force": force,
        }
        summary = {"command": "voices design", "provider": "elevenlabs", "hosted": True, "out_dir": rel_out_dir, "slug": slug}
        outcome = await confirm_hosted_call(
            ctx=ctx, store=deps.confirm_store, tool_name="voices_design", args=args_map,
            input_files_sha256=sha256_bytes(b"voices-design-inline"),
            message="Approve paid ElevenLabs Voice Design call?",
            summary=summary, confirm_token=confirm_token,
        )
        gate_resp = handle_confirm_outcome(deps, outcome)
        if gate_resp is not None:
            return gate_resp

        async with deps.runner.mutating_lock:
            if rel_out_dir is not None:
                _, logical_out_dir = verify_dir_for_cli(deps, rel_out_dir, must_exist=True)
            argv = ["voices", "design"]
            if slug is not None:
                argv.append(slug)
            if logical_out_dir is not None:
                argv.extend(["--out-dir", str(logical_out_dir)])
            if save_remote:
                argv.append("--save-remote")
            argv.extend(common_flags())
            res = await deps.runner.run(argv, mutating=False)
            payload = parse_json_stdout(deps, res, "voices design failed")
        if not isinstance(payload, dict):
            fail_tool(deps, "voices design returned unexpected payload")
        if rel_out_dir is not None and "dir" in payload:
            payload["dir"] = rel_out_dir
        return payload

    @server.tool(
        name="voices_save_design",
        description="Save a picked ElevenLabs Voice Design preview to the Voice Library (hosted confirmation required).",
        annotations=_OPEN_WORLD_DESTRUCTIVE,
    )
    async def voices_save_design(
        ctx: Context,
        slug: str,
        design_dir: str,
        pick: int,
        provider: str = "elevenlabs",
        name: str | None = None,
        force: bool = False,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        validate_slug(deps, slug)
        rel_dir, _ = verify_dir_for_cli(deps, design_dir, must_exist=True)
        manifest_bytes, fname, wav_bytes, toctou_hash = _read_design_pick(deps, rel_dir, pick)
        await check_key_present(deps, "ELEVENLABS_API_KEY")

        args_map = {"slug": slug, "design_dir": rel_dir, "pick": pick, "provider": provider, "name": name, "force": force}
        summary = {"command": "voices save-design", "provider": provider, "hosted": True, "slug": slug, "design_dir": rel_dir, "pick": pick}
        outcome = await confirm_hosted_call(
            ctx=ctx, store=deps.confirm_store, tool_name="voices_save_design", args=args_map,
            input_files_sha256=toctou_hash,
            message=f"Approve paid ElevenLabs save-design for '{slug}' (pick {pick})?",
            summary=summary, confirm_token=confirm_token,
        )
        gate_resp = handle_confirm_outcome(deps, outcome)
        if gate_resp is not None:
            return gate_resp

        async with deps.runner.mutating_lock:
            verify_dir_for_cli(deps, rel_dir, must_exist=True)
            _, _, _, cur_hash = _read_design_pick(deps, rel_dir, pick)
            if cur_hash != toctou_hash:
                fail_tool(deps, "voices_save_design aborted: design files changed after confirmation")
            try:
                with stage_dir(deps) as sdir:
                    write_staged_file(sdir, "design.json", manifest_bytes)
                    write_staged_file(sdir, fname, wav_bytes)
                    argv = ["voices", "save-design", slug, str(sdir), "--pick", str(pick), f"--provider={provider}", "--progress", "json"]
                    if name is not None:
                        argv.append(f"--name={name}")
                    if force:
                        argv.append("--force")
                    res = await deps.runner.run(argv, mutating=False)
            except OSError as exc:
                fail_tool(deps, str(exc))
        payload = parse_json_stdout(deps, res, "voices save-design failed")
        if not isinstance(payload, dict):
            fail_tool(deps, "voices save-design returned unexpected payload")
        return payload
