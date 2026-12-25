"""Dry-run preflighted MCP tools: synth, speak, and align."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import ToolAnnotations

from scenevoice.runtime import WorkspaceError, write_file_atomic_safe

from .confirm import confirm_hosted_call
from .tools_common import (
    McpDeps,
    audio_wavs_sha256,
    build_envelope,
    combine_hashes,
    fail_cli,
    fail_tool,
    fetch_voice_show_json,
    handle_confirm_outcome,
    optional_file_sha256,
    parse_json_stdout,
    read_workspace_bytes_or_fail,
    scrub_dry_run_payload,
    sha256_bytes,
    stage_dir,
    verify_dir_for_cli,
)
from .workspace import validate_writable_file_target

_OPEN_WORLD_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, open_world_hint=True, destructive_hint=True)


def _synth_argv(
    out_dir: Path,
    *,
    voice: str,
    model: str,
    instruction: str | None,
    scene: list[int] | None,
    strict_markup: bool,
    dry_run: bool,
) -> list[str]:
    argv = ["synth", "--out", str(out_dir), f"--voice={voice}", f"--model={model}"]
    if instruction is not None:
        argv.append(f"--instruction={instruction}")
    for s in scene or ():
        argv.extend(["--scene", str(s)])
    if strict_markup:
        argv.append("--strict-markup")
    argv.extend(["--dry-run"] if dry_run else ["--progress", "json"])
    return argv


def _speak_argv(
    staged_out: Path,
    *,
    voice: str,
    model: str,
    instruction: str | None,
    strict_markup: bool,
    dry_run: bool,
) -> list[str]:
    argv = ["speak", "-", "--out", str(staged_out), f"--voice={voice}", f"--model={model}"]
    if instruction is not None:
        argv.append(f"--instruction={instruction}")
    if strict_markup:
        argv.append("--strict-markup")
    argv.extend(["--dry-run"] if dry_run else ["--progress", "json"])
    return argv


async def _synth_toctou_hash(deps: McpDeps, plan_bytes: bytes, out_rel: str, voice: str) -> str:
    rec_rel = "synth_record.json" if out_rel == "." else f"{out_rel}/synth_record.json"
    parts = [("plan", sha256_bytes(plan_bytes)), ("record", optional_file_sha256(deps, rec_rel))]
    if voice.startswith("custom:"):
        _, v_hash = await fetch_voice_show_json(deps, voice.removeprefix("custom:"))
        parts.append(("voice", v_hash))
    return combine_hashes(parts)


async def _align_toctou_hash(deps: McpDeps, plan_bytes: bytes, pack_rel: str) -> str:
    rec_rel = "synth_record.json" if pack_rel == "." else f"{pack_rel}/synth_record.json"
    return combine_hashes(
        [
            ("plan", sha256_bytes(plan_bytes)),
            ("record", optional_file_sha256(deps, rec_rel)),
            ("audio", audio_wavs_sha256(deps, pack_rel)),
        ]
    )


async def _speak_toctou_hash(deps: McpDeps, voice: str) -> str:
    if voice.startswith("custom:"):
        _, v_hash = await fetch_voice_show_json(deps, voice.removeprefix("custom:"))
        return combine_hashes([("voice", v_hash)])
    return sha256_bytes(b"speak-inline")


def _dry_run_is_free(dry_payload: dict[str, Any]) -> bool:
    return not bool(dry_payload.get("hosted")) and int(dry_payload.get("hosted_requests", 0)) == 0


def register_synth_align_tools(server: MCPServer, deps: McpDeps) -> None:
    """Register synth, speak, and align tools."""

    @server.tool(
        name="synth",
        description="Synthesize scene WAVs from a plan into a workspace directory (with --dry-run preflight and hosted confirmation).",
        annotations=_OPEN_WORLD_DESTRUCTIVE,
    )
    async def synth(
        ctx: Context,
        plan_path: str,
        out_dir: str,
        voice: str,
        model: str,
        instruction: str | None = None,
        scene: list[int] | None = None,
        strict_markup: bool = False,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        rel_plan, plan_bytes = read_workspace_bytes_or_fail(deps, plan_path)
        rel_out, logical_out = verify_dir_for_cli(deps, out_dir, must_exist=False)
        dry_argv = _synth_argv(logical_out, voice=voice, model=model, instruction=instruction, scene=scene, strict_markup=strict_markup, dry_run=True)
        real_argv = _synth_argv(logical_out, voice=voice, model=model, instruction=instruction, scene=scene, strict_markup=strict_markup, dry_run=False)

        dry = scrub_dry_run_payload(deps, parse_json_stdout(deps, await deps.runner.run(dry_argv, mutating=False, stdin_bytes=plan_bytes), "synth dry-run failed"))
        dry["out_dir"] = rel_out
        if dry_run:
            return dry

        if _dry_run_is_free(dry) and confirm_token is None:
            async with deps.runner.mutating_lock:
                verify_dir_for_cli(deps, rel_out, must_exist=False)
                re_dry = scrub_dry_run_payload(deps, parse_json_stdout(deps, await deps.runner.run(dry_argv, mutating=False, stdin_bytes=plan_bytes), "synth dry-run failed"))
                re_dry["out_dir"] = rel_out
                if _dry_run_is_free(re_dry):
                    res = await deps.runner.run(real_argv, mutating=False, stdin_bytes=plan_bytes)
                    if res.returncode != 0:
                        fail_cli(deps, res, "synth failed")
                    return build_envelope(deps, "synth", res.stderr, target_key="out_dir", target_rel=rel_out)
                dry = re_dry

        toctou_hash = await _synth_toctou_hash(deps, plan_bytes, rel_out, voice)
        args_map = {
            "plan_path": rel_plan, "out_dir": rel_out, "voice": voice,
            "model": model, "instruction": instruction, "scene": scene, "strict_markup": strict_markup,
        }
        outcome = await confirm_hosted_call(
            ctx=ctx, store=deps.confirm_store, tool_name="synth", args=args_map,
            input_files_sha256=toctou_hash,
            message=f"Approve paid synth ({dry.get('provider')}, {dry.get('hosted_requests')} request(s))?",
            summary=dry, confirm_token=confirm_token,
        )
        gate_resp = handle_confirm_outcome(deps, outcome)
        if gate_resp is not None:
            return gate_resp

        async with deps.runner.mutating_lock:
            verify_dir_for_cli(deps, rel_out, must_exist=False)
            _, cur_plan_bytes = read_workspace_bytes_or_fail(deps, rel_plan)
            if await _synth_toctou_hash(deps, cur_plan_bytes, rel_out, voice) != toctou_hash:
                fail_tool(deps, "synth aborted: inputs changed after confirmation")
            re_dry = parse_json_stdout(deps, await deps.runner.run(dry_argv, mutating=False, stdin_bytes=plan_bytes), "synth dry-run failed")
            if (
                int(re_dry.get("hosted_requests", 0)) > int(dry.get("hosted_requests", 0))
                or re_dry.get("target_scenes") != dry.get("target_scenes")
                or re_dry.get("provider") != dry.get("provider")
            ):
                fail_tool(deps, "synth aborted: dry-run scope expanded after confirmation")
            res = await deps.runner.run(real_argv, mutating=False, stdin_bytes=plan_bytes)
            if res.returncode != 0:
                fail_cli(deps, res, "synth failed")
            return build_envelope(deps, "synth", res.stderr, target_key="out_dir", target_rel=rel_out)

    @server.tool(
        name="speak",
        description="Synthesize one short clip to a single workspace WAV file (with --dry-run preflight and hosted confirmation).",
        annotations=_OPEN_WORLD_DESTRUCTIVE,
    )
    async def speak(
        ctx: Context,
        text: str,
        out_path: str,
        voice: str,
        model: str,
        instruction: str | None = None,
        strict_markup: bool = False,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        try:
            parts, _ = validate_writable_file_target(
                deps.workspace.root_handle, out_path, protected_files=deps.protected_files
            )
        except (WorkspaceError, OSError) as exc:
            fail_tool(deps, str(exc))
        rel_out = "/".join(parts)
        text_bytes = text.encode("utf-8")

        async def run_speak_dry() -> dict[str, Any]:
            with stage_dir(deps) as sdir:
                argv = _speak_argv(sdir / "clip.wav", voice=voice, model=model, instruction=instruction, strict_markup=strict_markup, dry_run=True)
                payload = scrub_dry_run_payload(deps, parse_json_stdout(deps, await deps.runner.run(argv, mutating=False, stdin_bytes=text_bytes), "speak dry-run failed"))
            payload["out_path"] = rel_out
            return payload

        async def run_speak_real() -> dict[str, Any]:
            with stage_dir(deps) as sdir:
                staged_out = sdir / "clip.wav"
                argv = _speak_argv(staged_out, voice=voice, model=model, instruction=instruction, strict_markup=strict_markup, dry_run=False)
                res = await deps.runner.run(argv, mutating=False, stdin_bytes=text_bytes)
                if res.returncode != 0:
                    fail_cli(deps, res, "speak failed")
                try:
                    write_file_atomic_safe(
                        deps.workspace.root_handle, rel_out, staged_out.read_bytes(),
                        protected_files=deps.protected_files, create_parents=True,
                    )
                except (WorkspaceError, OSError) as exc:
                    fail_tool(deps, str(exc))
            return build_envelope(deps, "speak", res.stderr, target_key="out_path", target_rel=rel_out)

        dry = await run_speak_dry()
        if dry_run:
            return dry

        if _dry_run_is_free(dry) and confirm_token is None:
            async with deps.runner.mutating_lock:
                re_dry = await run_speak_dry()
                if _dry_run_is_free(re_dry):
                    try:
                        validate_writable_file_target(
                            deps.workspace.root_handle, rel_out, protected_files=deps.protected_files
                        )
                    except (WorkspaceError, OSError) as exc:
                        fail_tool(deps, str(exc))
                    return await run_speak_real()
                dry = re_dry

        toctou_hash = await _speak_toctou_hash(deps, voice)
        args_map = {"text": text, "out_path": rel_out, "voice": voice, "model": model, "instruction": instruction, "strict_markup": strict_markup}
        outcome = await confirm_hosted_call(
            ctx=ctx, store=deps.confirm_store, tool_name="speak", args=args_map,
            input_files_sha256=toctou_hash,
            message=f"Approve paid speak ({dry.get('provider')}, {dry.get('hosted_requests')} request(s))?",
            summary=dry, confirm_token=confirm_token,
        )
        gate_resp = handle_confirm_outcome(deps, outcome)
        if gate_resp is not None:
            return gate_resp

        async with deps.runner.mutating_lock:
            if await _speak_toctou_hash(deps, voice) != toctou_hash:
                fail_tool(deps, "speak aborted: voice metadata changed after confirmation")
            re_dry = await run_speak_dry()
            if int(re_dry.get("hosted_requests", 0)) > int(dry.get("hosted_requests", 0)) or re_dry.get("provider") != dry.get("provider"):
                fail_tool(deps, "speak aborted: dry-run scope expanded after confirmation")
            try:
                validate_writable_file_target(
                    deps.workspace.root_handle, rel_out, protected_files=deps.protected_files
                )
            except (WorkspaceError, OSError) as exc:
                fail_tool(deps, str(exc))
            return await run_speak_real()

    @server.tool(
        name="align",
        description="Write line_timings.json in a workspace pack directory (with --dry-run preflight and hosted confirmation).",
        annotations=_OPEN_WORLD_DESTRUCTIVE,
    )
    async def align(
        ctx: Context,
        plan_path: str,
        pack_dir: str,
        aligner: str | None = None,
        dry_run: bool = False,
        confirm_token: str | None = None,
    ) -> dict[str, Any]:
        rel_plan, plan_bytes = read_workspace_bytes_or_fail(deps, plan_path)
        rel_dir, logical_dir = verify_dir_for_cli(deps, pack_dir, must_exist=True)
        dry_argv = ["align", "--dry-run", *([f"--aligner={aligner}"] if aligner is not None else []), str(logical_dir)]
        real_argv = ["align", "--progress", "json", *([f"--aligner={aligner}"] if aligner is not None else []), str(logical_dir)]

        dry = scrub_dry_run_payload(deps, parse_json_stdout(deps, await deps.runner.run(dry_argv, mutating=False, stdin_bytes=plan_bytes), "align dry-run failed"))
        dry["dir"] = rel_dir
        if dry_run:
            return dry

        if _dry_run_is_free(dry) and confirm_token is None:
            async with deps.runner.mutating_lock:
                verify_dir_for_cli(deps, rel_dir, must_exist=True)
                re_dry = scrub_dry_run_payload(deps, parse_json_stdout(deps, await deps.runner.run(dry_argv, mutating=False, stdin_bytes=plan_bytes), "align dry-run failed"))
                re_dry["dir"] = rel_dir
                if _dry_run_is_free(re_dry):
                    res = await deps.runner.run(real_argv, mutating=False, stdin_bytes=plan_bytes)
                    if res.returncode != 0:
                        fail_cli(deps, res, "align failed")
                    return build_envelope(deps, "align", res.stderr, target_key="dir", target_rel=rel_dir)
                dry = re_dry

        toctou_hash = await _align_toctou_hash(deps, plan_bytes, rel_dir)
        args_map = {"plan_path": rel_plan, "pack_dir": rel_dir, "aligner": aligner}
        outcome = await confirm_hosted_call(
            ctx=ctx, store=deps.confirm_store, tool_name="align", args=args_map,
            input_files_sha256=toctou_hash,
            message=f"Approve paid align ({dry.get('hosted_requests')} hosted scene(s))?",
            summary=dry, confirm_token=confirm_token,
        )
        gate_resp = handle_confirm_outcome(deps, outcome)
        if gate_resp is not None:
            return gate_resp

        async with deps.runner.mutating_lock:
            verify_dir_for_cli(deps, rel_dir, must_exist=True)
            _, cur_plan_bytes = read_workspace_bytes_or_fail(deps, rel_plan)
            if await _align_toctou_hash(deps, cur_plan_bytes, rel_dir) != toctou_hash:
                fail_tool(deps, "align aborted: inputs changed after confirmation")
            re_dry = parse_json_stdout(deps, await deps.runner.run(dry_argv, mutating=False, stdin_bytes=plan_bytes), "align dry-run failed")
            if int(re_dry.get("hosted_requests", 0)) > int(dry.get("hosted_requests", 0)) or re_dry.get("hosted_scenes") != dry.get("hosted_scenes"):
                fail_tool(deps, "align aborted: dry-run scope expanded after confirmation")
            res = await deps.runner.run(real_argv, mutating=False, stdin_bytes=plan_bytes)
            if res.returncode != 0:
                fail_cli(deps, res, "align failed")
            return build_envelope(deps, "align", res.stderr, target_key="dir", target_rel=rel_dir)
