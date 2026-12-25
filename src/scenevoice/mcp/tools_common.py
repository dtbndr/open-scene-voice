"""Shared helpers for SceneVoice MCP tool handlers."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from mcp.server.mcpserver.exceptions import ToolError

from scenevoice.runtime import CliResult, WorkspaceError, read_regular_bytes_safe

from .confirm import ConfirmOutcome, ConfirmStore
from .runner import McpRunner
from .workspace import (
    MAX_TEXT_BYTES,
    McpWorkspace,
    validate_relative_path,
    verify_workspace_tree,
    workspace_list,
    workspace_sha256_files,
)

MAX_AUDIO_HASH_BYTES = 256 * 1024 * 1024
_LOOPBACK_PREFIXES = ("http://127.0.0.1", "http://localhost", "http://[::1]")


@dataclass(frozen=True)
class McpDeps:
    """Shared server dependencies passed to tool registration modules."""

    workspace: McpWorkspace
    protected_files: tuple[Path, ...]
    runner: McpRunner
    confirm_store: ConfirmStore


def fail_tool(deps: McpDeps, message: str) -> NoReturn:
    """Raise a scrubbed ToolError."""
    raise ToolError(deps.runner.scrub(message))


def fail_cli(deps: McpDeps, result: CliResult, fallback: str) -> NoReturn:
    """Raise a scrubbed ToolError from a failed CLI invocation."""
    if result.timed_out:
        fail_tool(deps, f"{fallback}: command timed out")
    detail = ""
    if result.stderr.strip():
        msgs: list[str] = []
        for ln in (s.strip() for s in result.stderr.splitlines() if s.strip()):
            try:
                ev = json.loads(ln)
            except json.JSONDecodeError:
                msgs.append(ln)
            else:
                msgs.append(ev["message"] if isinstance(ev, dict) and isinstance(ev.get("message"), str) else ln)
        detail = "; ".join(msgs[-3:])
    elif result.stdout.strip():
        detail = result.stdout.strip().splitlines()[-1]
    fail_tool(deps, detail or fallback)


def parse_json_stdout(deps: McpDeps, result: CliResult, fallback: str) -> Any:
    """Ensure CLI succeeded and parse stdout as JSON."""
    if result.returncode != 0:
        fail_cli(deps, result, fallback)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        fail_tool(deps, f"{fallback}: invalid JSON output from CLI")


@contextmanager
def stage_dir(deps: McpDeps) -> Iterator[Path]:
    """Create a private 0700 per-request staging directory inside launch_dir and remove it in finally."""
    path = Path(tempfile.mkdtemp(prefix="req-", dir=deps.runner.launch_dir))
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def write_staged_file(directory: Path, filename: str, data: bytes) -> Path:
    """Write verified bytes to a private 0600 file inside a per-request staging dir."""
    target = directory / filename
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    return target


def scrub_keys_status(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Omit host key_file path from `keys status` output."""
    return {"keys": dict(payload.get("keys", {}))}


