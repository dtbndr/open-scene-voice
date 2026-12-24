"""Non-blocking isolated CLI subprocess runner tests (P0 key leak / isolation / cancellation)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest

from scenevoice.mcp.runner import McpRunner
from scenevoice.runtime import RootHandle


def _make_runner(
    tmp_path: Path,
    *,
    environ: dict[str, str] | None = None,
    key_file: Path | None = None,
    tools_file: Path | None = None,
    argv_prefix: list[str] | None = None,
) -> McpRunner:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    real_ws = Path(os.path.realpath(ws))
    handle = RootHandle.open(real_ws)
    base_env = dict(os.environ)
    if environ is not None:
        base_env.update(environ)
    return McpRunner(
        workspace=real_ws,
        root_handle=handle,
        environ=base_env,
        key_file=key_file,
        tools_file=tools_file,
        argv_prefix=argv_prefix,
        stop_grace_seconds=0.5,
    )


def test_runner_strips_key_names_uses_launch_dir_and_pipes_stdio(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """P0 (key leak / stdio purity): child env strips KEY_NAMES, runs in scenevoice-mcp- launch_dir, and never writes to parent stdout."""
    runner = _make_runner(
        tmp_path,
        environ={"OPENROUTER_API_KEY": "secret-or-key", "ELEVENLABS_API_KEY": "secret-11"},
        argv_prefix=[sys.executable, "-I", "-X", "utf8", "-c"],
    )
    try:
        assert runner.launch_dir.is_dir()
        assert runner.launch_dir.name.startswith("scenevoice-mcp-")
        assert "OPENROUTER_API_KEY" not in runner.child_env
        assert "ELEVENLABS_API_KEY" not in runner.child_env

        script = (
            "import json, os; "
            "print(json.dumps({"
            "'cwd': os.path.realpath(os.getcwd()), "
            "'has_or': 'OPENROUTER_API_KEY' in os.environ, "
            "'has_11': 'ELEVENLABS_API_KEY' in os.environ"
            "}))"
        )
        res = asyncio.run(runner.run([script], mutating=False))
        assert res.returncode == 0
        payload = json.loads(res.stdout)
        assert payload["cwd"] == os.path.realpath(runner.launch_dir)
        assert payload["has_or"] is False
        assert payload["has_11"] is False
        captured = capsys.readouterr()
        assert captured.out == ""
    finally:
        asyncio.run(runner.shutdown())


def test_runner_drains_large_stdout_and_stderr_concurrently_without_deadlock(tmp_path: Path) -> None:
    """P1 (non-blocking I/O): >64 KiB on both stdout and stderr drains concurrently without deadlocking."""
    runner = _make_runner(tmp_path, argv_prefix=[sys.executable, "-I", "-X", "utf8", "-c"])
    try:
        script = (
            "import sys; "
            "sys.stdout.write('O' * 131072); sys.stdout.flush(); "
            "sys.stderr.write('E' * 131072); sys.stderr.flush()"
        )
        res = asyncio.run(runner.run([script], mutating=False, timeout=15.0))
        assert res.returncode == 0
        assert res.timed_out is False
        assert len(res.stdout) == 131072
        assert len(res.stderr) == 131072
    finally:
        asyncio.run(runner.shutdown())


def test_runner_serializes_mutating_runs_without_blocking_readonly_calls(tmp_path: Path) -> None:
    """P1 (concurrency contract): mutating runs serialize on asyncio.Lock while read-only runs proceed concurrently."""
    runner = _make_runner(tmp_path, argv_prefix=[sys.executable, "-I", "-X", "utf8", "-c"])

    async def _scenario() -> tuple[list[tuple[str, float, float]], float]:
        slow_mut = (
            "import json, time; s = time.monotonic(); time.sleep(0.25); "
            "e = time.monotonic(); print(json.dumps([s, e]))"
        )
        fast_ro = "import time; print(time.monotonic())"

        t0 = time.monotonic()
        m1 = asyncio.create_task(runner.run([slow_mut], mutating=True))
        m2 = asyncio.create_task(runner.run([slow_mut], mutating=True))
        await asyncio.sleep(0.05)
        ro_res = await runner.run([fast_ro], mutating=False)
        ro_elapsed = time.monotonic() - t0
        r1, r2 = await asyncio.gather(m1, m2)
        assert r1.returncode == 0 and r2.returncode == 0 and ro_res.returncode == 0
        s1, e1 = json.loads(r1.stdout)
        s2, e2 = json.loads(r2.stdout)
        return [("m1", s1, e1), ("m2", s2, e2)], ro_elapsed

    try:
        intervals, ro_elapsed = asyncio.run(_scenario())
        (_, s1, e1), (_, s2, e2) = sorted(intervals, key=lambda item: item[1])
        # Second mutating run must start after first finishes (serialized)
        assert s2 >= e1 - 0.02
        # Read-only call must finish well before both 0.25s mutating runs finish (~0.5s)
        assert ro_elapsed < 0.45
    finally:
        asyncio.run(runner.shutdown())


def test_runner_single_request_cancellation_stops_child_and_keeps_launch_dir(tmp_path: Path) -> None:
    """P0 (cancellation / lifecycle): cancelling one run stops and reaps that child without deleting shared launch_dir."""
    runner = _make_runner(tmp_path, argv_prefix=[sys.executable, "-I", "-X", "utf8", "-c"])

    async def _scenario() -> None:
        task = asyncio.create_task(runner.run(["import time; time.sleep(30)"], mutating=False))
        await asyncio.sleep(0.15)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # Shared per-server launch_dir must remain intact after single-request cancellation
        assert runner.launch_dir.is_dir()
        # Subsequent run still works in the same launch_dir
        ok = await runner.run(["print('still-alive')"], mutating=False)
        assert ok.returncode == 0
        assert ok.stdout.strip() == "still-alive"

    try:
        asyncio.run(_scenario())
    finally:
        asyncio.run(runner.shutdown())


def test_runner_shutdown_stops_active_children_closes_root_handle_and_removes_launch_dir(
    tmp_path: Path,
) -> None:
    """P0 (lifecycle / leak cleanup): shutdown stops all active children, closes RootHandle, and deletes launch_dir."""
    runner = _make_runner(tmp_path, argv_prefix=[sys.executable, "-I", "-X", "utf8", "-c"])
    launch_dir = runner.launch_dir

    async def _scenario() -> None:
        t_ro = asyncio.create_task(runner.run(["import time; time.sleep(30)"], mutating=False))
        t_mut = asyncio.create_task(runner.run(["import time; time.sleep(30)"], mutating=True))
        await asyncio.sleep(0.15)
        await runner.shutdown()
        # Both tasks should finish promptly now that shutdown killed their children
        await asyncio.gather(t_ro, t_mut, return_exceptions=True)

    asyncio.run(_scenario())
    assert not launch_dir.exists()
    if sys.platform != "win32":
        assert runner._root_handle.root_fd is None


def test_runner_scrub_removes_workspace_launch_dir_key_file_and_tools_file(tmp_path: Path) -> None:
    """P0 (key leak / path scrubbing): scrub removes workspace, launch_dir, key_file, and tools_file paths."""
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    key_file = cfg / "keys.env"
    tools_file = cfg / "tools.env"
    runner = _make_runner(tmp_path, key_file=key_file, tools_file=tools_file)
    try:
        raw = (
            f"ws={runner._workspace}/ep1.md "
            f"launch={runner.launch_dir}/tmp "
            f"key={key_file} "
            f"tools={tools_file}"
        )
        scrubbed = runner.scrub(raw)
        assert str(runner._workspace) not in scrubbed
        assert str(runner.launch_dir) not in scrubbed
        assert str(key_file) not in scrubbed
        assert str(tools_file) not in scrubbed
        assert "ep1.md" in scrubbed
    finally:
        asyncio.run(runner.shutdown())
