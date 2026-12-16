"""`scenevoice voices` CLI wiring tests through `main` (WS77 Slice B)."""

from __future__ import annotations

import http.server
import io
import json
import math
import struct
import threading
import wave
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.io import wavfile

from scenevoice.cli.main import main


def _write_pcm16_wav(path: Path, *, duration_s: float = 2.0, freq: float = 440.0) -> Path:
    rate = 24000
    n_frames = int(rate * duration_s)
    samples = [
        int(round(0.5 * 32767.0 * math.sin(2.0 * math.pi * freq * i / rate)))
        for i in range(n_frames)
    ]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(struct.pack(f"<{n_frames}h", *samples))
    path.write_bytes(buf.getvalue())
    return path


@pytest.fixture
def voices_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "voices"
    monkeypatch.setenv("SCENEVOICE_VOICES_DIR", str(root))
    return root


def test_p0_voices_add_defaults_and_json_stdout(
    tmp_path: Path, voices_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # P0: `voices add` defaults --name to slug, sets source="upload", transcript=None,
    # and prints VoiceRecord JSON on stdout with exit 0.
    wav = _write_pcm16_wav(tmp_path / "sample.wav")
    rc = main(["voices", "add", "narrator-1", str(wav)])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    record = json.loads(captured.out)
    assert record["slug"] == "narrator-1"
    assert record["name"] == "narrator-1"
    assert record["source"] == "upload"
    assert record["transcript"] is None
    assert record["design_prompt"] is None
    assert (voices_env / "narrator-1" / "reference.wav").is_file()


def test_p1_voices_add_options_transcript_strip_and_force_overwrite(
    tmp_path: Path, voices_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # P1: `voices add` honors --name, strips --transcript (blank -> None), and overwrites with --force.
    wav1 = _write_pcm16_wav(tmp_path / "v1.wav", freq=440.0)
    wav2 = _write_pcm16_wav(tmp_path / "v2.wav", freq=660.0)

    rc = main(
        [
            "voices",
            "add",
            "hero",
            str(wav1),
            "--name",
            "Hero Voice",
            "--transcript",
            "  Hello world  ",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    first = json.loads(captured.out)
    assert first["name"] == "Hero Voice"
    assert first["transcript"] == "Hello world"

    rc = main(
        [
            "voices",
            "add",
            "hero",
            str(wav2),
            "--name",
            "Hero v2",
            "--transcript",
            "   ",
            "--force",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    second = json.loads(captured.out)
    assert second["name"] == "Hero v2"
    assert second["transcript"] is None
    assert second["sha256"] != first["sha256"]


def test_p0_voices_add_duplicate_without_force_fails_cleanly(
    tmp_path: Path, voices_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # P0: duplicate `voices add` without --force exits 1 with `scenevoice voices: FAIL ...` on stderr.
    wav1 = _write_pcm16_wav(tmp_path / "v1.wav", freq=440.0)
    wav2 = _write_pcm16_wav(tmp_path / "v2.wav", freq=660.0)
    assert main(["voices", "add", "dup-voice", str(wav1)]) == 0
    first = json.loads(capsys.readouterr().out)

    rc = main(["voices", "add", "dup-voice", str(wav2)])
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert captured.err.startswith("scenevoice voices: FAIL ")

    assert main(["voices", "show", "dup-voice"]) == 0
    assert json.loads(capsys.readouterr().out)["sha256"] == first["sha256"]


def test_security_write_outside_workspace_voices_cli_rejects_unsafe_slug(
    tmp_path: Path, voices_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Security (read/write/delete outside workspace): unsafe traversal slug fails cleanly across subcommands.
    wav = _write_pcm16_wav(tmp_path / "sample.wav")
    for argv in (
        ["voices", "add", "../escape", str(wav)],
        ["voices", "show", "../escape"],
        ["voices", "remove", "../escape"],
    ):
        rc = main(argv)
        captured = capsys.readouterr()
        assert rc == 1
        assert captured.out == ""
        assert captured.err.startswith("scenevoice voices: FAIL ")


def test_p0_voices_list_outputs_json_and_fails_on_corrupt_entry(
    tmp_path: Path, voices_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # P0: `voices list` prints [] when absent, sorted JSON list when populated,
    # and exits 1 with `scenevoice voices: FAIL ...` on corrupt entries.
    rc = main(["voices", "list"])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    assert json.loads(captured.out) == []
    assert not voices_env.exists()

    wav = _write_pcm16_wav(tmp_path / "sample.wav")
    assert main(["voices", "add", "z-voice", str(wav)]) == 0
    assert main(["voices", "add", "a-voice", str(wav)]) == 0
    capsys.readouterr()

    rc = main(["voices", "list"])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    listed = json.loads(captured.out)
    assert [entry["slug"] for entry in listed] == ["a-voice", "z-voice"]

    (voices_env / "a-voice" / "voice.json").write_text("{corrupt", encoding="utf-8")
    rc = main(["voices", "list"])
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert captured.err.startswith("scenevoice voices: FAIL ")


def test_p0_voices_show_outputs_record_json_and_fails_when_missing(
    tmp_path: Path, voices_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # P0: `voices show <slug>` prints VoiceRecord JSON on stdout (exit 0),
    # and exits 1 with `scenevoice voices: FAIL ...` on stderr when missing.
    rc = main(["voices", "show", "missing-voice"])
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert captured.err.startswith("scenevoice voices: FAIL ")

    wav = _write_pcm16_wav(tmp_path / "sample.wav")
    assert main(["voices", "add", "solo", str(wav), "--name", "Solo"]) == 0
    added = json.loads(capsys.readouterr().out)

    rc = main(["voices", "show", "solo"])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    assert json.loads(captured.out) == added


def test_p0_voices_remove_deletes_voice_with_stderr_confirmation_and_fails_when_missing(
    tmp_path: Path, voices_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # P0: `voices remove <slug>` deletes voice, prints `scenevoice voices: removed <slug>` on stderr
    # with empty stdout (exit 0), and exits 1 with `scenevoice voices: FAIL ...` when missing.
    rc = main(["voices", "remove", "ghost"])
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert captured.err.startswith("scenevoice voices: FAIL ")

    wav = _write_pcm16_wav(tmp_path / "sample.wav")
    assert main(["voices", "add", "temp-voice", str(wav)]) == 0
    capsys.readouterr()

    rc = main(["voices", "remove", "temp-voice"])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.out == ""
    assert captured.err == "scenevoice voices: removed temp-voice\n"
    assert not (voices_env / "temp-voice").exists()


def _make_pcm16_wav_bytes(
    *, rate: int = 16000, duration_s: float = 2.0, channels: int = 1, freq: float = 440.0, amp: float = 0.5
) -> bytes:
    n_frames = int(rate * duration_s)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as writer:
        writer.setnchannels(channels)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        if amp == 0.0:
            writer.writeframes(b"\x00\x00" * n_frames * channels)
        else:
            frames = bytearray()
            for i in range(n_frames):
                s = int(round(amp * 32767.0 * math.sin(2.0 * math.pi * freq * i / rate)))
                frames.extend(struct.pack("<h", s) * channels)
            writer.writeframes(bytes(frames))
    return buf.getvalue()


@contextmanager
def _design_http_stub(handler_fn):
    class _Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else b""
            status, headers, resp_body = handler_fn(self.path, dict(self.headers), body)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            if "Content-Length" not in headers:
                self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            if resp_body:
                self.wfile.write(resp_body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5.0)


def test_p1_voices_add_source_and_design_prompt_and_invalid_source_exits_2(
    tmp_path: Path, voices_env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # P1: `voices add` accepts --source {upload,record,design} and --design-prompt (blank -> None),
    # persists both in voice.json, and rejects invalid --source with argparse exit 2.
    wav = _write_pcm16_wav(tmp_path / "sample.wav")

    rc = main(
        [
            "voices",
            "add",
            "designed-one",
            str(wav),
            "--source",
            "design",
            "--design-prompt",
            "  Warm Irish storyteller  ",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0 and captured.err == ""
    rec = json.loads(captured.out)
    assert rec["source"] == "design"
    assert rec["design_prompt"] == "Warm Irish storyteller"
    saved = json.loads((voices_env / "designed-one" / "voice.json").read_text(encoding="utf-8"))
    assert saved["source"] == "design"
    assert saved["design_prompt"] == "Warm Irish storyteller"

    rc_blank = main(
        [
            "voices",
            "add",
            "recorded-one",
            str(wav),
            "--source",
            "record",
            "--design-prompt",
            "   ",
        ]
    )
    captured = capsys.readouterr()
    assert rc_blank == 0
    rec_blank = json.loads(captured.out)
    assert rec_blank["source"] == "record"
    assert rec_blank["design_prompt"] is None

    with pytest.raises(SystemExit) as exc_info:
        main(["voices", "add", "bad-src", str(wav), "--source", "bogus"])
    assert exc_info.value.code == 2
    assert "--source" in capsys.readouterr().err


def test_p0_voices_design_exit_codes_and_fail_fast_before_http(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0 / security (write outside workspace, key file & voice library protection):
    # argparse syntax errors exit 2; semantic/cross-flag errors and unsafe targets fail fast with exit 1
    # and zero HTTP requests, leaving existing library entries untouched.
    monkeypatch.setenv("SCENEVOICE_LOCAL_HTTP_URL", "http://127.0.0.1:8000")

    # Seed one saved voice to verify duplicate check and Voice Library protection.
    seed_wav = _write_pcm16_wav(tmp_path / "seed.wav")
    assert main(["voices", "add", "saved", str(seed_wav)]) == 0
    capsys.readouterr()
    saved_wav_path = voices_env / "saved" / "reference.wav"
    saved_json_path = voices_env / "saved" / "voice.json"
    orig_wav_bytes = saved_wav_path.read_bytes()
    orig_json_bytes = saved_json_path.read_bytes()

    # Syntax errors -> argparse exit 2.
    with pytest.raises(SystemExit) as missing_prompt:
        main(["voices", "design", "my-voice"])
    assert missing_prompt.value.code == 2
    assert "--prompt" in capsys.readouterr().err

    with pytest.raises(SystemExit) as unknown_flag:
        main(["voices", "design", "my-voice", "--prompt", "Warm", "--unknown-flag"])
    assert unknown_flag.value.code == 2
    capsys.readouterr()

    # Prepare unsafe --out targets.
    active_key_file = tmp_path / "keys-guard" / "keys.env"
    active_key_file.parent.mkdir(parents=True, exist_ok=True)
    active_key_file.write_text("OPENROUTER_API_KEY=secret\n", encoding="utf-8")

    existing_dir = tmp_path / "a-dir"
    existing_dir.mkdir()
    symlink_target = tmp_path / "sym.wav"
    symlink_target.symlink_to(tmp_path / "target.wav")
    alias_root = tmp_path / "voices-alias"
    alias_root.symlink_to(voices_env)
    alias_entry = tmp_path / "saved-alias"
    alias_entry.symlink_to(voices_env / "saved")

    fail_fast_cases = [
        # Both slug and --out (including empty string to verify `is not None`, not truthiness)
        ["voices", "design", "slug-a", "--out", str(tmp_path / "p.wav"), "--prompt", "Warm"],
        ["voices", "design", "", "--out", str(tmp_path / "p.wav"), "--prompt", "Warm"],
        ["voices", "design", "slug-a", "--out", "", "--prompt", "Warm"],
        # Neither slug nor --out
        ["voices", "design", "--prompt", "Warm"],
        # --name or --force with --out
        ["voices", "design", "--out", str(tmp_path / "p.wav"), "--prompt", "Warm", "--name", "Host"],
        ["voices", "design", "--out", str(tmp_path / "p.wav"), "--prompt", "Warm", "--force"],
        # Blank or non-printable --prompt, --text, --model
        ["voices", "design", "slug-a", "--prompt", "   "],
        ["voices", "design", "slug-a", "--prompt", "Warm\nvoice"],
        ["voices", "design", "slug-a", "--prompt", "Warm", "--text", "   "],
        ["voices", "design", "slug-a", "--prompt", "Warm", "--text", "Line\nbreak"],
        ["voices", "design", "slug-a", "--prompt", "Warm", "--model", "   "],
        ["voices", "design", "slug-a", "--prompt", "Warm", "--model", "bad\nmodel"],
        # Save mode target preflight: invalid slug & duplicate without --force
        ["voices", "design", "../escape", "--prompt", "Warm"],
        ["voices", "design", "saved", "--prompt", "Warm"],
        # Preview mode unsafe --out targets
        ["voices", "design", "--out", "", "--prompt", "Warm"],
        ["voices", "design", "--out", "   ", "--prompt", "Warm"],
        ["voices", "design", "--out", str(tmp_path / "missing-parent" / "out.wav"), "--prompt", "Warm"],
        ["voices", "design", "--out", str(symlink_target), "--prompt", "Warm"],
        ["voices", "design", "--out", str(existing_dir), "--prompt", "Warm"],
        ["voices", "design", "--out", str(active_key_file), "--prompt", "Warm"],
        ["voices", "design", "--out", str(voices_env), "--prompt", "Warm"],
        ["voices", "design", "--out", str(saved_wav_path), "--prompt", "Warm"],
        ["voices", "design", "--out", str(alias_root / "saved" / "reference.wav"), "--prompt", "Warm"],
        ["voices", "design", "--out", str(alias_entry / "reference.wav"), "--prompt", "Warm"],
    ]

    for argv in fail_fast_cases:
        rc = main(argv)
        captured = capsys.readouterr()
        assert rc == 1, f"expected exit 1 for {argv!r}, got {rc}"
        assert captured.out == "", f"expected empty stdout for {argv!r}, got {captured.out!r}"
        assert captured.err.startswith("scenevoice voices: FAIL "), (
            f"expected FAIL prefix for {argv!r}, got {captured.err!r}"
        )

    assert saved_wav_path.read_bytes() == orig_wav_bytes
    assert saved_json_path.read_bytes() == orig_json_bytes


def test_p0_voices_design_save_mode_stores_voice_and_never_reads_keys_or_dotenv(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0 / security (key leak): save mode strips prompt/text, uses default ~6s sample when --text omitted,
    # normalizes once via add_voice_bytes, prints VoiceRecord JSON, and never reads keys.env or ./.env.
    seen: list[tuple[dict[str, str], dict[str, Any]]] = []
    server_wav = _make_pcm16_wav_bytes(rate=16000, duration_s=2.0, channels=2, freq=440.0)

    def handler(path, headers, body):
        assert path == "/v1/audio/speech"
        seen.append(({k.lower(): v for k, v in headers.items()}, json.loads(body.decode("utf-8"))))
        return 200, {"Content-Type": "audio/wav"}, server_wav

    # Corrupt ./.env and keys.env with binary garbage; if either were opened as UTF-8, it would fail.
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_bytes(b"\xff\xfeOPENROUTER_API_KEY=leaked\n")
    keys_path = tmp_path / "keys-guard" / "keys.env"
    keys_path.parent.mkdir(parents=True, exist_ok=True)
    keys_path.write_bytes(b"\xff\xfeOPENROUTER_API_KEY=leaked\n")

    with _design_http_stub(handler) as port:
        monkeypatch.setenv("SCENEVOICE_LOCAL_HTTP_URL", f"http://127.0.0.1:{port}")
        rc = main(["voices", "design", "harbor", "--prompt", "  Warm documentary narrator  "])
        captured = capsys.readouterr()
        assert rc == 0 and captured.err == ""
        rec = json.loads(captured.out)
        assert rec["slug"] == "harbor"
        assert rec["name"] == "harbor"
        assert rec["source"] == "design"
        assert rec["design_prompt"] == "Warm documentary narrator"
        assert isinstance(rec["transcript"], str) and len(rec["transcript"]) >= 20
        assert seen[0][1]["input"] == rec["transcript"]
        assert seen[0][1]["instructions"] == "Warm documentary narrator"
        assert seen[0][1]["instruct"] == "Warm documentary narrator"
        assert seen[0][1]["task_type"] == "VoiceDesign"
        assert "authorization" not in seen[0][0]

        with wave.open(str(voices_env / "harbor" / "reference.wav"), "rb") as wf:
            assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (24000, 1, 2)

        # Force overwrite with explicit --text, --name, --model.
        rc2 = main(
            [
                "voices",
                "design",
                "harbor",
                "--prompt",
                "  Crisp host  ",
                "--text",
                "  Custom sample line.  ",
                "--name",
                "Harbor Host",
                "--model",
                "custom-design-model",
                "--force",
            ]
        )
        captured2 = capsys.readouterr()
        assert rc2 == 0 and captured2.err == ""
        rec2 = json.loads(captured2.out)
        assert rec2["name"] == "Harbor Host"
        assert rec2["transcript"] == "Custom sample line."
        assert rec2["design_prompt"] == "Crisp host"
        assert seen[1][1]["model"] == "custom-design-model"
        assert seen[1][1]["input"] == "Custom sample line."


def test_p0_voices_design_preview_mode_normalizes_writes_atomically_and_leaves_library_untouched(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: preview mode normalizes once via normalize_wav_bytes (rejecting silence/bad audio without writing),
    # writes --out atomically, prints compact JSON, never creates/mutates Voice Library,
    # and produces a WAV accepted by `voices add`.
    valid_wav = _make_pcm16_wav_bytes(rate=16000, duration_s=2.0, channels=2, freq=520.0)
    silent_wav = _make_pcm16_wav_bytes(rate=24000, duration_s=2.0, channels=1, amp=0.0)
    nan_buf = io.BytesIO()
    nan_samples = np.full(24000 * 2, np.nan, dtype=np.float32)
    wavfile.write(nan_buf, 24000, nan_samples)
    nan_wav = nan_buf.getvalue()

    replies = iter([valid_wav, silent_wav, nan_wav])

    def handler(path, headers, body):
        return 200, {"Content-Type": "audio/wav"}, next(replies)

    preview_path = tmp_path / "preview.wav"
    rejected_path = tmp_path / "rejected.wav"

    with _design_http_stub(handler) as port:
        monkeypatch.setenv("SCENEVOICE_LOCAL_HTTP_URL", f"http://127.0.0.1:{port}")
        rc = main(
            [
                "voices",
                "design",
                "--out",
                str(preview_path),
                "--prompt",
                "  Calm studio voice  ",
                "--text",
                "  Preview sample sentence.  ",
            ]
        )
        captured = capsys.readouterr()
        assert rc == 0 and captured.err == ""
        assert len(captured.out.strip().splitlines()) == 1
        info = json.loads(captured.out)
        assert set(info) == {"path", "duration_s", "sha256", "transcript", "design_prompt"}
        assert info["path"] == str(preview_path.resolve())
        assert info["transcript"] == "Preview sample sentence."
        assert info["design_prompt"] == "Calm studio voice"
        assert preview_path.is_file()
        assert not voices_env.exists()
        assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]

        with wave.open(str(preview_path), "rb") as wf:
            assert (wf.getframerate(), wf.getnchannels(), wf.getsampwidth()) == (24000, 1, 2)

        # Silence and NaN WAVs must fail normalization without writing rejected_path.
        for _ in range(2):
            rc_bad = main(["voices", "design", "--out", str(rejected_path), "--prompt", "Calm"])
            bad_cap = capsys.readouterr()
            assert rc_bad == 1
            assert bad_cap.out == ""
            assert bad_cap.err.startswith("scenevoice voices: FAIL ")
            assert not rejected_path.exists()

    # Preview file is accepted directly by `voices add`.
    rc_add = main(["voices", "add", "from-preview", str(preview_path), "--source", "design"])
    assert rc_add == 0
    capsys.readouterr()


def test_p0_voices_design_http_failure_and_default_model_hint(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: HTTP 4xx/5xx or unreadable WAV exits 1 without mutating library or --out;
    # appends SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL / --model hint on 4xx/5xx only when using default model.
    replies = iter(
        [
            (404, {}, b"model tts-1 not found"),
            (500, {}, b"internal error"),
            (404, {}, b"explicit model not found"),
            (200, {"Content-Type": "audio/wav"}, b"not-a-wav"),
        ]
    )

    def handler(path, headers, body):
        return next(replies)

    out_path = tmp_path / "never.wav"
    with _design_http_stub(handler) as port:
        monkeypatch.setenv("SCENEVOICE_LOCAL_HTTP_URL", f"http://127.0.0.1:{port}")

        # 404 with default model -> hint included.
        rc_404 = main(["voices", "design", "fail-slug", "--prompt", "Warm"])
        cap_404 = capsys.readouterr()
        assert rc_404 == 1 and cap_404.out == ""
        assert cap_404.err.startswith("scenevoice voices: FAIL ")
        assert "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL" in cap_404.err and "--model" in cap_404.err
        assert not voices_env.exists()

        # 500 with default model -> hint included, --out untouched.
        rc_500 = main(["voices", "design", "--out", str(out_path), "--prompt", "Warm"])
        cap_500 = capsys.readouterr()
        assert rc_500 == 1 and cap_500.out == ""
        assert "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL" in cap_500.err and "--model" in cap_500.err
        assert not out_path.exists()

        # 404 with explicit --model -> NO default-model hint.
        rc_explicit = main(["voices", "design", "fail-slug", "--prompt", "Warm", "--model", "my-design"])
        cap_explicit = capsys.readouterr()
        assert rc_explicit == 1 and cap_explicit.out == ""
        assert cap_explicit.err.startswith("scenevoice voices: FAIL ")
        assert "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL" not in cap_explicit.err

        # Unreadable WAV -> FAIL, no library mutation.
        rc_bad = main(["voices", "design", "fail-slug", "--prompt", "Warm"])
        cap_bad = capsys.readouterr()
        assert rc_bad == 1 and cap_bad.out == ""
        assert cap_bad.err.startswith("scenevoice voices: FAIL ")
        assert not voices_env.exists()