def scrub_dry_run_payload(deps: McpDeps, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Scrub host paths from `notes` in a `--dry-run` JSON payload."""
    cleaned = dict(payload)
    notes = cleaned.get("notes")
    if isinstance(notes, list):
        cleaned["notes"] = [deps.runner.scrub(n) if isinstance(n, str) else n for n in notes]
    return cleaned


def validate_slug(deps: McpDeps, slug: str) -> None:
    """Reject blank or leading-'-' voice slugs before CLI dispatch."""
    if not slug.strip() or slug.startswith("-"):
        fail_tool(deps, "Invalid voice slug: must be non-blank and must not start with '-'")


def _is_loopback_url(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(_LOOPBACK_PREFIXES)


def _scrub_host_strings(deps: McpDeps, text: str, host_paths: Sequence[str]) -> str:
    cleaned = deps.runner.scrub(text)
    for hp in sorted({p for p in host_paths if p and len(p) > 1}, key=len, reverse=True):
        cleaned = cleaned.replace(hp, "<local-path>")
    return cleaned


def scrub_tools_payload(deps: McpDeps, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Omit/scrub host filesystem paths from tools status/check while preserving loopback URLs."""
    host_paths: list[str] = [payload["path"]] if isinstance(payload.get("path"), str) else []
    raw_tools, raw_settings = payload.get("tools", []), payload.get("settings", [])
    for entry in raw_tools:
        if isinstance(entry, Mapping):
            if isinstance(entry.get("path"), str) and not _is_loopback_url(entry["path"]):
                host_paths.append(entry["path"])
            cm = entry.get("custom_model")
            if isinstance(cm, Mapping) and isinstance(cm.get("path"), str):
                host_paths.append(cm["path"])
    for setting in raw_settings:
        if isinstance(setting, Mapping) and setting.get("name") == "SCENEVOICE_LOCAL_TTS_MODEL":
            if isinstance(setting.get("value"), str) and setting["value"]:
                host_paths.append(setting["value"])

    clean_tools: list[dict[str, Any]] = []
    for entry in raw_tools:
        if not isinstance(entry, Mapping):
            continue
        item = dict(entry)
        if item.get("path") is not None and not _is_loopback_url(item["path"]):
            item["path"] = None
        for key in ("message", "custom_error"):
            if isinstance(item.get(key), str):
                item[key] = _scrub_host_strings(deps, item[key], host_paths)
        if isinstance(item.get("custom_model"), Mapping):
            item["custom_model"] = {k: v for k, v in item["custom_model"].items() if k != "path"}
        clean_tools.append(item)

    clean_settings: list[dict[str, Any]] = []
    for setting in raw_settings:
        if not isinstance(setting, Mapping):
            continue
        s_item = dict(setting)
        if s_item.get("name") == "SCENEVOICE_LOCAL_TTS_MODEL":
            if s_item.get("value"):
                s_item["redacted"] = True
            s_item["value"] = None
        clean_settings.append(s_item)
    return {"tools": clean_tools, "settings": clean_settings}


def parse_progress_ndjson(deps: McpDeps, stderr: str) -> tuple[str | None, list[str]]:
    """Parse `--progress json` NDJSON stderr lines into (summary, notes)."""
    summary: str | None = None
    notes: list[str] = []
    for line in (s.strip() for s in stderr.splitlines() if s.strip()):
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or not isinstance(obj.get("message"), str):
            continue
        scrubbed = deps.runner.scrub(obj["message"])
        if obj.get("event") == "note":
            notes.append(scrubbed)
        elif obj.get("event") == "ok":
            summary = scrubbed
    return summary, notes


def build_envelope(
    deps: McpDeps, command: str, stderr: str, *, target_key: str, target_rel: str
) -> dict[str, Any]:
    """Build structured JSON success envelope for stderr-only CLI commands."""
    summary, notes = parse_progress_ndjson(deps, stderr)
    return {"ok": True, "command": command, "summary": summary or f"{command} completed", "notes": notes, target_key: target_rel}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def combine_hashes(parts: Sequence[tuple[str, str]]) -> str:
    h = hashlib.sha256()
    for label, value in parts:
        h.update(f"{label}\0{value}\0".encode())
    return h.hexdigest()


def verify_dir_for_cli(deps: McpDeps, rel_dir: str, *, must_exist: bool) -> tuple[str, Path]:
    """Validate workspace-relative dir, verify root identity, and verify tree if it exists."""
    try:
        parts, logical = validate_relative_path(
            deps.workspace.root_handle, rel_dir, protected_files=deps.protected_files, allow_root=True
        )
        rel = "/".join(parts) if parts else "."
        deps.workspace.root_handle.verify_identity()
        try:
            os.lstat(logical)
        except FileNotFoundError:
            if must_exist:
                fail_tool(deps, f"Directory does not exist: {rel}")
            return rel, logical
        verify_workspace_tree(deps.workspace.root_handle, rel, protected_files=deps.protected_files)
        return rel, logical
    except (WorkspaceError, OSError) as exc:
        fail_tool(deps, str(exc))


def read_workspace_bytes_or_fail(deps: McpDeps, rel_path: str, *, max_bytes: int = MAX_TEXT_BYTES) -> tuple[str, bytes]:
    """Validate and safely read a regular workspace file via dir_fd."""
    try:
        parts, _ = validate_relative_path(deps.workspace.root_handle, rel_path, protected_files=deps.protected_files)
        rel = "/".join(parts)
        return rel, read_regular_bytes_safe(deps.workspace.root_handle, rel, max_bytes, protected_files=deps.protected_files)
    except (WorkspaceError, FileNotFoundError, OSError) as exc:
        fail_tool(deps, str(exc))


def optional_file_sha256(deps: McpDeps, rel_path: str) -> str:
    """Return SHA-256 of an optional workspace file or '<absent>' if missing; fail closed on unsafe file."""
    try:
        parts, _ = validate_relative_path(deps.workspace.root_handle, rel_path, protected_files=deps.protected_files)
        try:
            data = read_regular_bytes_safe(
                deps.workspace.root_handle, "/".join(parts), MAX_TEXT_BYTES, protected_files=deps.protected_files
            )
        except FileNotFoundError:
            return "<absent>"
        return sha256_bytes(data)
    except (WorkspaceError, OSError) as exc:
        fail_tool(deps, str(exc))


def audio_wavs_sha256(deps: McpDeps, pack_rel: str) -> str:
    """Return deterministic SHA-256 over sorted pack_dir/audio/*.wav files using dir_fd."""
    audio_rel = "audio" if pack_rel == "." else f"{pack_rel}/audio"
    try:
        files = workspace_list(deps.workspace.root_handle, audio_rel, protected_files=deps.protected_files)
    except FileNotFoundError:
        return "<no-audio>"
    except (WorkspaceError, OSError) as exc:
        fail_tool(deps, str(exc))
    wavs = sorted(f for f in files if f.lower().endswith(".wav"))
    if not wavs:
        return "<no-audio>"
    try:
        return workspace_sha256_files(
            deps.workspace.root_handle, wavs, protected_files=deps.protected_files
        )
    except (WorkspaceError, OSError) as exc:
        fail_tool(deps, str(exc))


async def check_key_present(deps: McpDeps, key_name: str) -> None:
    """Verify a hosted API key is configured via `keys status` before eliciting confirmation."""
    payload = parse_json_stdout(deps, await deps.runner.run(["keys", "status"], mutating=False), "keys status failed")
    keys_map = payload.get("keys", {}) if isinstance(payload, dict) else {}
    entry = keys_map.get(key_name, {}) if isinstance(keys_map, dict) else {}
    if not (isinstance(entry, dict) and bool(entry.get("saved"))):
        fail_tool(deps, f"{key_name} is not configured; save it with `scenevoice keys set {key_name}`")


async def fetch_voice_show_json(deps: McpDeps, slug: str) -> tuple[dict[str, Any], str]:
    """Run `voices show <slug>` and return (record_dict, canonical_sha256)."""
    doc = parse_json_stdout(deps, await deps.runner.run(["voices", "show", slug], mutating=False), f"voices show {slug} failed")
    if not isinstance(doc, dict):
        fail_tool(deps, f"voices show {slug} returned unexpected payload")
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return doc, sha256_bytes(canonical)


def handle_confirm_outcome(deps: McpDeps, outcome: ConfirmOutcome) -> dict[str, Any] | None:
    """Return None when approved, confirmation_required payload when fallback, or raise ToolError on abort."""
    if outcome.status == "approved":
        return None
    if outcome.status == "confirmation_required":
        prompt = outcome.message or "Confirm this paid call before proceeding."
        instruction = (
            f"{prompt} Ask the user to approve this paid operation, then retry the same tool call "
            "with the exact same arguments and this confirm_token."
        )
        return {
            "status": "confirmation_required",
            "message": deps.runner.scrub(instruction),
            "confirm_token": outcome.confirm_token,
            "summary": outcome.summary,
            "expires_in_seconds": outcome.expires_in_seconds,
        }
    fail_tool(deps, outcome.reason or "Paid call aborted.")
