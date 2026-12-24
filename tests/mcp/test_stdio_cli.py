"""Real stdio subprocess tests for `scenevoice mcp [--workspace DIR]` (P0/P1 rules and security criteria)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest

_FORBIDDEN_TOOLS = frozenset({"keys_set", "keys_remove", "tools_set", "tools_remove"})


def _base_env(tmp_path: Path, **overrides: str | None) -> dict[str, str]:
    """Isolated subprocess environment with key/tools files safely outside any workspace by default."""
    cfg_dir = tmp_path / "safe_cfg"
    cfg_dir.mkdir(exist_ok=True)
    env = dict(os.environ)
    for var in (
        "SCENEVOICE_WORKSPACE",
        "SCENEVOICE_KEYS_FILE",
        "SCENEVOICE_TOOLS_FILE",
        "SCENEVOICE_VOICES_DIR",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "ELEVENLABS_API_KEY",
        "OPENROUTER_API_KEY",
        "DEEPGRAM_API_KEY",
    ):
        env.pop(var, None)
    env["SCENEVOICE_KEYS_FILE"] = str(cfg_dir / "keys.env")
    env["SCENEVOICE_TOOLS_FILE"] = str(cfg_dir / "tools.env")
    env["SCENEVOICE_VOICES_DIR"] = str(cfg_dir / "voices")
    for k, v in overrides.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    if "HOME" in overrides and overrides["HOME"] is not None:
        env["USERPROFILE"] = overrides["HOME"]
        env.pop("HOMEDRIVE", None)
        env.pop("HOMEPATH", None)
    return env


def _jsonrpc_session(
    args: list[str],
    requests: list[dict[str, Any]],
    *,
    env: dict[str, str],
    cwd: Path | None = None,
    timeout: float = 20.0,
) -> tuple[int, bytes, bytes, list[dict[str, Any]]]:
    """Run `scenevoice mcp` over real stdio pipes, keeping stdin open until all responses arrive."""
    expected_ids = {msg["id"] for msg in requests if "id" in msg}
    proc = subprocess.Popen(
        [sys.executable, "-m", "scenevoice", "mcp", *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=str(cwd) if cwd is not None else None,
    )
    raw_lines: list[bytes] = []
    frames: list[dict[str, Any]] = []
    try:
        assert proc.stdin is not None and proc.stdout is not None
        for msg in requests:
            proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        proc.stdin.flush()

        seen_ids: set[Any] = set()
        while seen_ids < expected_ids:
            line = proc.stdout.readline()
            if not line:
                break
            raw_lines.append(line)
            if line.strip():
                frame = json.loads(line.decode("utf-8"))
                frames.append(frame)
                if "id" in frame:
                    seen_ids.add(frame["id"])

        proc.stdin.close()
        rest_out = proc.stdout.read()
        raw_err = proc.stderr.read() if proc.stderr is not None else b""
        proc.wait(timeout=timeout)
        if rest_out:
            for extra in rest_out.splitlines(keepends=True):
                raw_lines.append(extra)
                if extra.strip():
                    frames.append(json.loads(extra.decode("utf-8")))
        return proc.returncode, b"".join(raw_lines), raw_err, frames
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def _init_messages() -> list[dict[str, Any]]:
    return [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "stdio-test", "version": "0.1.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
    ]


def _tool_result_payload(frame: dict[str, Any]) -> dict[str, Any]:
    result = frame["result"]
    assert result.get("isError") is not True, f"unexpected tool error: {result}"
    if "structuredContent" in result and isinstance(result["structuredContent"], dict):
        return result["structuredContent"]
    text = result["content"][0]["text"]
    return json.loads(text)


# ---------------------------------------------------------------------------
# Contract 1: Workspace resolution precedence and invalid-path rejection
# ---------------------------------------------------------------------------


def test_p0_startup_workspace_precedence_and_relative_tilde_rejection(tmp_path: Path) -> None:
    """P0 (read/write outside workspace): --workspace > SCENEVOICE_WORKSPACE > default; relative/~ rejected."""
    ws_flag = tmp_path / "ws_flag"
    ws_env = tmp_path / "ws_env"
    fake_home = tmp_path / "fake_home"
    ws_default = fake_home / "Documents" / "SceneVoice"
    for d, marker in ((ws_flag, "from_flag.md"), (ws_env, "from_env.md"), (ws_default, "from_default.md")):
        d.mkdir(parents=True, exist_ok=True)
        (d / marker).write_text("hello\n", encoding="utf-8")

    list_req = [
        *_init_messages(),
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "workspace_list", "arguments": {}}},
    ]

    # 1. --workspace beats SCENEVOICE_WORKSPACE
    env1 = _base_env(tmp_path, SCENEVOICE_WORKSPACE=str(ws_env), HOME=str(fake_home))
    code, _, err, frames = _jsonrpc_session(["--workspace", str(ws_flag)], list_req, env=env1)
    assert code == 0, err.decode("utf-8", errors="replace")
    by_id = {f["id"]: f for f in frames if "id" in f}
    assert "from_flag.md" in _tool_result_payload(by_id[2])["files"]

    # 2. SCENEVOICE_WORKSPACE beats default
    code, _, err, frames = _jsonrpc_session([], list_req, env=env1)
    assert code == 0, err.decode("utf-8", errors="replace")
    by_id = {f["id"]: f for f in frames if "id" in f}
    assert "from_env.md" in _tool_result_payload(by_id[2])["files"]

    # 3. Default workspace (HOME/Documents/SceneVoice) when both unset
    env_default = _base_env(tmp_path, HOME=str(fake_home))
    code, _, err, frames = _jsonrpc_session([], list_req, env=env_default)
    assert code == 0, err.decode("utf-8", errors="replace")
    by_id = {f["id"]: f for f in frames if "id" in f}
    assert "from_default.md" in _tool_result_payload(by_id[2])["files"]

    # 4. Relative and tilde --workspace rejected with exit 1, stderr message, zero stdout bytes
    for bad in ("relative/workspace", "~/SceneVoice", ""):
        proc = subprocess.run(
            [sys.executable, "-m", "scenevoice", "mcp", "--workspace", bad],
            input=b"",
            capture_output=True,
            env=env_default,
            timeout=15.0,
        )
        assert proc.returncode == 1, f"expected exit 1 for --workspace={bad!r}, got {proc.returncode}"
        assert proc.stdout == b""
        assert proc.stderr.strip() != b""


@pytest.mark.parametrize(
    "case",
    [
        "p0-key-leak-key-file-lexical",
        "p0-key-leak-key-file-symlink",
        "p1-tools-file-md-absent",
        "p1-tools-file-md-existing",
        "p0-tools-file-symlink",
    ],
)
def test_p0_startup_rejects_protected_file_overlap_key_and_tools(tmp_path: Path, case: str) -> None:
    """P0/P1 (key leak / protected file overlap): startup rejects key_file or tools_file overlap with exit 1 and zero stdout."""
    ws = tmp_path / "ws"
    ws.mkdir()

    if case == "p0-key-leak-key-file-lexical":
        key_file = ws / "keys.env"
        key_file.write_text("OPENROUTER_API_KEY=secret\n", encoding="utf-8")
        env = _base_env(tmp_path, SCENEVOICE_KEYS_FILE=str(key_file))
        target_ws = ws
    elif case == "p0-key-leak-key-file-symlink":
        if sys.platform == "win32":
            pytest.skip("POSIX symlink test")
        key_file = ws / "keys.env"
        key_file.write_text("OPENROUTER_API_KEY=secret\n", encoding="utf-8")
        link_ws = tmp_path / "ws_link"
        link_ws.symlink_to(ws, target_is_directory=True)
        env = _base_env(tmp_path, SCENEVOICE_KEYS_FILE=str(key_file))
        target_ws = link_ws
    elif case == "p1-tools-file-md-absent":
        tools_file = ws / "settings.md"
        assert not tools_file.exists()
        env = _base_env(tmp_path, SCENEVOICE_TOOLS_FILE=str(tools_file))
        target_ws = ws
    elif case == "p1-tools-file-md-existing":
        tools_file = ws / "settings.md"
        tools_file.write_text("SCENEVOICE_LOCAL_TTS_MODEL=demo\n", encoding="utf-8")
        env = _base_env(tmp_path, SCENEVOICE_TOOLS_FILE=str(tools_file))
        target_ws = ws
    elif case == "p0-tools-file-symlink":
        if sys.platform == "win32":
            pytest.skip("POSIX symlink test")
        tools_file = ws / "tools.env"
        tools_file.write_text("SCENEVOICE_LOCAL_TTS_MODEL=demo\n", encoding="utf-8")
        link_ws = tmp_path / "ws_tools_link"
        link_ws.symlink_to(ws, target_is_directory=True)
        env = _base_env(tmp_path, SCENEVOICE_TOOLS_FILE=str(tools_file))
        target_ws = link_ws
    else:
        raise AssertionError(case)

    proc = subprocess.run(
        [sys.executable, "-m", "scenevoice", "mcp", "--workspace", str(target_ws)],
        input=b"",
        capture_output=True,
        env=env,
        timeout=15.0,
    )
    assert proc.returncode == 1, f"case={case}: expected exit 1, got {proc.returncode}"
    assert proc.stdout == b"", f"case={case}: stdout must be empty on startup error, got {proc.stdout!r}"
    assert proc.stderr.strip() != b"", f"case={case}: expected plain error message on stderr"


# ---------------------------------------------------------------------------
# Contract 2: Stdio JSON-RPC purity and exact 20-tool surface
# ---------------------------------------------------------------------------


def test_p0_stdio_jsonrpc_purity_and_tool_list(tmp_path: Path) -> None:
    """P0 (stdio purity): stdout carries strictly valid JSON-RPC frames; tools/list exposes exact 20 tools and no secret mutators."""
    ws = tmp_path / "ws"
    ws.mkdir()
    env = _base_env(tmp_path)

    requests = [
        *_init_messages(),
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "keys_status", "arguments": {}}},
    ]
    code, raw_out, raw_err, frames = _jsonrpc_session(["--workspace", str(ws)], requests, env=env)
    assert code == 0, raw_err.decode("utf-8", errors="replace")
    assert raw_out.strip() != b""

    # Every line on stdout must be a valid JSON-RPC 2.0 object (no banners, logs, or child stdout leaks)
    raw_lines = [line for line in raw_out.splitlines() if line.strip()]
    assert len(raw_lines) == len(frames)
    for frame in frames:
        assert frame.get("jsonrpc") == "2.0"

    by_id = {f["id"]: f for f in frames if "id" in f}
    assert 1 in by_id and "result" in by_id[1]
    assert 2 in by_id and "result" in by_id[2]
    assert 3 in by_id and "result" in by_id[3]

    tool_names = [t["name"] for t in by_id[2]["result"]["tools"]]
    assert len(tool_names) == 20, f"expected 20 tools, got {len(tool_names)}: {sorted(tool_names)}"
    assert _FORBIDDEN_TOOLS.isdisjoint(tool_names)

    keys_payload = _tool_result_payload(by_id[3])
    assert "keys" in keys_payload
    assert "path" not in keys_payload


# ---------------------------------------------------------------------------
# Contract 3: Key-file-only isolation (host env and ./.env ignored)
# ---------------------------------------------------------------------------


def test_p0_key_file_only_isolation_ignores_host_env_and_cwd_dotenv(tmp_path: Path) -> None:
    """P0 (key leak): host env API keys and ./.env in server cwd are ignored by keys_status when absent from SCENEVOICE_KEYS_FILE."""
    ws = tmp_path / "ws"
    ws.mkdir()
    cwd_with_dotenv = tmp_path / "caller_cwd"
    cwd_with_dotenv.mkdir()
    (cwd_with_dotenv / ".env").write_text(
        "GEMINI_API_KEY=dotenv-gemini\n"
        "ELEVENLABS_API_KEY=dotenv-eleven\n"
        "OPENROUTER_API_KEY=dotenv-openrouter\n",
        encoding="utf-8",
    )
    empty_keys_file = tmp_path / "safe_cfg" / "empty_keys.env"
    env = _base_env(
        tmp_path,
        SCENEVOICE_KEYS_FILE=str(empty_keys_file),
        GEMINI_API_KEY="host-env-gemini",
        ELEVENLABS_API_KEY="host-env-eleven",
        OPENROUTER_API_KEY="host-env-openrouter",
    )

    requests = [
        *_init_messages(),
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "keys_status", "arguments": {}}},
    ]
    code, _, raw_err, frames = _jsonrpc_session(
        ["--workspace", str(ws)],
        requests,
        env=env,
        cwd=cwd_with_dotenv,
    )
    assert code == 0, raw_err.decode("utf-8", errors="replace")
    by_id = {f["id"]: f for f in frames if "id" in f}
    payload = _tool_result_payload(by_id[2])
    keys_map = payload["keys"]
    assert keys_map, "expected keys map in keys_status payload"
    for name, info in keys_map.items():
        assert info.get("saved") is False, f"{name} leaked from host env or ./.env: {info}"
    # Ensure none of the secret values appear anywhere in stdout or stderr
    combined = (json.dumps(frames) + raw_err.decode("utf-8", errors="replace"))
    for secret in ("dotenv-gemini", "dotenv-eleven", "dotenv-openrouter", "host-env-gemini", "host-env-eleven", "host-env-openrouter"):
        assert secret not in combined


# ---------------------------------------------------------------------------
# Contract 4: Clean SIGTERM shutdown (children reaped, RootHandle closed, launch_dir removed)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM signal handling is POSIX-specific")
def test_p0_sigterm_stops_child_process_groups_closes_handle_and_removes_launch_dir(tmp_path: Path) -> None:
    """P0 (lifecycle / leak cleanup): SIGTERM stops & reaps active child process groups, closes RootHandle, and deletes launch_dir."""
    ws = tmp_path / "ws"
    ws.mkdir()
    isolated_tmp = tmp_path / "tmp"
    isolated_tmp.mkdir()

    # Part A: Real `scenevoice mcp` process creates scenevoice-mcp-* in TMPDIR and removes it on SIGTERM
    env = _base_env(tmp_path, TMPDIR=str(isolated_tmp))
    proc = subprocess.Popen(
        [sys.executable, "-m", "scenevoice", "mcp", "--workspace", str(ws)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        for msg in _init_messages():
            proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        proc.stdin.flush()
        init_line = proc.stdout.readline()
        assert init_line, "expected initialize response before SIGTERM"
        init_frame = json.loads(init_line.decode("utf-8"))
        assert init_frame["id"] == 1 and "result" in init_frame

        launch_dirs = list(isolated_tmp.glob("scenevoice-mcp-*"))
        assert len(launch_dirs) == 1, f"expected 1 launch_dir while running, got {launch_dirs}"

        proc.send_signal(signal.SIGTERM)
        out_rest, err_rest = proc.communicate(timeout=10.0)
        assert proc.returncode == 0, f"expected clean exit 0 on SIGTERM, got {proc.returncode}: {err_rest!r}"
        assert out_rest == b"", f"unexpected trailing stdout bytes on SIGTERM: {out_rest!r}"
        assert not launch_dirs[0].exists(), "launch_dir was not removed on SIGTERM"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    # Part B: Deterministic active child + grandchild process-group termination and RootHandle closure on SIGTERM
    pid_file = tmp_path / "child_pids.json"
    state_file = tmp_path / "shutdown_state.json"
    fake_cli = tmp_path / "slow_child.py"
    fake_cli.write_text(
        textwrap.dedent(
            """
            import json, os, subprocess, sys, time
            from pathlib import Path

            grand = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            Path(os.environ["PID_FILE"]).write_text(
                json.dumps({"child": os.getpid(), "grandchild": grand.pid}),
                encoding="utf-8",
            )
            time.sleep(60)
            """
        ),
        encoding="utf-8",
    )
    driver = textwrap.dedent(
        """
        import asyncio, json, os
        from pathlib import Path
        from scenevoice.cli.mcp import _serve_stdio
        from scenevoice.mcp.server import create_mcp_server

        ws = Path(os.environ["TEST_WS"])
        bundle = create_mcp_server(
            ws,
            argv_prefix=[os.environ["TEST_PY"], os.environ["FAKE_CLI"]],
            environ=os.environ,
        )
        launch_dir = bundle.runner.launch_dir
        try:
            asyncio.run(_serve_stdio(bundle))
        finally:
            Path(os.environ["STATE_FILE"]).write_text(
                json.dumps({
                    "root_fd_closed": bundle.runner._root_handle.root_fd is None,
                    "launch_dir_exists": launch_dir.exists(),
                }),
                encoding="utf-8",
            )
        """
    )
    driver_env = _base_env(
        tmp_path,
        TMPDIR=str(isolated_tmp),
        TEST_WS=str(ws),
        TEST_PY=sys.executable,
        FAKE_CLI=str(fake_cli),
        PID_FILE=str(pid_file),
        STATE_FILE=str(state_file),
    )
    dproc = subprocess.Popen(
        [sys.executable, "-c", driver],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=driver_env,
    )
    try:
        assert dproc.stdin is not None and dproc.stdout is not None
        for msg in [
            *_init_messages(),
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "keys_status", "arguments": {}}},
        ]:
            dproc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        dproc.stdin.flush()

        # Wait until the sleeping child + grandchild have written their PIDs
        deadline = time.monotonic() + 10.0
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pid_file.exists(), "slow child never started"
        pids = json.loads(pid_file.read_text(encoding="utf-8"))

        dproc.send_signal(signal.SIGTERM)
        _, derr = dproc.communicate(timeout=10.0)
        assert dproc.returncode == 0, derr.decode("utf-8", errors="replace")

        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["root_fd_closed"] is True
        assert state["launch_dir_exists"] is False

        # Both child and grandchild must be terminated
        for label, pid in pids.items():
            deadline = time.monotonic() + 5.0
            alive = True
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    alive = False
                    break
                time.sleep(0.05)
            assert not alive, f"{label} (pid={pid}) survived SIGTERM shutdown"
    finally:
        if dproc.poll() is None:
            dproc.kill()
            dproc.wait()
