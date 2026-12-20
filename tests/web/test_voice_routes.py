"""P0/P1 and security tests for `/api/voices` CRUD, audio streaming, and VoiceDesign routes."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import struct
import threading
import wave
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from scenevoice.voices import (
    ElevenLabsVoiceLink,
    add_voice_bytes,
    set_voice_elevenlabs,
    voices_dir,
)
from scenevoice.voices.normalize import MAX_WAV_BYTES
from scenevoice.web import (
    JobRunner,
    Request,
    child_env,
    dispatch,
    make_gate,
    make_token,
    run_web,
)
from scenevoice.web.get_catalog import get_catalog
from scenevoice.web.voice_routes import VOICES_CREATE_BODY_CAP, register_voice_routes


def _make_wav(seconds: float = 2.0, sample_rate: int = 24000, freq: float = 440.0) -> bytes:
    """Build a valid 24 kHz mono 16-bit PCM WAV with audible sine wave (passes normalization & verification)."""
    n_frames = int(seconds * sample_rate)
    samples = [int(16000 * math.sin(2.0 * math.pi * freq * i / sample_rate)) for i in range(n_frames)]
    buf = BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(sample_rate)
        writer.writeframes(struct.pack(f"<{n_frames}h", *samples))
    return buf.getvalue()


_VALID_WAV_2S = _make_wav(2.0, 24000, 440.0)
_VALID_WAV_2S_ALT = _make_wav(2.0, 24000, 660.0)


def _setup(
    tmp_path: Path,
    stub: Any | None = None,
    *,
    extra_env: dict[str, str] | None = None,
    key_file: Path | None = None,
    timeout: float = 10.0,
    elevenlabs_timeout: float = 10.0,
) -> tuple[Any, JobRunner, dict[str, str], Path, Path, Path, threading.Lock]:
    launch_dir = tmp_path / "launch"
    launch_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    if key_file is None:
        key_file = tmp_path / "keys.env"
        key_file.write_text("OPENROUTER_API_KEY=sk-secret-value\n", encoding="utf-8")
    vdir = tmp_path / "voices"
    raw_env: dict[str, str] = {
        "PATH": os.environ.get("PATH", ""),
        "SCENEVOICE_KEYS_FILE": str(key_file),
        "SCENEVOICE_VOICES_DIR": str(vdir),
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    }
    if extra_env:
        raw_env.update(extra_env)
    env = child_env(raw_env)
    prefix = stub.prefix if stub is not None else None
    runner = JobRunner(cwd=launch_dir, env=env, prefix=prefix, kill_delay=0.2, shutdown_bound=1.0)
    voices_lock = threading.Lock()
    routes = register_voice_routes(
        env=env,
        runner=runner,
        launch_dir=launch_dir,
        workspace=workspace,
        key_file=key_file,
        voices_lock=voices_lock,
        timeout=timeout,
        elevenlabs_timeout=elevenlabs_timeout,
    )
    return routes, runner, env, launch_dir, workspace, key_file, voices_lock


def _find_preview_file(launch_dir: Path, preview_id: str) -> Path:
    design_dir = launch_dir / "voice-design"
    matches = [p for p in design_dir.glob(f"*/{preview_id}.wav") if re.fullmatch(r"[0-9a-f]{32}", p.parent.name)]
    assert len(matches) == 1, f"expected preview {preview_id}.wav inside <batch-id>/ under {design_dir}, got {list(design_dir.rglob('*'))}"
    return matches[0]


def _call(routes: Any, method: str, path: str, body: object = None, headers: tuple[tuple[str, str], ...] = ()) -> tuple[int, Any]:
    handler = routes[path][method]
    resp = handler(Request(method, path, headers=headers, json_body=body))
    if resp.headers and any(k.lower() == "content-type" and "application/json" in v for k, v in resp.headers):
        return resp.status, json.loads(resp.body)
    return resp.status, resp


def _design_stub_spec(wav: bytes, *, prompt: str = "Warm narrator", transcript: str = "Hello harbor.") -> dict[str, Any]:
    return {
        "write_out_hex": wav.hex(),
        "stdout": json.dumps(
            {
                "path": "preview.wav",
                "duration_s": 2.0,
                "sha256": hashlib.sha256(wav).hexdigest(),
                "transcript": transcript,
                "design_prompt": prompt,
            }
        ),
    }


def test_p0_get_voices_lists_voices_and_non_network_design_readiness(tmp_path: Path, no_sockets: None) -> None:
    # P0: GET /api/voices returns [] without creating missing dir, reports non-network design readiness, and lists voices.
    routes, runner, env, _, _, _, _ = _setup(tmp_path)
    try:
        vdir = Path(env["SCENEVOICE_VOICES_DIR"])
        assert not vdir.exists()
        status, data = _call(routes, "GET", "/api/voices")
        assert status == 200
        assert data["voices"] == []
        assert not vdir.exists()
        assert data["design"]["configured"] is False
        assert data["design"]["url"] is None
        assert data["design"]["model"] is None
        assert isinstance(data["design"]["problem"], str) and data["design"]["problem"]

        add_voice_bytes("narrator", _VALID_WAV_2S, name="Narrator", source="upload", env=env)
        status2, data2 = _call(routes, "GET", "/api/voices")
        assert status2 == 200
        assert len(data2["voices"]) == 1
        assert data2["voices"][0]["slug"] == "narrator"
        assert data2["voices"][0]["name"] == "Narrator"
    finally:
        runner.shutdown()

    routes_cfg, runner_cfg, _, _, _, _, _ = _setup(
        tmp_path / "cfg",
        extra_env={
            "SCENEVOICE_LOCAL_HTTP_DESIGN_URL": "http://127.0.0.1:8000",
            "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL": "qwen-design",
        },
    )
    try:
        status3, data3 = _call(routes_cfg, "GET", "/api/voices")
        assert status3 == 200
        assert data3["design"] == {
            "configured": True,
            "url": "http://127.0.0.1:8000",
            "model": "qwen-design",
            "problem": None,
        }
    finally:
        runner_cfg.shutdown()


def test_security_get_voices_corrupt_library_returns_generic_500_without_path_leak(tmp_path: Path) -> None:
    # Security (read outside workspace / path leak): VoiceCorruptError returns generic 500 internal_error without leaking voices_dir.
    routes, runner, env, _, _, _, _ = _setup(tmp_path)
    try:
        vdir = Path(env["SCENEVOICE_VOICES_DIR"])
        bad_dir = vdir / "broken"
        bad_dir.mkdir(parents=True)
        (bad_dir / "voice.json").write_text("{not json", encoding="utf-8")

        status, data = _call(routes, "GET", "/api/voices")
        assert status == 500
        assert data["error"]["kind"] == "internal_error"
        assert str(vdir) not in data["error"]["message"]
    finally:
        runner.shutdown()


def test_p0_post_voices_upload_record_creates_defaults_name_normalizes_transcript_and_handles_conflicts(
    tmp_path: Path,
) -> None:
    # P0: POST /api/voices upload/record creates voice (blank name -> slug, blank transcript -> None),
    # rejects duplicate without force (409 not_allowed), checks JobRunner busy on force=True (409 busy), and overwrites when idle.
    routes, runner, _, _, _, _, _ = _setup(tmp_path)
    try:
        b64 = base64.b64encode(_VALID_WAV_2S).decode("ascii")
        status, data = _call(
            routes,
            "POST",
            "/api/voices",
            {"slug": "hero", "name": "   ", "source": "upload", "transcript": "   ", "wav_base64": b64},
        )
        assert status == 201
        assert data["voice"]["slug"] == "hero"
        assert data["voice"]["name"] == "hero"
        assert data["voice"]["source"] == "upload"
        assert data["voice"]["transcript"] is None

        # Duplicate with force=False -> 409 not_allowed
        status_dup, data_dup = _call(
            routes,
            "POST",
            "/api/voices",
            {"slug": "hero", "source": "record", "wav_base64": b64, "force": False},
        )
        assert status_dup == 409
        assert data_dup["error"]["kind"] == "not_allowed"

        # Duplicate with force=True while JobRunner busy -> 409 busy
        slot = runner.reserve("synth", "proj-a")
        assert slot is not None
        try:
            status_busy, data_busy = _call(
                routes,
                "POST",
                "/api/voices",
                {"slug": "hero", "source": "record", "wav_base64": b64, "force": True},
            )
            assert status_busy == 409
            assert data_busy["error"]["kind"] == "busy"
            assert data_busy["error"]["message"] == "SceneVoice is busy voicing."
        finally:
            runner.release(slot)

        # Duplicate with force=True when idle -> 201 overwrite
        b64_alt = base64.b64encode(_VALID_WAV_2S_ALT).decode("ascii")
        status_ow, data_ow = _call(
            routes,
            "POST",
            "/api/voices",
            {"slug": "hero", "name": "Hero v2", "source": "record", "transcript": "  Hi there  ", "wav_base64": b64_alt, "force": True},
        )
        assert status_ow == 201
        assert data_ow["voice"]["name"] == "Hero v2"
        assert data_ow["voice"]["source"] == "record"
        assert data_ow["voice"]["transcript"] == "Hi there"
    finally:
        runner.shutdown()


def test_p0_post_voices_body_cap_allows_36mib_while_other_routes_keep_64kib(tmp_path: Path) -> None:
    # P0: Only POST /api/voices carries the 36 MiB body cap; other routes keep the 64 KiB cap.
    routes, runner, _, _, _, _, _ = _setup(tmp_path)
    try:
        assert getattr(routes["/api/voices"]["POST"], "body_cap", None) == VOICES_CREATE_BODY_CAP
        assert VOICES_CREATE_BODY_CAP == 36 * 1024 * 1024
        assert getattr(routes["/api/voices/design"]["POST"], "body_cap", None) is None

        token = make_token()
        gate = make_gate(token, 8080)
        cookie_hdr = ("cookie", f"sv_session_8080={token}")
        # Create a > 64 KiB JSON body for POST /api/voices (2s WAV at 24kHz is ~96KB -> ~128KB base64).
        payload = json.dumps(
            {
                "slug": "big-clip",
                "source": "upload",
                "wav_base64": base64.b64encode(_VALID_WAV_2S).decode("ascii"),
            }
        ).encode("utf-8")
        assert len(payload) > 64 * 1024
        req_ok = Request(
            "POST",
            "/api/voices",
            headers=(
                ("host", "127.0.0.1:8080"),
                ("origin", "http://127.0.0.1:8080"),
                ("content-type", "application/json"),
                ("content-length", str(len(payload))),
                cookie_hdr,
            ),
            read_body=lambda n: payload[:n],
        )
        # Direct dispatch with open gate (check body cap handling):
        resp_ok = dispatch(req_ok, routes, lambda _r: None, 8080)
        assert resp_ok.status == 201

        # Same > 64 KiB payload to POST /api/voices/design is rejected with 413 bad_request.
        big_design = json.dumps({"prompt": "a" * (70 * 1024)}).encode("utf-8")
        req_big = Request(
            "POST",
            "/api/voices/design",
            headers=(
                ("host", "127.0.0.1:8080"),
                ("origin", "http://127.0.0.1:8080"),
                ("content-type", "application/json"),
                ("content-length", str(len(big_design))),
            ),
            read_body=lambda n: big_design[:n],
        )
        resp_big = dispatch(req_big, routes, lambda _r: None, 8080)
        assert resp_big.status == 413
        assert json.loads(resp_big.body)["error"]["kind"] == "bad_request"
        _ = gate
    finally:
        runner.shutdown()


@pytest.mark.parametrize(
    "bad_body",
    [
        pytest.param("not-a-dict", id="non-dict"),
        pytest.param({"slug": "ok", "source": "upload", "wav_base64": "AAAA", "extra": 1}, id="unknown-key"),
        pytest.param({"source": "upload", "wav_base64": "AAAA"}, id="missing-slug"),
        pytest.param({"slug": 123, "source": "upload", "wav_base64": "AAAA"}, id="non-string-slug"),
        pytest.param({"slug": "ok", "source": "upload", "wav_base64": "AAAA", "force": 1}, id="non-bool-force"),
        pytest.param({"slug": "ok", "name": 123, "source": "upload", "wav_base64": "AAAA"}, id="non-string-name"),
        pytest.param({"slug": "ok", "transcript": 123, "source": "upload", "wav_base64": "AAAA"}, id="non-string-transcript"),
        pytest.param({"slug": "ok", "source": "upload", "wav_base64": 123}, id="non-string-wav-base64"),
        pytest.param({"slug": "ok", "preview_id": 123}, id="non-string-preview-id"),
        pytest.param({"slug": "ok", "source": "upload"}, id="neither-wav-nor-preview"),
        pytest.param({"slug": "ok", "source": "upload", "wav_base64": "AAAA", "preview_id": "a" * 32}, id="both-wav-and-preview"),
        pytest.param({"slug": "ok", "source": "design", "wav_base64": "AAAA"}, id="upload-wrong-source"),
        pytest.param({"slug": "ok", "source": "upload", "wav_base64": "not!base64!"}, id="invalid-base64"),
        pytest.param({"slug": "ok", "source": "upload", "wav_base64": "éééé"}, id="non-ascii-base64"),
        pytest.param({"slug": "../escape", "source": "upload", "wav_base64": base64.b64encode(_VALID_WAV_2S).decode("ascii")}, id="invalid-slug"),
        pytest.param({"slug": "ok", "source": "upload", "preview_id": "a" * 32}, id="preview-wrong-source"),
    ],
)
def test_p0_post_voices_validation_rejects_malformed_requests(tmp_path: Path, bad_body: object) -> None:
    # P0: Strict POST /api/voices validation rejects malformed bodies with 400 bad_request.
    routes, runner, _, _, _, _, _ = _setup(tmp_path)
    try:
        status, data = _call(routes, "POST", "/api/voices", bad_body)
        assert status == 400
        assert data["error"]["kind"] == "bad_request"
    finally:
        runner.shutdown()


def test_p0_post_voices_rejects_decoded_wav_over_max_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # P0: Decoded WAV bytes > MAX_WAV_BYTES are rejected with 400 bad_request.
    import scenevoice.web.voice_routes as vr

    monkeypatch.setattr(vr, "MAX_WAV_BYTES", 1024)
    routes, runner, _, _, _, _, _ = _setup(tmp_path)
    try:
        oversized = base64.b64encode(b"x" * 1025).decode("ascii")
        status, data = _call(routes, "POST", "/api/voices", {"slug": "too-big", "source": "upload", "wav_base64": oversized})
        assert status == 400
        assert data["error"]["kind"] == "bad_request"
        assert MAX_WAV_BYTES > 1024
    finally:
        runner.shutdown()


def test_p0_voice_slug_design_does_not_collide_with_design_endpoints(tmp_path: Path) -> None:
    # P0: Valid slug "design" streams at GET /api/voices/design/audio.wav and deletes at DELETE /api/voices/design (never 405).
    routes, runner, env, _, _, _, _ = _setup(tmp_path)
    try:
        add_voice_bytes("design", _VALID_WAV_2S, name="Design Voice", source="upload", env=env)
        status_get, resp_get = _call(routes, "GET", "/api/voices/design/audio.wav")
        assert status_get == 200
        assert resp_get.body[:4] == b"RIFF"

        status_range, resp_range = _call(routes, "GET", "/api/voices/design/audio.wav", headers=(("range", "bytes=0-15"),))
        assert status_range == 206
        assert len(resp_range.body) == 16

        status_del, data_del = _call(routes, "DELETE", "/api/voices/design")
        assert status_del == 200
        assert data_del == {"deleted": "design"}

        status_after, data_after = _call(routes, "GET", "/api/voices/design/audio.wav")
        assert status_after == 404
        assert data_after["error"]["kind"] == "not_found"
    finally:
        runner.shutdown()


def test_p0_post_voices_design_spawns_equals_flags_evicts_prior_and_streams_digest_bound_preview(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0 + Security (write outside workspace): POST /api/voices/design uses =-joined flags, evicts prior preview under voices_lock,
    # serves digest-bound preview WAV (409 changed on Range if replaced on disk), and rejects non-32-hex IDs before filesystem access.
    stub = stub_cli(**_design_stub_spec(_VALID_WAV_2S, prompt="-warm narrator", transcript="Sample line."))
    routes, runner, _, launch_dir, _, _, _ = _setup(tmp_path, stub)
    try:
        status, data = _call(
            routes,
            "POST",
            "/api/voices/design",
            {"prompt": "-warm narrator", "text": "Sample line.", "model": "-custom-model"},
        )
        assert status == 200
        assert data["ok"] is True
        assert data.get("provider") == "local-http"
        pid1 = data["id"]
        assert re.fullmatch(r"[0-9a-f]{32}", pid1)
        assert data["audio_url"] == f"/api/voices/design/previews/{pid1}.wav"
        assert data["sha256"] == hashlib.sha256(_VALID_WAV_2S).hexdigest()
        assert data["transcript"] == "Sample line."
        assert data["design_prompt"] == "-warm narrator"
        assert data["previews"] == [
            {
                "id": pid1,
                "index": 1,
                "audio_url": f"/api/voices/design/previews/{pid1}.wav",
                "duration_s": 2.0,
                "sha256": hashlib.sha256(_VALID_WAV_2S).hexdigest(),
            }
        ]

        rec = stub.recording()
        assert rec["argv"][:2] == ["voices", "design"]
        assert "--prompt=-warm narrator" in rec["argv"]
        assert "--text=Sample line." in rec["argv"]
        assert "--model=-custom-model" in rec["argv"]
        assert any(arg.startswith("--out=") and arg.endswith(f"{pid1}.wav") for arg in rec["argv"])

        # Stream full and Range preview
        s_full, resp_full = _call(routes, "GET", data["audio_url"])
        assert s_full == 200
        assert resp_full.body == _VALID_WAV_2S
        s_rng, resp_rng = _call(routes, "GET", data["audio_url"], headers=(("range", "bytes=0-31"),))
        assert s_rng == 206
        assert resp_rng.body == _VALID_WAV_2S[:32]

        # Non-32-hex preview ID -> 404 before filesystem access
        s_bad, d_bad = _call(routes, "GET", "/api/voices/design/previews/not-hex.wav")
        assert s_bad == 404
        assert d_bad["error"]["kind"] == "not_found"

        # Tamper preview WAV on disk -> Range request returns 409 changed
        preview_file = _find_preview_file(launch_dir, pid1)
        preview_batch_dir = preview_file.parent
        preview_file.write_bytes(_VALID_WAV_2S_ALT)
        s_chg, d_chg = _call(routes, "GET", data["audio_url"], headers=(("range", "bytes=0-31"),))
        assert s_chg == 409
        assert d_chg["error"]["kind"] == "changed"

        # Second design evicts prior preview batch directory
        stub_cli(**_design_stub_spec(_VALID_WAV_2S_ALT, prompt="Crisp host", transcript="Second sample."))
        status2, data2 = _call(routes, "POST", "/api/voices/design", {"prompt": "Crisp host"})
        assert status2 == 200
        assert data2["ok"] is True
        pid2 = data2["id"]
        assert pid2 != pid1
        assert not preview_file.exists()
        assert not preview_batch_dir.exists()

        s_old, d_old = _call(routes, "GET", f"/api/voices/design/previews/{pid1}.wav")
        assert s_old == 404
        assert d_old["error"]["message"] == "Preview not found or expired."
    finally:
        runner.shutdown()


def test_p0_post_voices_design_validation_busy_cli_fail_scrub_and_502(stub_cli: Any, tmp_path: Path) -> None:
    # P0 + Security (key leak): POST /api/voices/design validates body, honors JobRunner busy, scrubs CLI FAIL output, and maps timeout/malformed to 502.
    stub = stub_cli(**_design_stub_spec(_VALID_WAV_2S))
    routes, runner, _, launch_dir, workspace, key_file, _ = _setup(tmp_path, stub, timeout=0.4)
    try:
        for bad in (
            "nope",
            {},
            {"prompt": "   "},
            {"prompt": "line1\nline2"},
            {"prompt": "ok", "text": "   "},
            {"prompt": "ok", "model": "   "},
            {"prompt": "ok", "extra": 1},
        ):
            st, d = _call(routes, "POST", "/api/voices/design", bad)
            assert st == 400
            assert d["error"]["kind"] == "bad_request"
        assert stub.calls() == []

        # Omitted or None text/model are accepted
        st_ok, d_ok = _call(routes, "POST", "/api/voices/design", {"prompt": "Warm", "text": None, "model": None})
        assert st_ok == 200
        assert d_ok["ok"] is True
        assert not any(a.startswith("--text=") or a.startswith("--model=") for a in stub.recording()["argv"])

        # Busy JobRunner -> 409 busy
        slot = runner.reserve("synth", "proj-a")
        assert slot is not None
        try:
            st_busy, d_busy = _call(routes, "POST", "/api/voices/design", {"prompt": "Warm"})
            assert st_busy == 409
            assert d_busy["error"]["kind"] == "busy"
        finally:
            runner.release(slot)

        # CLI FAIL stderr -> 200 {ok: False, failure: {message}} with scrubbed paths
        stub_cli(
            exit_code=1,
            stderr_lines=[f"scenevoice voices: FAIL failed near {launch_dir}/x and {workspace}/y using {key_file}"],
        )
        st_fail, d_fail = _call(routes, "POST", "/api/voices/design", {"prompt": "Warm"})
        assert st_fail == 200
        assert d_fail["ok"] is False
        msg = d_fail["failure"]["message"]
        assert str(launch_dir) not in msg
        assert str(workspace) not in msg
        assert str(key_file) not in msg
        assert "the key file" in msg

        # Malformed stdout on exit 0 -> 502 cli_failed
        stub_cli(stdout="{bad json")
        st_mal, d_mal = _call(routes, "POST", "/api/voices/design", {"prompt": "Warm"})
        assert st_mal == 502
        assert d_mal["error"]["kind"] == "cli_failed"

        # Timeout -> 502 cli_failed
        stub_cli(sleep=2.0)
        st_to, d_to = _call(routes, "POST", "/api/voices/design", {"prompt": "Warm"})
        assert st_to == 502
        assert d_to["error"]["kind"] == "cli_failed"
    finally:
        runner.shutdown()


def test_p0_post_voices_preview_save_preserves_sha256_defaults_transcript_and_clears_preview(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0: Preview-save preserves bit-exact SHA-256, defaults blank name to slug and omitted transcript to entry.text,
    # supports explicit transcript override and source="design", and unlinks/clears preview on success.
    stub = stub_cli(**_design_stub_spec(_VALID_WAV_2S, prompt="Deep documentary", transcript="Harbor dawn."))
    routes, runner, _, launch_dir, _, _, _ = _setup(tmp_path, stub)
    try:
        # Non-32-hex preview_id -> 404 before filesystem access
        st_bad, d_bad = _call(routes, "POST", "/api/voices", {"slug": "doc", "preview_id": "bad-id"})
        assert st_bad == 404
        assert d_bad["error"]["kind"] == "not_found"

        # Generate preview 1 and save with omitted source/name/transcript
        _, p1 = _call(routes, "POST", "/api/voices/design", {"prompt": "Deep documentary", "text": "Harbor dawn."})
        pid1 = p1["id"]
        batch_dir1 = _find_preview_file(launch_dir, pid1).parent
        st1, d1 = _call(routes, "POST", "/api/voices", {"slug": "doc-voice", "preview_id": pid1})
        assert st1 == 201
        assert d1["voice"]["slug"] == "doc-voice"
        assert d1["voice"]["name"] == "doc-voice"
        assert d1["voice"]["source"] == "design"
        assert d1["voice"]["sha256"] == p1["sha256"]
        assert d1["voice"]["transcript"] == "Harbor dawn."
        assert d1["voice"]["design_prompt"] == "Deep documentary"
        assert not batch_dir1.exists()

        # Re-saving same preview_id -> 404 expired
        st_again, d_again = _call(routes, "POST", "/api/voices", {"slug": "doc-voice-2", "preview_id": pid1})
        assert st_again == 404
        assert d_again["error"]["message"] == "Preview not found or expired."

        # Generate preview 2 and save with explicit source="design" and transcript override
        _, p2 = _call(routes, "POST", "/api/voices/design", {"prompt": "Deep documentary", "text": "Harbor dawn."})
        st2, d2 = _call(
            routes,
            "POST",
            "/api/voices",
            {"slug": "doc-override", "name": "Doc", "source": "design", "transcript": "Custom line", "preview_id": p2["id"]},
        )
        assert st2 == 201
        assert d2["voice"]["name"] == "Doc"
        assert d2["voice"]["transcript"] == "Custom line"
    finally:
        runner.shutdown()


def test_security_preview_save_missing_or_tampered_file_maps_cleanly_without_launch_dir_leak(
    stub_cli: Any, tmp_path: Path
) -> None:
    # Security (read outside workspace / path leak): Missing preview -> 404, tampered/symlink preview -> 409 changed,
    # never exposing launch_dir in error messages.
    stub = stub_cli(**_design_stub_spec(_VALID_WAV_2S, prompt="Warm", transcript="Hello."))
    routes, runner, _, launch_dir, _, _, _ = _setup(tmp_path, stub)
    try:
        # Case 1: unlinked preview file -> 404
        st_p1, p1 = _call(routes, "POST", "/api/voices/design", {"prompt": "Warm"})
        assert st_p1 == 200
        preview_path1 = _find_preview_file(launch_dir, p1["id"])
        preview_path1.unlink()
        st1, d1 = _call(routes, "POST", "/api/voices", {"slug": "gone", "preview_id": p1["id"]})
        assert st1 == 404
        assert d1["error"]["kind"] == "not_found"
        assert d1["error"]["message"] == "Preview not found or expired."
        assert str(launch_dir) not in d1["error"]["message"]

        # Case 2: SHA mismatch (tampered bytes) -> 409 changed
        _, p2 = _call(routes, "POST", "/api/voices/design", {"prompt": "Warm"})
        preview_path2 = _find_preview_file(launch_dir, p2["id"])
        preview_path2.write_bytes(_VALID_WAV_2S_ALT)
        st2, d2 = _call(routes, "POST", "/api/voices", {"slug": "tampered", "preview_id": p2["id"]})
        assert st2 == 409
        assert d2["error"]["kind"] == "changed"
        assert d2["error"]["message"] == "Preview audio changed; generate a new preview."
        assert str(launch_dir) not in d2["error"]["message"]

        # Case 3: symlink swap -> 409 changed without leaking launch_dir
        _, p3 = _call(routes, "POST", "/api/voices/design", {"prompt": "Warm"})
        preview_path3 = _find_preview_file(launch_dir, p3["id"])
        other = tmp_path / "other.wav"
        other.write_bytes(_VALID_WAV_2S)
        preview_path3.unlink()
        preview_path3.symlink_to(other)
        st3, d3 = _call(routes, "POST", "/api/voices", {"slug": "sym", "preview_id": p3["id"]})
        assert st3 == 409
        assert d3["error"]["kind"] == "changed"
        assert d3["error"]["message"] == "Preview audio changed; generate a new preview."
        assert str(launch_dir) not in d3["error"]["message"]
    finally:
        runner.shutdown()


def test_p1_preview_save_holds_voices_lock_preventing_mid_save_eviction(
    stub_cli: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P1: Concurrent POST /api/voices/design cannot evict the active preview while POST /api/voices preview-save is in progress.
    import scenevoice.web.voice_routes as vr

    stub = stub_cli(**_design_stub_spec(_VALID_WAV_2S, prompt="First", transcript="Hello."))
    routes, runner, _, _, _, _, _ = _setup(tmp_path, stub)
    try:
        st_p1, p1 = _call(routes, "POST", "/api/voices/design", {"prompt": "First"})
        assert st_p1 == 200
        pid1 = p1["id"]

        entered = threading.Event()
        release = threading.Event()
        real_add = vr.add_normalized_voice_bytes

        def paused_add(*args: Any, **kwargs: Any) -> Any:
            entered.set()
            assert release.wait(timeout=5.0)
            return real_add(*args, **kwargs)

        monkeypatch.setattr(vr, "add_normalized_voice_bytes", paused_add)
        save_res: dict[str, Any] = {}
        design_res: dict[str, Any] = {}

        def do_save() -> None:
            save_res["out"] = _call(routes, "POST", "/api/voices", {"slug": "saved-race", "preview_id": pid1})

        def do_design() -> None:
            design_res["out"] = _call(routes, "POST", "/api/voices/design", {"prompt": "Second"})

        t_save = threading.Thread(target=do_save)
        t_save.start()
        assert entered.wait(timeout=5.0)

        stub_cli(**_design_stub_spec(_VALID_WAV_2S_ALT, prompt="Second", transcript="World."))
        t_design = threading.Thread(target=do_design)
        t_design.start()
        # Design must wait on voices_lock before finishing while save is paused
        t_design.join(timeout=0.15)
        assert t_design.is_alive()

        release.set()
        t_save.join(timeout=5.0)
        t_design.join(timeout=5.0)
        assert not t_save.is_alive()
        assert not t_design.is_alive()
        assert save_res["out"][0] == 201
        assert design_res["out"][0] == 200
        assert design_res["out"][1]["ok"] is True
    finally:
        runner.shutdown()


def test_security_key_file_overlap_refuses_create_and_delete_without_touching_key_file(tmp_path: Path) -> None:
    # Security (write/delete outside workspace + key leak): overlapping key_file (lexical or resolved) refuses
    # POST /api/voices (force=False and force=True) and DELETE /api/voices/{slug} with fixed 409 not_allowed,
    # never leaking str(key_file) and leaving key_file intact.
    vdir = tmp_path / "voices"
    vdir.mkdir()
    key_inside = vdir / "keys.env"
    key_inside.write_text("OPENROUTER_API_KEY=sk-secret\n", encoding="utf-8")

    # Also test via symlinked voices_dir pointing to real dir containing key_file (resolved overlap)
    sym_vdir = tmp_path / "voices-link"
    sym_vdir.symlink_to(vdir)

    for chosen_dir in (vdir, sym_vdir):
        routes, runner, _, _, _, _, _ = _setup(
            tmp_path / ("case-" + chosen_dir.name),
            extra_env={"SCENEVOICE_VOICES_DIR": str(chosen_dir)},
            key_file=key_inside,
        )
        try:
            b64 = base64.b64encode(_VALID_WAV_2S).decode("ascii")
            for force in (False, True):
                st, d = _call(
                    routes,
                    "POST",
                    "/api/voices",
                    {"slug": "safe", "source": "upload", "wav_base64": b64, "force": force},
                )
                assert st == 409
                assert d["error"]["kind"] == "not_allowed"
                assert d["error"]["message"] == "Voice library cannot overlap the active key file."
                assert str(key_inside) not in d["error"]["message"]

            st_del, d_del = _call(routes, "DELETE", "/api/voices/safe")
            assert st_del == 409
            assert d_del["error"]["kind"] == "not_allowed"
            assert d_del["error"]["message"] == "Voice library cannot overlap the active key file."
            assert str(key_inside) not in d_del["error"]["message"]
            assert key_inside.read_text(encoding="utf-8") == "OPENROUTER_API_KEY=sk-secret\n"
        finally:
            runner.shutdown()


def test_security_delete_voice_corrupt_unexpected_child_busy_and_invalid_slug(tmp_path: Path) -> None:
    # Security (delete outside workspace): DELETE refuses unexpected child / missing voice.json with fixed 500 leaving files intact,
    # rejects invalid/missing slugs with 404, honors JobRunner busy (409), and GET audio.wav maps invalid/missing/corrupt cleanly.
    routes, runner, env, _, _, _, _ = _setup(tmp_path)
    try:
        # Invalid slug -> 404 before filesystem access
        st_inv_d, d_inv_d = _call(routes, "DELETE", "/api/voices/BAD_SLUG")
        assert st_inv_d == 404
        assert d_inv_d["error"]["kind"] == "not_found"
        st_inv_a, d_inv_a = _call(routes, "GET", "/api/voices/BAD_SLUG/audio.wav")
        assert st_inv_a == 404
        assert d_inv_a["error"]["kind"] == "not_found"

        # Missing voice -> 404
        st_miss, _ = _call(routes, "DELETE", "/api/voices/missing")
        assert st_miss == 404

        # Create valid voice, add unexpected child -> DELETE returns fixed 500 leaving all files intact
        add_voice_bytes("corrupt-child", _VALID_WAV_2S, name="C", source="upload", env=env)
        vroot = voices_dir(env)
        extra_file = vroot / "corrupt-child" / "stray.txt"
        extra_file.write_text("keep me", encoding="utf-8")
        st_c, d_c = _call(routes, "DELETE", "/api/voices/corrupt-child")
        assert st_c == 500
        assert d_c["error"]["kind"] == "internal_error"
        assert d_c["error"]["message"] == "Voice library entry is corrupted."
        assert str(vroot) not in d_c["error"]["message"]
        assert extra_file.exists()
        assert (vroot / "corrupt-child" / "reference.wav").exists()

        # Corrupt entry (symlink reference.wav) on GET audio.wav -> fixed 500 without path leak
        bad_audio_dir = vroot / "bad-audio"
        bad_audio_dir.mkdir(parents=True)
        target_wav = tmp_path / "outside.wav"
        target_wav.write_bytes(_VALID_WAV_2S)
        (bad_audio_dir / "reference.wav").symlink_to(target_wav)
        st_ca, d_ca = _call(routes, "GET", "/api/voices/bad-audio/audio.wav")
        assert st_ca == 500
        assert d_ca["error"]["kind"] == "internal_error"
        assert str(vroot) not in d_ca["error"]["message"]

        # Valid voice DELETE: busy -> 409, idle -> 200
        add_voice_bytes("removable", _VALID_WAV_2S, name="Rem", source="upload", env=env)
        slot = runner.reserve("synth", "proj-a")
        assert slot is not None
        try:
            st_b, d_b = _call(routes, "DELETE", "/api/voices/removable")
            assert st_b == 409
            assert d_b["error"]["kind"] == "busy"
        finally:
            runner.release(slot)

        st_ok, d_ok = _call(routes, "DELETE", "/api/voices/removable")
        assert st_ok == 200
        assert d_ok == {"deleted": "removable"}
        assert not (vroot / "removable").exists()
    finally:
        runner.shutdown()


def test_p1_shared_voices_lock_serializes_in_flight_add_against_list_and_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P1: Pausing POST /api/voices before os.rename (while .slug-*.tmp exists in voices_dir) causes
    # overlapping GET /api/voices and GET /api/catalog to wait cleanly on voices_lock without VoiceCorruptError.
    routes, runner, env, _, _, _, voices_lock = _setup(tmp_path)
    catalog_routes = get_catalog(env, voices_lock=voices_lock)
    try:
        entered = threading.Event()
        release = threading.Event()
        real_rename = os.rename

        def paused_rename(src: Any, dst: Any) -> None:
            if ".new-voice-" in str(src):
                entered.set()
                assert release.wait(timeout=5.0)
            real_rename(src, dst)

        monkeypatch.setattr(os, "rename", paused_rename)
        b64 = base64.b64encode(_VALID_WAV_2S).decode("ascii")
        add_out: dict[str, Any] = {}
        list_out: dict[str, Any] = {}
        cat_out: dict[str, Any] = {}

        t_add = threading.Thread(
            target=lambda: add_out.setdefault(
                "res", _call(routes, "POST", "/api/voices", {"slug": "new-voice", "source": "upload", "wav_base64": b64})
            )
        )
        t_add.start()
        assert entered.wait(timeout=5.0)

        t_list = threading.Thread(target=lambda: list_out.setdefault("res", _call(routes, "GET", "/api/voices")))
        t_cat = threading.Thread(target=lambda: cat_out.setdefault("res", _call(catalog_routes, "GET", "/api/catalog")))
        t_list.start()
        t_cat.start()
        t_list.join(timeout=0.15)
        assert t_list.is_alive()
        assert t_cat.is_alive()

        release.set()
        t_add.join(timeout=5.0)
        t_list.join(timeout=5.0)
        t_cat.join(timeout=5.0)

        assert add_out["res"][0] == 201
        assert list_out["res"][0] == 200
        assert [v["slug"] for v in list_out["res"][1]["voices"]] == ["new-voice"]
        assert cat_out["res"][0] == 200
        assert [v["slug"] for v in cat_out["res"][1]["custom_voices"]] == ["new-voice"]
    finally:
        runner.shutdown()


def test_p0_run_web_wires_voice_routes_and_shared_voices_lock(tmp_path: Path, loopback_only: None) -> None:
    # P0: run_web wires /api/voices routes into the HTTP server alongside /api/catalog.
    from web_http_helper import parse_response, raw_exchange

    workspace = tmp_path / "ws"
    workspace.mkdir()
    key_file = tmp_path / "keys.env"
    key_file.write_text("", encoding="utf-8")
    vdir = tmp_path / "voices"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SCENEVOICE_KEYS_FILE": str(key_file),
        "SCENEVOICE_VOICES_DIR": str(vdir),
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    }
    link_box: list[str] = []
    observed: dict[str, Any] = {}

    def check_server(server: Any) -> None:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.port
            url = link_box[0]
            token = url.split("token=", 1)[1]
            raw_redeem = raw_exchange(port, f"GET /?token={token} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode("ascii"))
            redeem_resp = parse_response(raw_redeem)
            cookie = redeem_resp.headers["set-cookie"][0].split(";", 1)[0]
            raw_voices = raw_exchange(
                port,
                f"GET /api/voices HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nCookie: {cookie}\r\nConnection: close\r\n\r\n".encode("ascii"),
            )
            voices_resp = parse_response(raw_voices)
            observed["status"] = voices_resp.status
            observed["body"] = json.loads(voices_resp.body)
        finally:
            server.shutdown()
            thread.join(timeout=5.0)

    rc = run_web(
        port=0,
        no_open=False,
        opener=lambda u: link_box.append(u),
        environ=env,
        serve=check_server,
        workspace=workspace,
        key_file=key_file,
    )
    assert rc == 0
    assert observed["status"] == 200
    assert observed["body"]["voices"] == []
    assert observed["body"]["design"]["configured"] is False


# ---------------------------------------------------------------------------
# Slice B: Hosted ElevenLabs voice design, save-remote, upload, unlink, delete
# ---------------------------------------------------------------------------

_EL_PROMPT = "Warm, resonant baritone documentary narrator with calm studio pacing."
_EL_TEXT = (
    "The morning sun rose quietly over the harbor, casting warm golden light across the calm water "
    "as boats drifted past the stone pier."
)


def _el_design_stub_spec(
    wavs: tuple[bytes, ...] = (_VALID_WAV_2S, _VALID_WAV_2S_ALT),
    *,
    prompt: str = _EL_PROMPT,
    transcript: str = _EL_TEXT,
    include_manifest: bool = True,
    override_sha: str | None = None,
) -> dict[str, Any]:
    files: dict[str, str] = {}
    previews: list[dict[str, Any]] = []
    for idx, wav in enumerate(wavs, start=1):
        fname = f"preview-{idx}.wav"
        files[fname] = wav.hex()
        previews.append(
            {
                "index": idx,
                "file": fname,
                "generated_voice_id": f"gen-secret-id-{idx}",
                "duration_s": 2.0,
                "sha256": override_sha if override_sha is not None else hashlib.sha256(wav).hexdigest(),
            }
        )
    manifest = {
        "provider": "elevenlabs",
        "design_prompt": prompt,
        "transcript": transcript,
        "previews": previews,
    }
    if include_manifest:
        files["design.json"] = json.dumps(manifest).encode("utf-8").hex()
    return {
        "write_out_dir_hex": files,
        "stdout": json.dumps({"dir": "/fake/batch/dir", **manifest}),
    }


def test_p0_elevenlabs_design_constants_and_default_timeouts_match_synth() -> None:
    # P0: Mirrored ElevenLabs length bounds and 180s timeout match synth.elevenlabs_voices without importing synth in web routes.
    import inspect

    from scenevoice.synth import elevenlabs_voices as synth_el
    from scenevoice.web import voice_design_routes as dr
    from scenevoice.web import voice_elevenlabs_routes as er
    from scenevoice.web.voice_routes import VoiceRoutes

    assert dr.ELEVENLABS_PROMPT_MIN_CHARS == synth_el.VOICE_DESCRIPTION_MIN_CHARS == 20
    assert dr.ELEVENLABS_PROMPT_MAX_CHARS == synth_el.VOICE_DESCRIPTION_MAX_CHARS == 1000
    assert dr.ELEVENLABS_TEXT_MIN_CHARS == synth_el.DESIGN_TEXT_MIN_CHARS == 100
    assert dr.ELEVENLABS_TEXT_MAX_CHARS == synth_el.DESIGN_TEXT_MAX_CHARS == 1000
    assert dr.ELEVENLABS_VOICES_TIMEOUT_SECONDS == synth_el.ELEVENLABS_VOICES_TIMEOUT_SECONDS == 180.0
    assert er.ELEVENLABS_VOICES_TIMEOUT_SECONDS == 180.0

    sig_cls = inspect.signature(VoiceRoutes.__init__)
    sig_fn = inspect.signature(register_voice_routes)
    assert sig_cls.parameters["timeout"].default == 120.0
    assert sig_cls.parameters["elevenlabs_timeout"].default == 180.0
    assert sig_fn.parameters["timeout"].default == 120.0
    assert sig_fn.parameters["elevenlabs_timeout"].default == 180.0


def test_p0_post_voices_design_elevenlabs_multi_preview_batch_stream_evict_and_offline_save(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0 + Security (path/secret leak): POST /api/voices/design (provider="elevenlabs") spawns --provider elevenlabs --out-dir --progress json,
    # returns previews without generated_voice_id or server paths, streams digest-bound WAVs, evicts prior batch dir,
    # and allows 100% offline local-only save of any preview via POST /api/voices.
    stub = stub_cli(**_el_design_stub_spec())
    routes, runner, _, launch_dir, _, _, _ = _setup(tmp_path, stub)
    try:
        body = {
            "provider": "elevenlabs",
            "prompt": f"  {_EL_PROMPT}  ",
            "text": f"  {_EL_TEXT}  ",
            "model": "eleven_multilingual_ttv_v2",
            "confirm": {
                "provider": "elevenlabs",
                "prompt": _EL_PROMPT,
                "text": _EL_TEXT,
                "model": "eleven_multilingual_ttv_v2",
            },
        }
        st, data = _call(routes, "POST", "/api/voices/design", body)
        assert st == 200
        assert data["ok"] is True
        assert data["provider"] == "elevenlabs"
        assert data["transcript"] == _EL_TEXT
        assert data["design_prompt"] == _EL_PROMPT
        assert len(data["previews"]) == 2
        raw_json = json.dumps(data)
        assert "gen-secret-id" not in raw_json
        assert str(launch_dir) not in raw_json
        assert "/fake/batch/dir" not in raw_json

        rec = stub.recording()
        assert rec["argv"][:4] == ["voices", "design", "--provider", "elevenlabs"]
        assert f"--prompt={_EL_PROMPT}" in rec["argv"]
        assert f"--text={_EL_TEXT}" in rec["argv"]
        assert "--model=eleven_multilingual_ttv_v2" in rec["argv"]
        assert "--progress" in rec["argv"] and "json" in rec["argv"]
        out_dir_arg = next(a for a in rec["argv"] if a.startswith("--out-dir="))
        batch_dir1 = Path(out_dir_arg.split("=", 1)[1])
        assert batch_dir1.parent == launch_dir / "voice-design"
        assert re.fullmatch(r"[0-9a-f]{32}", batch_dir1.name)

        p1, p2 = data["previews"]
        assert p1["index"] == 1 and p2["index"] == 2
        s_wav1, r_wav1 = _call(routes, "GET", p1["audio_url"])
        assert s_wav1 == 200 and r_wav1.body == _VALID_WAV_2S
        s_wav2, r_wav2 = _call(routes, "GET", p2["audio_url"])
        assert s_wav2 == 200 and r_wav2.body == _VALID_WAV_2S_ALT

        # Second batch evicts prior batch dir completely
        stub_cli(**_el_design_stub_spec((_VALID_WAV_2S_ALT,)))
        st2, data2 = _call(
            routes,
            "POST",
            "/api/voices/design",
            {
                "provider": "elevenlabs",
                "prompt": _EL_PROMPT,
                "confirm": {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": None, "model": None},
            },
        )
        assert st2 == 200 and data2["ok"] is True
        assert not batch_dir1.exists()
        assert _call(routes, "GET", p1["audio_url"])[0] == 404

        # Offline save of ElevenLabs preview via POST /api/voices makes zero new subprocess calls and cleans up batch dir
        calls_before = len(stub.calls())
        batch_dir2 = Path(next(a for a in stub.recording()["argv"] if a.startswith("--out-dir=")).split("=", 1)[1])
        st_save, d_save = _call(routes, "POST", "/api/voices", {"slug": "el-local", "preview_id": data2["previews"][0]["id"]})
        assert st_save == 201
        assert d_save["voice"]["slug"] == "el-local"
        assert d_save["voice"]["elevenlabs"] is None
        assert len(stub.calls()) == calls_before
        assert not batch_dir2.exists()
    finally:
        runner.shutdown()


def test_security_paid_call_without_confirm_elevenlabs_design_validation_and_confirm_gate(
    stub_cli: Any, tmp_path: Path
) -> None:
    # Security (paid call without confirm): ElevenLabs design enforces prompt/text bounds, _opt_printable strictness,
    # exact confirm key set/types (400) and value match (409 changed) before spawn; local-http rejects unexpected confirm (400).
    stub = stub_cli(**_el_design_stub_spec())
    routes, runner, _, _, _, _, _ = _setup(tmp_path, stub)
    try:
        valid_confirm = {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": None, "model": None}
        bad_400 = [
            {"provider": "unknown", "prompt": _EL_PROMPT},
            {"provider": None, "prompt": _EL_PROMPT},
            {"provider": "local-http", "prompt": "Warm", "confirm": valid_confirm},
            {"provider": "elevenlabs", "prompt": "too short", "confirm": {**valid_confirm, "prompt": "too short"}},
            {"provider": "elevenlabs", "prompt": "a" * 1001, "confirm": {**valid_confirm, "prompt": "a" * 1001}},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": "short text", "confirm": {**valid_confirm, "text": "short text"}},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": "a" * 1001, "confirm": {**valid_confirm, "text": "a" * 1001}},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": "   ", "confirm": valid_confirm},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "model": "   ", "confirm": valid_confirm},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "confirm": {"provider": "elevenlabs", "prompt": _EL_PROMPT}},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "confirm": {**valid_confirm, "extra": 1}},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "confirm": {**valid_confirm, "text": 123}},
        ]
        for body in bad_400:
            st, d = _call(routes, "POST", "/api/voices/design", body)
            assert st == 400, f"expected 400 for {body}, got {st}: {d}"
            assert d["error"]["kind"] == "bad_request"

        bad_409 = [
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "confirm": {**valid_confirm, "provider": "local-http"}},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "confirm": {**valid_confirm, "prompt": "Different prompt text here"}},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": _EL_TEXT, "confirm": {**valid_confirm, "text": None}},
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "model": "m1", "confirm": {**valid_confirm, "model": "m2"}},
        ]
        for body in bad_409:
            st, d = _call(routes, "POST", "/api/voices/design", body)
            assert st == 409, f"expected 409 for {body}, got {st}: {d}"
            assert d["error"]["kind"] == "changed"

        assert stub.calls() == []

        # Positive control: exact matching confirm spawns CLI
        st_ok, d_ok = _call(routes, "POST", "/api/voices/design", {"provider": "elevenlabs", "prompt": _EL_PROMPT, "confirm": valid_confirm})
        assert st_ok == 200 and d_ok["ok"] is True
        assert len(stub.calls()) == 1
    finally:
        runner.shutdown()


def test_p0_post_voices_design_elevenlabs_failure_scrubbing_timeout_and_cleanup(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0 + Security (key/path leak): ElevenLabs design forwards scrubbed invalid_input (scrubbing voices_dir, launch_dir, workspace, key_file),
    # maps raw bad_key/quota/provider_down/missing_key/other to FIXED_FAILURE, and cleans up batch dir on error/timeout/malformed/mismatch.
    from scenevoice.web.progress_vocabulary import FIXED_FAILURE

    stub = stub_cli(**_el_design_stub_spec())
    routes, runner, env, launch_dir, workspace, key_file, _ = _setup(tmp_path, stub, elevenlabs_timeout=0.4)
    vdir = voices_dir(env)
    valid_body = {
        "provider": "elevenlabs",
        "prompt": _EL_PROMPT,
        "confirm": {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": None, "model": None},
    }
    try:
        # 1. invalid_input forwards scrubbed message including voices_dir scrubbing
        stub_cli(
            exit_code=1,
            stderr_lines=[
                json.dumps(
                    {
                        "event": "fail",
                        "command": "voices",
                        "kind": "invalid_input",
                        "status": 403,
                        "message": f"Paid plan needed near {vdir}/a {launch_dir}/b {workspace}/c {key_file}",
                    }
                )
            ],
        )
        st, d = _call(routes, "POST", "/api/voices/design", valid_body)
        assert st == 200 and d["ok"] is False
        assert d["failure"]["kind"] == "invalid_input"
        assert d["failure"]["status"] == 403
        msg = d["failure"]["message"]
        assert "Paid plan needed" in msg
        assert str(vdir) not in msg and str(launch_dir) not in msg and str(workspace) not in msg and str(key_file) not in msg
        assert "the key file" in msg
        assert list((launch_dir / "voice-design").iterdir()) == []

        # 2. bad_key/quota/provider_down/missing_key/other map raw provider text to FIXED_FAILURE
        for kind, code in (("bad_key", 401), ("quota", 429), ("provider_down", 503), ("missing_key", None), ("other", 500)):
            stub_cli(
                exit_code=1,
                stderr_lines=[
                    json.dumps({"event": "fail", "command": "voices", "kind": kind, "status": code, "message": "raw secret provider detail"})
                ],
            )
            st_k, d_k = _call(routes, "POST", "/api/voices/design", valid_body)
            assert st_k == 200 and d_k["ok"] is False
            assert d_k["failure"] == {"kind": kind, "message": FIXED_FAILURE, "status": code}

        # 3. Missing design.json or SHA mismatch -> 502 cli_failed + batch dir cleaned up
        stub_cli(**_el_design_stub_spec(include_manifest=False))
        assert _call(routes, "POST", "/api/voices/design", valid_body)[0] == 502
        assert list((launch_dir / "voice-design").iterdir()) == []

        stub_cli(**_el_design_stub_spec(override_sha="0" * 64))
        assert _call(routes, "POST", "/api/voices/design", valid_body)[0] == 502
        assert list((launch_dir / "voice-design").iterdir()) == []

        # 4. Timeout using elevenlabs_timeout -> 502 cli_failed + batch dir cleaned up
        stub_cli(sleep=2.0)
        st_to, d_to = _call(routes, "POST", "/api/voices/design", valid_body)
        assert st_to == 502 and d_to["error"]["kind"] == "cli_failed"
        assert list((launch_dir / "voice-design").iterdir()) == []
    finally:
        runner.shutdown()


def test_p0_post_voices_design_save_remote_happy_path_guards_and_partial_prefix(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0 + Security (paid call without confirm, key_file overlap, path leak): POST /api/voices/design/save-remote
    # enforces 64 KiB cap, exact keys, confirm gate, key-file overlap, ElevenLabs-only preview, digest check,
    # existing-slug preflight, spawns voices save-design, clears batch on success, and forwards partial-success prefix.
    stub = stub_cli(**_el_design_stub_spec())
    routes, runner, env, launch_dir, _, _, _ = _setup(tmp_path, stub)
    vdir = voices_dir(env)
    try:
        assert getattr(routes["/api/voices/design/save-remote"]["POST"], "body_cap", None) is None

        # Create an ElevenLabs batch
        st_des, des = _call(
            routes,
            "POST",
            "/api/voices/design",
            {
                "provider": "elevenlabs",
                "prompt": _EL_PROMPT,
                "confirm": {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": None, "model": None},
            },
        )
        assert st_des == 200 and des.get("ok") is True
        pid2 = des["previews"][1]["id"]
        batch_dir = Path(next(a for a in stub.recording()["argv"] if a.startswith("--out-dir=")).split("=", 1)[1])

        # 400 on unknown keys (e.g. transcript), whitespace-only name, non-bool force, bad confirm shape
        base_confirm = {"preview_id": pid2, "slug": "el-saved", "save_remote": True}
        for bad in (
            {"preview_id": pid2, "slug": "el-saved", "transcript": "nope", "confirm": base_confirm},
            {"preview_id": pid2, "slug": "el-saved", "name": "   ", "confirm": base_confirm},
            {"preview_id": pid2, "slug": "el-saved", "force": 1, "confirm": base_confirm},
            {"preview_id": pid2, "slug": "el-saved"},
            {"preview_id": pid2, "slug": "el-saved", "confirm": {"preview_id": pid2, "slug": "el-saved", "save_remote": "yes"}},
        ):
            st, d = _call(routes, "POST", "/api/voices/design/save-remote", bad)
            assert st == 400 and d["error"]["kind"] == "bad_request"

        # 409 changed on confirm mismatch (paid call without confirm)
        for bad_c in (
            {"preview_id": pid2, "slug": "other", "save_remote": True},
            {"preview_id": "a" * 32, "slug": "el-saved", "save_remote": True},
            {"preview_id": pid2, "slug": "el-saved", "save_remote": False},
        ):
            st, d = _call(routes, "POST", "/api/voices/design/save-remote", {"preview_id": pid2, "slug": "el-saved", "confirm": bad_c})
            assert st == 409 and d["error"]["kind"] == "changed"

        # Existing slug with force=False -> 409 not_allowed before spawn
        add_voice_bytes("taken", _VALID_WAV_2S, name="Taken", source="upload", env=env)
        calls_before = len(stub.calls())
        st_ex, d_ex = _call(
            routes,
            "POST",
            "/api/voices/design/save-remote",
            {"preview_id": pid2, "slug": "taken", "confirm": {"preview_id": pid2, "slug": "taken", "save_remote": True}},
        )
        assert st_ex == 409 and d_ex["error"]["kind"] == "not_allowed"
        assert len(stub.calls()) == calls_before

        # Partial-success prefix on kind="other" forwards scrubbed message
        stub_cli(
            exit_code=1,
            stderr_lines=[
                json.dumps(
                    {
                        "event": "fail",
                        "command": "voices",
                        "kind": "other",
                        "message": f"created ElevenLabs voice 'vid_1' for 'el-saved', but local save failed ({vdir}/el-saved)",
                    }
                )
            ],
        )
        st_ps, d_ps = _call(
            routes,
            "POST",
            "/api/voices/design/save-remote",
            {"preview_id": pid2, "slug": "el-saved", "confirm": base_confirm},
        )
        assert st_ps == 200 and d_ps["ok"] is False
        assert d_ps["failure"]["kind"] == "other"
        assert d_ps["failure"]["message"].startswith("created ElevenLabs voice ")
        assert str(vdir) not in d_ps["failure"]["message"]

        # Happy path: spawns voices save-design with --pick 2 --name=... --force --progress json and clears batch
        voice_payload = {"slug": "el-saved", "name": "-My Voice", "elevenlabs": {"voice_id": "vid_99", "ref_sha256": des["previews"][1]["sha256"]}}
        stub_cli(stdout=json.dumps(voice_payload))
        st_ok, d_ok = _call(
            routes,
            "POST",
            "/api/voices/design/save-remote",
            {"preview_id": pid2, "slug": "el-saved", "name": "-My Voice", "force": True, "confirm": base_confirm},
        )
        assert st_ok == 200 and d_ok == {"ok": True, "voice": voice_payload}
        rec = stub.recording()
        assert rec["argv"] == [
            "voices",
            "save-design",
            "el-saved",
            os.path.abspath(batch_dir),
            "--pick",
            "2",
            "--provider",
            "elevenlabs",
            "--name=-My Voice",
            "--force",
            "--progress",
            "json",
        ]
        assert not batch_dir.exists()

        # Non-ElevenLabs (local-http) preview -> 404 not_found
        stub_cli(**_design_stub_spec(_VALID_WAV_2S))
        _, loc = _call(routes, "POST", "/api/voices/design", {"prompt": "Local voice"})
        st_loc, d_loc = _call(
            routes,
            "POST",
            "/api/voices/design/save-remote",
            {"preview_id": loc["id"], "slug": "el-from-local", "confirm": {"preview_id": loc["id"], "slug": "el-from-local", "save_remote": True}},
        )
        assert st_loc == 404 and d_loc["error"]["kind"] == "not_found"

        # Tampered preview WAV -> 409 changed
        stub_cli(**_el_design_stub_spec((_VALID_WAV_2S,)))
        _, des2 = _call(
            routes,
            "POST",
            "/api/voices/design",
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "confirm": {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": None, "model": None}},
        )
        bdir2 = Path(next(a for a in stub.recording()["argv"] if a.startswith("--out-dir=")).split("=", 1)[1])
        (bdir2 / "preview-1.wav").write_bytes(_VALID_WAV_2S_ALT)
        pid_tamper = des2["previews"][0]["id"]
        st_t, d_t = _call(
            routes,
            "POST",
            "/api/voices/design/save-remote",
            {"preview_id": pid_tamper, "slug": "el-tamper", "confirm": {"preview_id": pid_tamper, "slug": "el-tamper", "save_remote": True}},
        )
        assert st_t == 409 and d_t["error"]["kind"] == "changed"
    finally:
        runner.shutdown()


def test_p0_post_voices_elevenlabs_upload_happy_path_verification_and_guards(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0 + Security (paid call without confirm): POST /api/voices/{slug}/elevenlabs/upload enforces slug/corrupt/already-linked/confirm
    # guards, spawns voices upload --provider elevenlabs [--name=...] [--remove-background-noise] --progress json,
    # and parses requires_verification from stderr JSON note event.
    stub = stub_cli()
    routes, runner, env, _, _, _, _ = _setup(tmp_path, stub)
    try:
        rec_local = add_voice_bytes("narrator", _VALID_WAV_2S, name="Narrator", source="upload", env=env)
        valid_confirm = {"slug": "narrator", "sha256": rec_local.sha256}

        # Invalid/missing slug -> 404; corrupt voice.json -> 500
        assert _call(routes, "POST", "/api/voices/BAD_SLUG/elevenlabs/upload", {"confirm": valid_confirm})[0] == 404
        assert _call(routes, "POST", "/api/voices/missing/elevenlabs/upload", {"confirm": {"slug": "missing", "sha256": "0" * 64}})[0] == 404
        corrupt_dir = voices_dir(env) / "corrupt-u"
        corrupt_dir.mkdir(parents=True)
        (corrupt_dir / "reference.wav").write_bytes(_VALID_WAV_2S)
        (corrupt_dir / "voice.json").write_text("{bad", encoding="utf-8")
        assert _call(routes, "POST", "/api/voices/corrupt-u/elevenlabs/upload", {"confirm": {"slug": "corrupt-u", "sha256": "0" * 64}})[0] == 500

        # 400 on bad body keys, whitespace name, non-bool remove_background_noise, missing/bad confirm
        for bad in (
            {"confirm": valid_confirm, "extra": 1},
            {"name": "   ", "confirm": valid_confirm},
            {"remove_background_noise": 1, "confirm": valid_confirm},
            {},
            {"confirm": {"slug": "narrator"}},
        ):
            st, d = _call(routes, "POST", "/api/voices/narrator/elevenlabs/upload", bad)
            assert st == 400 and d["error"]["kind"] == "bad_request"

        # 409 changed on confirm mismatch
        st_m, d_m = _call(
            routes,
            "POST",
            "/api/voices/narrator/elevenlabs/upload",
            {"confirm": {"slug": "narrator", "sha256": "f" * 64}},
        )
        assert st_m == 409 and d_m["error"]["kind"] == "changed"
        assert stub.calls() == []

        # Happy path with requires_verification note event
        uploaded_voice = {"slug": "narrator", "name": "Narrator", "elevenlabs": {"voice_id": "vid_up", "ref_sha256": rec_local.sha256}}
        stub_cli(
            stdout=json.dumps(uploaded_voice),
            stderr_lines=[json.dumps({"event": "note", "command": "voices", "message": "requires_verification"})],
        )
        st_ok, d_ok = _call(
            routes,
            "POST",
            "/api/voices/narrator/elevenlabs/upload",
            {"name": "-Studio Voice", "remove_background_noise": True, "confirm": valid_confirm},
        )
        assert st_ok == 200
        assert d_ok == {"ok": True, "voice": uploaded_voice, "requires_verification": True}
        assert stub.recording()["argv"] == [
            "voices",
            "upload",
            "narrator",
            "--provider",
            "elevenlabs",
            "--name=-Studio Voice",
            "--remove-background-noise",
            "--progress",
            "json",
        ]

        # Already linked -> 409 not_allowed without spawning
        set_voice_elevenlabs("narrator", ElevenLabsVoiceLink(voice_id="vid_up", ref_sha256=rec_local.sha256), env=env)
        calls_before = len(stub.calls())
        st_al, d_al = _call(routes, "POST", "/api/voices/narrator/elevenlabs/upload", {"confirm": valid_confirm})
        assert st_al == 409 and d_al["error"]["kind"] == "not_allowed"
        assert len(stub.calls()) == calls_before
    finally:
        runner.shutdown()


def test_p0_post_voices_elevenlabs_unlink_local_and_remote_guards(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0 + Security (paid call without confirm, path leak): POST /api/voices/{slug}/elevenlabs/unlink runs local-only
    # clear_voice_elevenlabs when delete_remote is false/omitted (rejecting unexpected confirm), and requires matching
    # confirm {slug, voice_id} when delete_remote is true, forwarding scrubbed "deleted ElevenLabs voice " prefix.
    stub = stub_cli()
    routes, runner, env, _, _, _, _ = _setup(tmp_path, stub)
    vdir = voices_dir(env)
    try:
        rec = add_voice_bytes("linked", _VALID_WAV_2S, name="Linked", source="upload", env=env)
        # Unlinked -> 409 not_allowed
        st_u, d_u = _call(routes, "POST", "/api/voices/linked/elevenlabs/unlink", {})
        assert st_u == 409 and d_u["error"]["kind"] == "not_allowed"

        set_voice_elevenlabs("linked", ElevenLabsVoiceLink(voice_id="vid_123", ref_sha256=rec.sha256), env=env)

        # Local-only rejects unexpected confirm key (400) and non-bool delete_remote (400)
        assert _call(routes, "POST", "/api/voices/linked/elevenlabs/unlink", {"confirm": {"slug": "linked", "voice_id": "vid_123"}})[0] == 400
        assert _call(routes, "POST", "/api/voices/linked/elevenlabs/unlink", {"delete_remote": "true"})[0] == 400

        # Local-only unlink succeeds with zero subprocess calls
        st_loc, d_loc = _call(routes, "POST", "/api/voices/linked/elevenlabs/unlink", {"delete_remote": False})
        assert st_loc == 200 and d_loc["ok"] is True
        assert d_loc["voice"]["elevenlabs"] is None
        assert stub.calls() == []

        # Re-link and test remote unlink
        set_voice_elevenlabs("linked", ElevenLabsVoiceLink(voice_id="vid_123", ref_sha256=rec.sha256), env=env)
        # Missing confirm -> 400; mismatched voice_id -> 409 changed
        assert _call(routes, "POST", "/api/voices/linked/elevenlabs/unlink", {"delete_remote": True})[0] == 400
        st_cm, d_cm = _call(
            routes,
            "POST",
            "/api/voices/linked/elevenlabs/unlink",
            {"delete_remote": True, "confirm": {"slug": "linked", "voice_id": "vid_wrong"}},
        )
        assert st_cm == 409 and d_cm["error"]["kind"] == "changed"
        assert stub.calls() == []

        # Partial-success prefix "deleted ElevenLabs voice " forwarded with voices_dir scrubbed
        stub_cli(
            exit_code=1,
            stderr_lines=[
                json.dumps(
                    {
                        "event": "fail",
                        "command": "voices",
                        "kind": "other",
                        "message": f"deleted ElevenLabs voice vid_123 remotely, but local unlink failed ({vdir}/linked)",
                    }
                )
            ],
        )
        st_pf, d_pf = _call(
            routes,
            "POST",
            "/api/voices/linked/elevenlabs/unlink",
            {"delete_remote": True, "confirm": {"slug": "linked", "voice_id": "vid_123"}},
        )
        assert st_pf == 200 and d_pf["ok"] is False
        assert d_pf["failure"]["message"].startswith("deleted ElevenLabs voice ")
        assert str(vdir) not in d_pf["failure"]["message"]

        # Happy path remote unlink
        unlinked_voice = {"slug": "linked", "name": "Linked", "elevenlabs": None}
        stub_cli(stdout=json.dumps(unlinked_voice))
        st_ok, d_ok = _call(
            routes,
            "POST",
            "/api/voices/linked/elevenlabs/unlink",
            {"delete_remote": True, "confirm": {"slug": "linked", "voice_id": "vid_123"}},
        )
        assert st_ok == 200 and d_ok == {"ok": True, "voice": unlinked_voice}
        assert stub.recording()["argv"] == ["voices", "unlink", "linked", "--provider", "elevenlabs", "--delete-remote", "--progress", "json"]
    finally:
        runner.shutdown()


def test_p0_post_voices_delete_remote_preflight_empty_stdout_and_key_file_overlap(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P0 + Security (paid call without confirm, delete outside workspace, key_file overlap):
    # POST /api/voices/{slug}/delete preflights via check_remove_voice (stray file -> 500 without spawn or path leak),
    # requires {delete_remote: true, confirm: {slug, voice_id}}, handles empty stdout on exit 0 -> 200 {ok: true, deleted: slug},
    # and enforces key_file overlap across all ElevenLabs routes.
    stub = stub_cli(stdout="", stderr_lines=[json.dumps({"event": "ok", "command": "voices", "message": "removed victim"})])
    routes, runner, env, _, _, _, _ = _setup(tmp_path, stub)
    vdir = voices_dir(env)
    try:
        rec = add_voice_bytes("victim", _VALID_WAV_2S, name="Victim", source="upload", env=env)
        # Unlinked -> 409 not_allowed
        st_un, d_un = _call(
            routes,
            "POST",
            "/api/voices/victim/delete",
            {"delete_remote": True, "confirm": {"slug": "victim", "voice_id": "vid_1"}},
        )
        assert st_un == 409 and d_un["error"]["kind"] == "not_allowed"

        set_voice_elevenlabs("victim", ElevenLabsVoiceLink(voice_id="vid_del", ref_sha256=rec.sha256), env=env)

        # 400 on delete_remote=False / missing confirm; 409 on confirm mismatch
        assert _call(routes, "POST", "/api/voices/victim/delete", {"delete_remote": False, "confirm": {"slug": "victim", "voice_id": "vid_del"}})[0] == 400
        assert _call(routes, "POST", "/api/voices/victim/delete", {"delete_remote": True, "confirm": {"slug": "victim", "voice_id": "wrong"}})[0] == 409

        # Stray file in voice dir -> check_remove_voice preflight returns 500 without spawning subprocess or leaking vdir
        stray = vdir / "victim" / "stray.txt"
        stray.write_text("do not touch", encoding="utf-8")
        st_cor, d_cor = _call(
            routes,
            "POST",
            "/api/voices/victim/delete",
            {"delete_remote": True, "confirm": {"slug": "victim", "voice_id": "vid_del"}},
        )
        assert st_cor == 500 and d_cor["error"]["kind"] == "internal_error"
        assert str(vdir) not in d_cor["error"]["message"]
        assert stub.calls() == []
        stray.unlink()

        # Happy path: empty stdout on exit 0 -> 200 {ok: true, deleted: "victim"}
        st_ok, d_ok = _call(
            routes,
            "POST",
            "/api/voices/victim/delete",
            {"delete_remote": True, "confirm": {"slug": "victim", "voice_id": "vid_del"}},
        )
        assert st_ok == 200 and d_ok == {"ok": True, "deleted": "victim"}
        assert stub.recording()["argv"] == ["voices", "remove", "victim", "--delete-remote", "--progress", "json"]
    finally:
        runner.shutdown()

    # Key-file overlap refuses upload, unlink, delete, and save-remote with 409 not_allowed
    ov_dir = tmp_path / "ov_voices"
    ov_dir.mkdir()
    ov_key = ov_dir / "keys.env"
    ov_key.write_text("ELEVENLABS_API_KEY=sk-test\n", encoding="utf-8")
    ov_routes, ov_runner, _, _, _, _, _ = _setup(
        tmp_path / "ov", stub, extra_env={"SCENEVOICE_VOICES_DIR": str(ov_dir)}, key_file=ov_key
    )
    try:
        for path, body in (
            ("/api/voices/design/save-remote", {"preview_id": "a" * 32, "slug": "s", "confirm": {"preview_id": "a" * 32, "slug": "s", "save_remote": True}}),
            ("/api/voices/s/elevenlabs/upload", {"confirm": {"slug": "s", "sha256": "0" * 64}}),
            ("/api/voices/s/elevenlabs/unlink", {}),
            ("/api/voices/s/delete", {"delete_remote": True, "confirm": {"slug": "s", "voice_id": "v1"}}),
        ):
            st_ov, d_ov = _call(ov_routes, "POST", path, body)
            assert st_ov == 409 and d_ov["error"]["kind"] == "not_allowed"
            assert str(ov_key) not in d_ov["error"]["message"]
    finally:
        ov_runner.shutdown()


def test_p1_in_flight_slug_and_save_remote_guards_block_conflicting_offline_post_voices(
    stub_cli: Any, tmp_path: Path
) -> None:
    # P1: While a hosted ElevenLabs mutation is in flight (voices_lock released), POST /api/voices (force=False)
    # returns 409 busy for slug == in_flight_slug (and for ANY preview_id when in_flight_save_remote is True),
    # while allowing unrelated offline uploads, and clears flags in finally.
    release_file = tmp_path / "release.flag"
    stub = stub_cli(
        wait_for_file=str(release_file),
        stdout=json.dumps({"slug": "busy-slug", "name": "Busy", "elevenlabs": {"voice_id": "v1", "ref_sha256": "0" * 64}}),
    )
    routes, runner, env, _, _, _, _ = _setup(tmp_path, stub)
    try:
        # Prepare ElevenLabs preview batch first
        stub_cli(**_el_design_stub_spec())
        st_des, des = _call(
            routes,
            "POST",
            "/api/voices/design",
            {"provider": "elevenlabs", "prompt": _EL_PROMPT, "confirm": {"provider": "elevenlabs", "prompt": _EL_PROMPT, "text": None, "model": None}},
        )
        assert st_des == 200 and des.get("ok") is True
        pid1, pid2 = des["previews"][0]["id"], des["previews"][1]["id"]

        # Switch stub to wait_for_file for save-remote
        stub_cli(
            wait_for_file=str(release_file),
            stdout=json.dumps({"slug": "busy-slug", "name": "Busy", "elevenlabs": {"voice_id": "v1", "ref_sha256": des["previews"][0]["sha256"]}}),
        )
        save_out: dict[str, Any] = {}
        t_save = threading.Thread(
            target=lambda: save_out.setdefault(
                "res",
                _call(
                    routes,
                    "POST",
                    "/api/voices/design/save-remote",
                    {"preview_id": pid1, "slug": "busy-slug", "confirm": {"preview_id": pid1, "slug": "busy-slug", "save_remote": True}},
                ),
            )
        )
        t_save.start()

        # Wait until child has started
        import time

        deadline = time.monotonic() + 5.0
        while len(stub.events()) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)

        b64 = base64.b64encode(_VALID_WAV_2S).decode("ascii")
        # 1. Same slug offline upload -> 409 busy
        st_same, d_same = _call(routes, "POST", "/api/voices", {"slug": "busy-slug", "source": "upload", "wav_base64": b64})
        assert st_same == 409 and d_same["error"]["kind"] == "busy"
        assert d_same["error"]["message"] == "SceneVoice is busy updating voices."

        # 2. ANY preview_id offline save during in_flight_save_remote -> 409 busy
        st_prev, d_prev = _call(routes, "POST", "/api/voices", {"slug": "other-slug", "preview_id": pid2})
        assert st_prev == 409 and d_prev["error"]["kind"] == "busy"
        assert d_prev["error"]["message"] == "SceneVoice is busy updating voices."

        # 3. Unrelated offline upload (different slug, no preview_id) still succeeds without waiting on subprocess!
        st_ok, _ = _call(routes, "POST", "/api/voices", {"slug": "unrelated-slug", "source": "upload", "wav_base64": b64})
        assert st_ok == 201

        release_file.write_text("go", encoding="utf-8")
        t_save.join(timeout=5.0)
        assert not t_save.is_alive()
        assert save_out["res"][0] == 200 and save_out["res"][1]["ok"] is True

        # After completion, flags are cleared (same slug no longer returns busy; it returns normal 201 since stub didn't write disk)
        st_after, _ = _call(routes, "POST", "/api/voices", {"slug": "busy-slug", "source": "upload", "wav_base64": b64})
        assert st_after == 201
    finally:
        release_file.write_text("go", encoding="utf-8")
        runner.shutdown()
