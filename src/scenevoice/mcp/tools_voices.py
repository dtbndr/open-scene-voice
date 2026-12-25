"""Voice Library MCP tools: voices_add, voices_upload, voices_unlink, voices_remove."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations

from .confirm import confirm_hosted_call
from .tools_common import (
    MAX_AUDIO_HASH_BYTES,
    McpDeps,
    check_key_present,
    fail_cli,
    fail_tool,
    fetch_voice_show_json,
    handle_confirm_outcome,
    parse_json_stdout,
    read_workspace_bytes_or_fail,
    stage_dir,
    validate_slug,
    write_staged_file,
)

_LOCAL_WRITE = ToolAnnotations(read_only_hint=False, open_world_hint=False)
_OPEN_WORLD_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, open_world_hint=True, destructive_hint=True)
_OPEN_WORLD_NON_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, open_world_hint=True, destructive_hint=False)


def register_voices_tools(server: MCPServer, deps: McpDeps) -> None:
    """Register voices_add, voices_upload, voices_unlink, and voices_remove."""

    @server.tool(
        name="voices_add",
        description="Add a workspace reference WAV to the local Voice Library.",
        annotations=_LOCAL_WRITE,
    )
    async def voices_add(
        slug: str,
        wav_path: str,
        name: str | None = None,
        transcript: str | None = None,
        source: str = "upload",
        design_prompt: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        validate_slug(deps, slug)
        rel_wav, wav_bytes = read_workspace_bytes_or_fail(deps, wav_path, max_bytes=MAX_AUDIO_HASH_BYTES)
        try:
            with stage_dir(deps) as sdir:
                staged_wav = write_staged_file(sdir, Path(rel_wav).name or "ref.wav", wav_bytes)
                argv = ["voices", "add", slug, str(staged_wav), f"--source={source}"]
                if name is not None:
                    argv.append(f"--name={name}")
                if transcript is not None:
                    argv.append(f"--transcript={transcript}")
                if design_prompt is not None:
                    argv.append(f"--design-prompt={design_prompt}")
                if force:
                    argv.append("--force")
                result = await deps.runner.run(argv, mutating=True)
        except OSError as exc:
            fail_tool(deps, str(exc))
        payload = parse_json_stdout(deps, result, "voices add failed")
        if not isinstance(payload, dict):
            fail_tool(deps, "voices add returned unexpected payload")
        return payload

    @server.tool(
        name="voices_upload",
        description="Upload a local voice to ElevenLabs Instant Voice Cloning (hosted confirmation required).",
        annotations=_OPEN_WORLD_NON_DESTRUCTIVE,
    )
    async def voices_upload(
        ctx: Context,
        slug: str,
        provider: str = "elevenlabs",
        name: str | None = None,
        remove_background_noise: bool = False,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        validate_slug(deps, slug)
        await check_key_present(deps, "ELEVENLABS_API_KEY")
        doc, voice_hash = await fetch_voice_show_json(deps, slug)
        if doc.get("elevenlabs") is not None:
            fail_tool(deps, f"Voice '{slug}' is already linked to ElevenLabs")

        args_map = {"slug": slug, "provider": provider, "name": name, "remove_background_noise": remove_background_noise}
        summary = {"command": "voices upload", "provider": provider, "hosted": True, "slug": slug}
        outcome = await confirm_hosted_call(
            ctx=ctx, store=deps.confirm_store, tool_name="voices_upload", args=args_map,
            input_files_sha256=voice_hash,
            message=f"Approve paid ElevenLabs voice upload for '{slug}'?",
            summary=summary, confirm_token=confirm_token,
        )
        gate_resp = handle_confirm_outcome(deps, outcome)
        if gate_resp is not None:
            return gate_resp

        async with deps.runner.mutating_lock:
            cur_doc, cur_hash = await fetch_voice_show_json(deps, slug)
            if cur_hash != voice_hash or cur_doc.get("elevenlabs") is not None:
                fail_tool(deps, "voices_upload aborted: voice state changed after confirmation")
            argv = ["voices", "upload", slug, f"--provider={provider}", "--progress", "json"]
            if name is not None:
                argv.append(f"--name={name}")
            if remove_background_noise:
                argv.append("--remove-background-noise")
            res = await deps.runner.run(argv, mutating=False)
        payload = parse_json_stdout(deps, res, "voices upload failed")
        if not isinstance(payload, dict):
            fail_tool(deps, "voices upload returned unexpected payload")
        return payload

    @server.tool(
        name="voices_unlink",
        description="Unlink a voice from ElevenLabs (hosted confirmation required when delete_remote=True).",
        annotations=_OPEN_WORLD_DESTRUCTIVE,
    )
    async def voices_unlink(
        ctx: Context,
        slug: str,
        provider: str = "elevenlabs",
        delete_remote: bool = False,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        validate_slug(deps, slug)
        if not delete_remote:
            res = await deps.runner.run(
                ["voices", "unlink", slug, f"--provider={provider}", "--progress", "json"], mutating=True
            )
            payload = parse_json_stdout(deps, res, "voices unlink failed")
            if not isinstance(payload, dict):
                fail_tool(deps, "voices unlink returned unexpected payload")
            return payload

        await check_key_present(deps, "ELEVENLABS_API_KEY")
        doc, voice_hash = await fetch_voice_show_json(deps, slug)
        if doc.get("elevenlabs") is None:
            fail_tool(deps, f"Voice '{slug}' is not linked to ElevenLabs")

        args_map = {"slug": slug, "provider": provider, "delete_remote": True}
        summary = {"command": "voices unlink", "provider": provider, "hosted": True, "slug": slug, "delete_remote": True}
        outcome = await confirm_hosted_call(
            ctx=ctx, store=deps.confirm_store, tool_name="voices_unlink", args=args_map,
            input_files_sha256=voice_hash,
            message=f"Approve deleting remote ElevenLabs voice for '{slug}'?",
            summary=summary, confirm_token=confirm_token,
        )
        gate_resp = handle_confirm_outcome(deps, outcome)
        if gate_resp is not None:
            return gate_resp

        async with deps.runner.mutating_lock:
            cur_doc, cur_hash = await fetch_voice_show_json(deps, slug)
            if cur_hash != voice_hash or cur_doc.get("elevenlabs") is None:
                fail_tool(deps, "voices_unlink aborted: voice state changed after confirmation")
            res = await deps.runner.run(
                ["voices", "unlink", slug, f"--provider={provider}", "--delete-remote", "--progress", "json"],
                mutating=False,
            )
        payload = parse_json_stdout(deps, res, "voices unlink failed")
        if not isinstance(payload, dict):
            fail_tool(deps, "voices unlink returned unexpected payload")
        return payload

    @server.tool(
        name="voices_remove",
        description="Remove a voice from the Voice Library (hosted confirmation required when delete_remote=True).",
        annotations=_OPEN_WORLD_DESTRUCTIVE,
    )
    async def voices_remove(
        ctx: Context,
        slug: str,
        delete_remote: bool = False,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        validate_slug(deps, slug)
        if not delete_remote:
            res = await deps.runner.run(["voices", "remove", slug, "--progress", "json"], mutating=True)
            if res.returncode != 0:
                fail_cli(deps, res, "voices remove failed")
            return {"ok": True, "slug": slug, "deleted_remote": False}

        await check_key_present(deps, "ELEVENLABS_API_KEY")
        doc, voice_hash = await fetch_voice_show_json(deps, slug)
        if doc.get("elevenlabs") is None:
            fail_tool(deps, f"Voice '{slug}' is not linked to ElevenLabs")

        args_map = {"slug": slug, "delete_remote": True}
        summary = {"command": "voices remove", "provider": "elevenlabs", "hosted": True, "slug": slug, "delete_remote": True}
        outcome = await confirm_hosted_call(
            ctx=ctx, store=deps.confirm_store, tool_name="voices_remove", args=args_map,
            input_files_sha256=voice_hash,
            message=f"Approve deleting remote ElevenLabs voice and removing '{slug}'?",
            summary=summary, confirm_token=confirm_token,
        )
        gate_resp = handle_confirm_outcome(deps, outcome)
        if gate_resp is not None:
            return gate_resp

        async with deps.runner.mutating_lock:
            cur_doc, cur_hash = await fetch_voice_show_json(deps, slug)
            if cur_hash != voice_hash or cur_doc.get("elevenlabs") is None:
                fail_tool(deps, "voices_remove aborted: voice state changed after confirmation")
            res = await deps.runner.run(
                ["voices", "remove", slug, "--delete-remote", "--progress", "json"], mutating=False
            )
            if res.returncode != 0:
                fail_cli(deps, res, "voices remove failed")
        return {"ok": True, "slug": slug, "deleted_remote": True}
