"""P0 tests for per-handler JSON body cap in dispatch and JobRunner.exclusive_operation coordination (WS79 Slice A1)."""

from __future__ import annotations

import io
import json
import sys
import threading
from pathlib import Path

from scenevoice.web import JobRunner, Request, Response, busy_message, dispatch
from scenevoice.web.dispatch import with_body_cap
from scenevoice.web.json_response import json_response
from scenevoice.web.read_json_body import DEFAULT_BODY_CAP


def _json_post(path: str, payload: dict[str, object]) -> Request:
    raw = json.dumps(payload).encode("utf-8")
    headers = (
        ("host", "127.0.0.1:8765"),
        ("origin", "http://127.0.0.1:8765"),
        ("content-type", "application/json"),
        ("content-length", str(len(raw))),
    )
    return Request("POST", path, headers=headers, read_body=io.BytesIO(raw).read)


def test_p0_dispatch_enforces_default_64k_cap_and_per_handler_body_cap():
    # P0: Standard routes keep the 64 KiB JSON body cap; handlers with `body_cap` accept up to that cap and reject larger bodies with 413.
    def standard_handler(req: Request) -> Response:
        return json_response(200, {"ok": True, "size": len(str(req.json_body))})

    def large_handler(req: Request) -> Response:
        return json_response(200, {"ok": True, "size": len(str(req.json_body))})

    routes = {
        "/api/standard": {"POST": standard_handler},
        "/api/large": {"POST": with_body_cap(large_handler, 128 * 1024)},
    }

    small_payload: dict[str, object] = {"data": "a" * 1024}
    medium_payload: dict[str, object] = {"data": "a" * (DEFAULT_BODY_CAP + 4096)}
    huge_payload: dict[str, object] = {"data": "a" * (128 * 1024 + 4096)}

    # Standard route: <= 64 KiB accepted, > 64 KiB rejected with 413.
    r_std_ok = dispatch(_json_post("/api/standard", small_payload), routes, lambda _r: None, 8765)
    assert isinstance(r_std_ok, Response) and r_std_ok.status == 200
    r_std_big = dispatch(_json_post("/api/standard", medium_payload), routes, lambda _r: None, 8765)
    assert isinstance(r_std_big, Response) and r_std_big.status == 413

    # Opt-in route (128 KiB cap): ~68 KiB accepted, ~132 KiB rejected with 413.
    r_large_ok = dispatch(_json_post("/api/large", medium_payload), routes, lambda _r: None, 8765)
    assert isinstance(r_large_ok, Response) and r_large_ok.status == 200
    r_large_big = dispatch(_json_post("/api/large", huge_payload), routes, lambda _r: None, 8765)
    assert isinstance(r_large_big, Response) and r_large_big.status == 413


def test_p0_job_runner_exclusive_operation_occupies_slot_reports_reason_and_maps_busy_message(tmp_path: Path):
    # P0: JobRunner.exclusive_operation occupies the single audition slot with a custom reason,
    # yields None when busy without releasing another holder's slot, and maps cleanly through busy_message().
    runner = JobRunner(cwd=tmp_path, env={}, kill_delay=0.1, shutdown_bound=1.0)
    try:
        with runner.exclusive_operation("voice_design") as admitted:
            assert admitted is not None
            assert admitted.reason == "voice_design"
            assert runner.busy_reason() == "voice_design"
            assert busy_message(runner.busy_reason()) == "SceneVoice is busy designing a voice."
            assert runner.reserve("synth", "proj") is None

            # Contending exclusive_operation gets None and must NOT release the outer holder on exit.
            with runner.exclusive_operation("voice_library") as contender:
                assert contender is None
            assert runner.busy_reason() == "voice_design"

        assert runner.busy_reason() is None

        with runner.exclusive_operation("voice_library") as lib_admitted:
            assert lib_admitted is not None
            assert lib_admitted.reason == "voice_library"
            assert runner.busy_reason() == "voice_library"
            assert busy_message(runner.busy_reason()) == "SceneVoice is busy updating voices."

        assert runner.busy_reason() is None
    finally:
        runner.shutdown()


def test_p0_job_runner_exclusive_operation_supports_spawn_audition_and_shutdown(tmp_path: Path):
    # P0: exclusive_operation shares self._audition so spawn_audition and shutdown() clean up the child process.
    runner = JobRunner(cwd=tmp_path, env={}, prefix=[sys.executable], kill_delay=0.1, shutdown_bound=2.0)
    started = threading.Event()
    shutdown_done = threading.Event()

    def run_op() -> None:
        with runner.exclusive_operation("voice_design") as admitted:
            if admitted is None:
                return
            child = runner.spawn_audition(["-c", "import time; time.sleep(10)"], stdin_pipe=False)
            if child is None:
                return
            started.set()
            child.wait()
            runner.end_audition_run()

    worker = threading.Thread(target=run_op, daemon=True)
    worker.start()
    assert started.wait(timeout=1.0)

    def do_shutdown() -> None:
        runner.shutdown()
        shutdown_done.set()

    stopper = threading.Thread(target=do_shutdown, daemon=True)
    stopper.start()
    assert shutdown_done.wait(timeout=3.0)
    worker.join(timeout=2.0)
    assert not worker.is_alive()

    # After shutdown, exclusive_operation yields None.
    with runner.exclusive_operation("voice_design") as after_close:
        assert after_close is None
