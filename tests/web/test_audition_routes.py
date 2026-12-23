"""P0/P1 and security tests for `POST /api/audition`, `GET /api/audition/{id}.wav`, and `JobRunner` audition slot."""

import json
import os
import re
import struct
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from job_runner_helper import wait_until
from web_http_helper import parse_response, raw_exchange

from scenevoice.synth import SPEAK_MAX_CHARS
from scenevoice.web import (
    FIXED_FAILURE,
    JobRunner,
    Request,
    busy_message,
    child_env,
    remove_launch_dir,
)
from scenevoice.web.audition_routes import AUDITION_MAX_CHARS, register_audition_routes
from scenevoice.web.cookie_name import cookie_name
from scenevoice.web.spawn_run import spawn_run


def _make_wav(seconds: float = 0.5, sample_rate: int = 24000) -> bytes:
    """Build a minimal 16-bit mono PCM WAV with exact duration."""
    num_samples = int(seconds * sample_rate)
    data_size = num_samples * 2
    byte_rate = sample_rate * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        byte_rate,
        2,
        16,
        b"data",
        data_size,
    )
    return header + b"\x00" * data_size


def _valid_body(
    text: str = "Hello world",
    model: str = "kokoro-local",
    voice: str = "af_heart",
    instruction: str | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {
        "text": text,
        "model": model,
        "voice": voice,
        "confirm": {"characters": len(text), "model": model},
    }
    if instruction is not None:
        body["instruction"] = instruction
    return body


def _post(routes: Any, body: object) -> tuple[int, dict[str, Any]]:
    handler = routes["/api/audition"]["POST"]
    response = handler(Request("POST", "/api/audition", json_body=body))
    return response.status, json.loads(response.body)


def _make_env(tmp_path: Path, stub: Any, *, timeout: float = 10.0) -> tuple[Any, JobRunner, Path, Path, Path]:
    launch_dir = tmp_path / "launch"
    launch_dir.mkdir(mode=0o700, exist_ok=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    key_file = tmp_path / "keys.env"
    key_file.write_text("OPENROUTER_API_KEY=sk-secret-value\n", encoding="utf-8")
    env = child_env(
        {
            "PATH": os.environ.get("PATH", ""),
            "OPENROUTER_API_KEY": "sk-secret-value",
            "ELEVENLABS_API_KEY": "el-secret-value",
            "DEEPGRAM_API_KEY": "dg-secret-value",
            "SCENEVOICE_KEYS_FILE": str(key_file),
        }
    )
    runner = JobRunner(cwd=launch_dir, env=env, prefix=stub.prefix, kill_delay=0.2, shutdown_bound=1.0)
    routes = register_audition_routes(
        runner=runner,
        launch_dir=launch_dir,
        workspace=workspace,
        key_file=key_file,
        timeout=timeout,
    )
    return routes, runner, launch_dir, workspace, key_file


@pytest.mark.parametrize(
    "bad_body",
    [
        pytest.param("not-a-dict", id="non-dict"),
        pytest.param({"text": "hi", "model": "m", "voice": "v"}, id="missing-confirm"),
        pytest.param({**_valid_body(), "extra": 1}, id="unknown-key"),
        pytest.param(_valid_body(text="   "), id="blank-text"),
        pytest.param(_valid_body(text="a" * (SPEAK_MAX_CHARS + 1)), id="text-over-max-chars"),
        pytest.param(_valid_body(text="hi\x00there"), id="nul-in-text"),
        pytest.param({**_valid_body(), "model": ""}, id="empty-model"),
        pytest.param({**_valid_body(), "voice": ""}, id="empty-voice"),
        pytest.param({**_valid_body(), "instruction": "   "}, id="blank-instruction"),
        pytest.param({**_valid_body(), "confirm": {"characters": 11}}, id="confirm-missing-model"),
        pytest.param({**_valid_body(), "confirm": {"characters": 11, "model": "kokoro-local", "x": 1}}, id="confirm-extra-key"),
        pytest.param({**_valid_body(), "confirm": {"characters": True, "model": "kokoro-local"}}, id="confirm-bool-chars"),
        pytest.param({**_valid_body(), "confirm": {"characters": -1, "model": "kokoro-local"}}, id="confirm-negative-chars"),
        pytest.param({**_valid_body(), "confirm": {"characters": 11, "model": ""}}, id="confirm-empty-model"),
    ],
)
def test_p0_post_audition_schema_validation_rejects_malformed_requests(
    stub_cli: Any, tmp_path: Path, bad_body: object
) -> None:
    # P0: Strict POST /api/audition schema rejects malformed bodies with 400 bad_request without spawning.
    assert AUDITION_MAX_CHARS == SPEAK_MAX_CHARS
    stub = stub_cli(write_out_hex=_make_wav().hex())
    routes, runner, _, _, _ = _make_env(tmp_path, stub)
    try:
        status, data = _post(routes, bad_body)
        assert status == 400
        assert data["error"]["kind"] == "bad_request"
        assert stub.calls() == []
    finally:
        runner.shutdown()


@pytest.mark.parametrize(
    "confirm_override",
    [
        pytest.param({"characters": 999, "model": "kokoro-local"}, id="characters-mismatch"),
        pytest.param({"characters": 11, "model": "other-model"}, id="model-mismatch"),
    ],
)
def test_security_paid_call_without_confirm_rejects_mismatch_before_slot_or_spawn(
    stub_cli: Any, tmp_path: Path, confirm_override: dict[str, object]
) -> None:
    # Security (paid call without confirm): mismatched confirm returns 409 changed before slot admission or spawning.
    stub = stub_cli(write_out_hex=_make_wav().hex())
    routes, runner, _, _, _ = _make_env(tmp_path, stub)
    handle = runner.reserve("synth", "proj-a")
    assert handle is not None
    try:
        body = {**_valid_body(text="Hello world", model="kokoro-local"), "confirm": confirm_override}
        status, data = _post(routes, body)
        assert status == 409
        assert data["error"]["kind"] == "changed"
        assert stub.calls() == []
    finally:
        runner.release(handle)
        runner.shutdown()


def test_p0_post_audition_success_stdin_only_argv_and_ephemeral_wav_lifecycle(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0 + Security (write outside workspace / key leak): happy path passes text only on stdin, uses = flags,
    # strips provider keys via child_env, creates 0700 audition dir, replaces previous WAV only on success,
    # leaves workspace untouched, and is wiped by remove_launch_dir.
    wav1 = _make_wav(0.5)
    stub = stub_cli(write_out_hex=wav1.hex())
    routes, runner, launch_dir, workspace, _ = _make_env(tmp_path, stub)
    try:
        secret_text = "Speak this line with care!"
        body = _valid_body(text=secret_text, model="-leading-model", voice="-leading-voice", instruction="-leading-style")
        status, data = _post(routes, body)
        assert status == 200
        assert data["ok"] is True
        clip1_id = data["id"]
        assert re.fullmatch(r"[0-9a-f]{32}", clip1_id)
        assert data["audio_url"] == f"/api/audition/{clip1_id}.wav"
        assert data["duration_s"] == pytest.approx(0.5, abs=0.01)

        # User text is passed exclusively on stdin, never in argv; flags use = form; keys stripped from env.
        rec = stub.recording()
        assert rec["stdin"] == secret_text.encode("utf-8")
        assert all(secret_text not in arg for arg in rec["argv"])
        assert "--model=-leading-model" in rec["argv"]
        assert "--voice=-leading-voice" in rec["argv"]
        assert "--instruction=-leading-style" in rec["argv"]
        assert rec["argv"][-2:] == ["--progress", "json"]
        assert rec["env"]["OPENROUTER_API_KEY"] is None
        assert rec["env"]["ELEVENLABS_API_KEY"] is None
        assert rec["env"]["DEEPGRAM_API_KEY"] is None

        # Ephemeral WAV lives strictly under <launch_dir>/audition/<id>.wav; workspace untouched.
        audition_dir = launch_dir / "audition"
        assert (audition_dir / f"{clip1_id}.wav").is_file()
        assert list(workspace.iterdir()) == []
        if os.name != "nt":
            assert (os.stat(audition_dir).st_mode & 0o777) == 0o700

        # Second audition succeeds -> previous WAV is unlinked, only latest retained.
        status2, data2 = _post(routes, _valid_body(text="Second line"))
        assert status2 == 200
        clip2_id = data2["id"]
        assert clip2_id != clip1_id
        assert not (audition_dir / f"{clip1_id}.wav").exists()
        assert (audition_dir / f"{clip2_id}.wav").is_file()

        # Third audition fails -> latest working WAV is preserved and failed target is not left behind.
        stub_fail = stub_cli(
            exit_code=1,
            stderr_lines=[json.dumps({"command": "speak", "event": "fail", "kind": "provider_down", "message": "boom", "status": 503})],
        )
        assert stub_fail.prefix == stub.prefix  # updates spec.json in same stub dir
        status3, data3 = _post(routes, _valid_body(text="Third line"))
        assert status3 == 200
        assert data3["ok"] is False
        assert [p.name for p in audition_dir.iterdir()] == [f"{clip2_id}.wav"]
    finally:
        runner.shutdown()

    remove_launch_dir(launch_dir)
    assert not launch_dir.exists()


def test_p0_post_audition_failure_scrubs_paths_and_projects_safe_envelope(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0 + Security (key leak): invalid_input scrubs launch_dir, workspace, and key_file before failure_from_events;
    # non-invalid_input kinds project fixed wording (never raw provider text) and only {kind, message, status}.
    launch_dir = tmp_path / "launch"
    launch_dir.mkdir(mode=0o700)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    key_file = tmp_path / "keys.env"
    key_file.write_text("OPENROUTER_API_KEY=sk-secret\n", encoding="utf-8")

    msg = f"bad input in {launch_dir}/audition/x.wav and {workspace}/script.md using {key_file}"
    stub = stub_cli(
        exit_code=1,
        stderr_lines=[
            json.dumps(
                {
                    "command": "speak",
                    "event": "fail",
                    "kind": "invalid_input",
                    "message": msg,
                    "scene": 1,
                    "status": None,
                }
            )
        ],
    )
    routes, runner, _, _, _ = _make_env(tmp_path, stub)
    try:
        status, data = _post(routes, _valid_body())
        assert status == 200
        assert data["ok"] is False
        failure = data["failure"]
        assert set(failure) == {"kind", "message", "status"}
        assert failure["kind"] == "invalid_input"
        assert str(launch_dir) not in failure["message"]
        assert str(workspace) not in failure["message"]
        assert str(key_file) not in failure["message"]
        assert "the key file" in failure["message"]

        # Non-invalid_input replaces raw provider message with FIXED_FAILURE.
        stub_cli(
            exit_code=1,
            stderr_lines=[
                json.dumps(
                    {
                        "command": "speak",
                        "event": "fail",
                        "kind": "provider_down",
                        "message": "raw upstream sk-secret detail",
                        "status": 503,
                    }
                )
            ],
        )
        status2, data2 = _post(routes, _valid_body())
        assert status2 == 200
        assert data2 == {
            "ok": False,
            "failure": {"kind": "provider_down", "message": FIXED_FAILURE, "status": 503},
        }
    finally:
        runner.shutdown()


def test_p0_post_audition_returns_502_cli_failed_without_fail_event_or_on_timeout(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0: Non-zero exit without a parsed fail event or a timed-out child returns 502 cli_failed and releases the slot.
    stub = stub_cli(exit_code=2, stderr_lines=["Traceback (most recent call last):", "RuntimeError: /srv/secret"])
    routes, runner, _, _, _ = _make_env(tmp_path, stub, timeout=0.3)
    try:
        status, data = _post(routes, _valid_body())
        assert status == 502
        assert data["error"]["kind"] == "cli_failed"
        assert "/srv/secret" not in data["error"]["message"]
        assert "Traceback" not in data["error"]["message"]
        assert runner.busy_reason() is None

        # Timeout case: child sleeps longer than timeout -> stopped, 502 cli_failed, slot released.
        stub_cli(sleep=10.0)
        status2, data2 = _post(routes, _valid_body())
        assert status2 == 502
        assert data2["error"]["kind"] == "cli_failed"
        assert runner.busy_reason() is None
    finally:
        runner.shutdown()


def test_p0_job_runner_audition_slot_exclusivity_and_shutdown(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0: Exclusive audition slot blocks jobs/zips/other auditions with busy_reason()=="audition",
    # leaves runner.current() untouched, and shutdown() stops an active audition child and refuses late spawns.
    gate = tmp_path / "gate"
    stub = stub_cli(wait_for_file=str(gate), write_out_hex=_make_wav().hex())
    routes, runner, _, _, _ = _make_env(tmp_path, stub, timeout=10.0)
    try:
        assert busy_message("audition") == "SceneVoice is busy testing a voice."

        # 1. Direct slot exclusivity checks on JobRunner.
        admission = runner.admit_audition()
        assert admission is not None
        assert runner.busy_reason() == "audition"
        assert runner.current().state == "idle"
        assert runner.reserve("synth", "proj") is None
        assert runner.admit_zip() is None
        assert runner.admit_audition() is None
        runner.release_audition(admission)
        assert runner.busy_reason() is None

        # 2. Zip admission blocks POST /api/audition with 409 busy.
        zip_adm = runner.admit_zip()
        assert zip_adm is not None
        status_zip, data_zip = _post(routes, _valid_body())
        assert status_zip == 409
        assert data_zip["error"]["kind"] == "busy"
        runner.release_zip(zip_adm)

        # 3. Concurrent POST /api/audition returns 409 busy with audition wording; shutdown() terminates active child.
        first_result: list[tuple[int, dict[str, Any]]] = []

        def run_first() -> None:
            first_result.append(_post(routes, _valid_body()))

        worker = threading.Thread(target=run_first, daemon=True)
        worker.start()
        wait_until(lambda: bool(stub.events()))
        assert runner.busy_reason() == "audition"
        assert runner.current().state == "idle"

        status_overlap, data_overlap = _post(routes, _valid_body())
        assert status_overlap == 409
        assert data_overlap["error"]["kind"] == "busy"
        assert data_overlap["error"]["message"] == "SceneVoice is busy testing a voice."

        # Shutdown terminates the running audition child without opening `gate`.
        runner.shutdown()
        worker.join(timeout=5.0)
        assert not worker.is_alive()
        assert len(first_result) == 1
        assert runner.admit_audition() is None
        assert runner.spawn_audition(["speak"]) is None
    finally:
        gate.write_text("go", encoding="utf-8")
        runner.shutdown()


def test_p0_spawn_run_stdin_pipe_passes_bytes_when_enabled(tmp_path: Path) -> None:
    # P0: spawn_run(..., stdin_pipe=True) opens stdin PIPE while preserving DEVNULL default.
    child = spawn_run(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"],
        cwd=tmp_path,
        env=dict(os.environ),
        stdin_pipe=True,
    )
    assert child.proc.stdin is not None
    child.proc.stdin.write(b"ping")
    child.proc.stdin.close()
    assert child.proc.stdout is not None
    out = child.proc.stdout.read()
    assert child.wait() == 0
    assert out == b"ping"


def test_p0_get_audition_wav_serves_range_no_store_and_security_rejects_invalid_ids(
    stub_cli: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P0 + Security (read outside project/workspace / key leak): valid 32-hex serves WAV with Range & no-store;
    # invalid/traversal IDs return 404 before any filesystem call; symlink/key_file are refused.
    wav = _make_wav(0.25)
    stub = stub_cli(write_out_hex=wav.hex())
    routes, runner, launch_dir, _, key_file = _make_env(tmp_path, stub)
    try:
        status, data = _post(routes, _valid_body())
        assert status == 200
        clip_id = data["id"]
        wav_path = f"/api/audition/{clip_id}.wav"

        # Full GET
        get_handler = routes[wav_path]["GET"]
        full = get_handler(Request("GET", wav_path))
        assert full.status == 200
        assert full.no_store is True
        assert ("Content-Type", "audio/wav") in full.headers
        assert full.body == wav

        # Range GET -> 206 Partial Content
        partial = get_handler(Request("GET", wav_path, headers=(("range", "bytes=0-15"),)))
        assert partial.status == 206
        assert partial.no_store is True
        assert partial.body == wav[:16]

        # Symlink at a valid 32-hex id is refused 404.
        if os.name != "nt":
            sym_id = "a" * 32
            (launch_dir / "audition" / f"{sym_id}.wav").symlink_to(key_file)
            sym_resp = routes[f"/api/audition/{sym_id}.wav"]["GET"](Request("GET", f"/api/audition/{sym_id}.wav"))
            assert sym_resp.status == 404

        # Invalid/traversal IDs return 404 BEFORE any filesystem call.
        def fail_fs(*_args: object, **_kwargs: object) -> Any:
            raise AssertionError("filesystem touched for invalid audition id")

        monkeypatch.setattr(os, "lstat", fail_fs)
        monkeypatch.setattr(os, "listdir", fail_fs)
        for bad_id in ("..%2Fkeys", "a" * 31, "A" * 32, "z" * 32):
            bad_path = f"/api/audition/{bad_id}.wav"
            resp = routes[bad_path]["GET"](Request("GET", bad_path))
            assert resp.status == 404
            assert json.loads(resp.body)["error"]["kind"] == "not_found"
    finally:
        runner.shutdown()


def test_p1_run_web_wires_audition_routes_end_to_end(
    recorder: Any, stub_cli: Any, tmp_path: Path
) -> None:
    # P1: run_web chains audition routes behind the Host/Origin/token gate and leaves GET /api/jobs/current idle.
    wav = _make_wav(0.25)
    stub = stub_cli(write_out_hex=wav.hex())
    workspace = tmp_path / "ws"
    workspace.mkdir()
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SCENEVOICE_WORKSPACE": str(workspace),
        "SCENEVOICE_KEYS_FILE": str(tmp_path / "keys.env"),
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    }
    responses: list[Any] = []

    def serve(server: Any) -> None:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            recorder.out += recorder.capsys.readouterr().out
            token = recorder.link().split("token=")[1]
            host = f"127.0.0.1:{server.port}"
            cookie = f"{cookie_name(server.port)}={token}"
            payload = json.dumps(_valid_body(text="Wire test")).encode("utf-8")
            post_raw = raw_exchange(
                server.port,
                (
                    "POST /api/audition HTTP/1.0\r\n"
                    f"Host: {host}\r\n"
                    f"Origin: http://{host}\r\n"
                    f"Cookie: {cookie}\r\n"
                    "Content-Type: application/json\r\n"
                    f"Content-Length: {len(payload)}\r\n\r\n"
                ).encode()
                + payload,
            )
            post_resp = parse_response(post_raw)
            responses.append(post_resp)
            if post_resp.status == 200:
                audio_url = json.loads(post_resp.body)["audio_url"]
                get_raw = raw_exchange(
                    server.port,
                    f"GET {audio_url} HTTP/1.0\r\nHost: {host}\r\nCookie: {cookie}\r\n\r\n".encode(),
                )
                responses.append(parse_response(get_raw))
            job_raw = raw_exchange(
                server.port,
                f"GET /api/jobs/current HTTP/1.0\r\nHost: {host}\r\nCookie: {cookie}\r\n\r\n".encode(),
            )
            responses.append(parse_response(job_raw))
        finally:
            server.shutdown()
            thread.join(5)

    assert recorder.run(serve=serve, no_open=True, environ=env, prefix=stub.prefix) == 0
    assert len(responses) == 3
    assert responses[0].status == 200
    assert json.loads(responses[0].body)["ok"] is True
    assert responses[1].status == 200
    assert responses[1].body == wav
    assert responses[2].status == 200
    assert json.loads(responses[2].body)["state"] == "idle"


def _post_check(routes: Any, body: object) -> tuple[int, dict[str, Any]]:
    import io

    from scenevoice.web.dispatch import dispatch

    raw_body = json.dumps(body).encode("utf-8")
    req = Request(
        "POST",
        "/api/audition/check",
        headers=(
            ("host", "127.0.0.1:8000"),
            ("origin", "http://127.0.0.1:8000"),
            ("content-type", "application/json"),
            ("content-length", str(len(raw_body))),
        ),
        read_body=io.BytesIO(raw_body).read,
    )
    response = dispatch(req, routes, lambda _r: None, 8000)
    return response.status, json.loads(response.body)


@pytest.mark.parametrize(
    "bad_body",
    [
        pytest.param("not-a-dict", id="non-dict"),
        pytest.param({"text": "hi"}, id="missing-model"),
        pytest.param({"text": "hi", "model": "m", "extra": 1}, id="unknown-key"),
        pytest.param({"text": "   ", "model": "m"}, id="blank-text"),
        pytest.param({"text": "a" * (AUDITION_MAX_CHARS + 1), "model": "m"}, id="text-over-max-chars"),
        pytest.param({"text": "hi\x00there", "model": "m"}, id="nul-in-text"),
        pytest.param({"text": "hi", "model": ""}, id="empty-model"),
    ],
)
def test_p0_post_audition_check_schema_rejects_malformed_requests(
    stub_cli: Any, tmp_path: Path, bad_body: object
) -> None:
    # P0: Strict POST /api/audition/check schema ({text, model}) rejects malformed bodies with 400 bad_request
    # without spawning a child process.
    stub = stub_cli(write_out_hex=_make_wav().hex())
    routes, runner, _, _, _ = _make_env(tmp_path, stub)
    try:
        status, data = _post_check(routes, bad_body)
        assert status == 400
        assert data["error"]["kind"] == "bad_request"
        assert stub.calls() == []
    finally:
        runner.shutdown()


def test_p1_post_audition_check_evaluates_markup_in_memory_for_error_native_and_split_models(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P1: POST /api/audition/check returns 200 {ok: False, message} on MarkupError and
    # 200 {ok: True, unsupported_tags, pause_requests} (1 for native-pause models, SpokenSegment count otherwise)
    # purely in-memory without spawning, touching disk, or acquiring the audition slot.
    stub = stub_cli(write_out_hex=_make_wav().hex())
    routes, runner, launch_dir, workspace, _ = _make_env(tmp_path, stub)
    # Hold the job slot to prove /api/audition/check does not contend with jobs or audition slots.
    handle = runner.reserve("synth", "proj-a")
    assert handle is not None
    try:
        # 1. Invalid markup -> 200 {ok: False, message}
        s_err, d_err = _post_check(routes, {"text": "Hello {{badtag}}", "model": "eleven_flash_v2_5"})
        assert s_err == 200
        assert d_err["ok"] is False
        assert isinstance(d_err["message"], str) and d_err["message"]

        # 2. Native-pause model -> pause_requests == 1, unsupported tags reported
        text = "Hello {{sigh}} {{pause:600ms}} {{whisper}}world{{/whisper}}."
        s_nat, d_nat = _post_check(routes, {"text": text, "model": "google/gemini-3.8-flash-tts"})
        assert s_nat == 200
        assert d_nat == {"ok": True, "unsupported_tags": ["whisper"], "pause_requests": 1}

        # 3. Non-native pause model -> pause_requests == SpokenSegment count (2), 'pause' omitted from unsupported_tags
        s_split, d_split = _post_check(routes, {"text": text, "model": "aura-2-thalia-en"})
        assert s_split == 200
        assert d_split == {"ok": True, "unsupported_tags": ["sigh", "whisper"], "pause_requests": 2}

        assert stub.calls() == []
        assert list(launch_dir.iterdir()) == []
        assert list(workspace.iterdir()) == []
    finally:
        runner.release(handle)
        runner.shutdown()


def test_security_post_audition_check_enforces_cross_origin_and_cookie_gate(
    recorder: Any, stub_cli: Any, tmp_path: Path
) -> None:
    # Security (cross-origin request): run_web gates POST /api/audition/check behind Origin and session cookie auth.
    stub = stub_cli(write_out_hex=_make_wav().hex())
    workspace = tmp_path / "ws"
    workspace.mkdir()
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SCENEVOICE_WORKSPACE": str(workspace),
        "SCENEVOICE_KEYS_FILE": str(tmp_path / "keys.env"),
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    }
    responses: dict[str, Any] = {}

    def serve(server: Any) -> None:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            recorder.out += recorder.capsys.readouterr().out
            token = recorder.link().split("token=")[1]
            host = f"127.0.0.1:{server.port}"
            cookie = f"{cookie_name(server.port)}={token}"
            payload = json.dumps({"text": "Hello {{pause:500ms}} world", "model": "aura-2-thalia-en"}).encode("utf-8")

            def send(origin: str, cookie_header: str | None) -> Any:
                lines = [
                    "POST /api/audition/check HTTP/1.0",
                    f"Host: {host}",
                    f"Origin: {origin}",
                    "Content-Type: application/json",
                    f"Content-Length: {len(payload)}",
                ]
                if cookie_header is not None:
                    lines.append(f"Cookie: {cookie_header}")
                raw = ("\r\n".join(lines) + "\r\n\r\n").encode() + payload
                return parse_response(raw_exchange(server.port, raw))

            responses["cross_origin"] = send("http://evil.example", cookie)
            responses["no_cookie"] = send(f"http://{host}", None)
            responses["valid"] = send(f"http://{host}", cookie)
        finally:
            server.shutdown()
            thread.join(5)

    assert recorder.run(serve=serve, no_open=True, environ=env, prefix=stub.prefix) == 0
    assert responses["cross_origin"].status == 403
    assert responses["no_cookie"].status == 401
    assert responses["valid"].status == 200
    assert json.loads(responses["valid"].body) == {"ok": True, "unsupported_tags": [], "pause_requests": 2}
