"""`scenevoice voices` CLI wiring tests through `main` (WS77 Slice B)."""

from __future__ import annotations

import base64
import functools
import hashlib
import http.server
import io
import json
import math
import os
import struct
import sys
import threading
import wave
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.io import wavfile

import scenevoice.synth.elevenlabs_voices as el_voices
from scenevoice.cli.main import main
from scenevoice.synth.provider import ProviderError
from scenevoice.voices import (
    ElevenLabsVoiceLink,
    VoiceLibraryError,
    get_voice,
    set_voice_elevenlabs,
)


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


_VALID_EL_PROMPT = "Warm, clear documentary narrator with steady studio pacing"
_VALID_EL_TEXT = (
    "The morning sun rose quietly over the harbor, casting warm golden light across the calm water "
    "while distant gulls circled overhead."
)


def _make_pcm16_b64(*, duration_s: float = 2.0, freq: float = 440.0) -> str:
    rate = 24000
    n_frames = int(rate * duration_s)
    samples = [
        int(round(0.5 * 32767.0 * math.sin(2.0 * math.pi * freq * i / rate)))
        for i in range(n_frames)
    ]
    return base64.b64encode(struct.pack(f"<{n_frames}h", *samples)).decode("ascii")


def _patch_el_transport(monkeypatch: pytest.MonkeyPatch, fake_request: Any) -> None:
    monkeypatch.setattr(
        el_voices,
        "design_elevenlabs_voice",
        functools.partial(el_voices.design_elevenlabs_voice, request_fn=fake_request),
    )
    monkeypatch.setattr(
        el_voices,
        "create_elevenlabs_designed_voice",
        functools.partial(el_voices.create_elevenlabs_designed_voice, request_fn=fake_request),
    )
    monkeypatch.setattr(
        el_voices,
        "upload_elevenlabs_ivc",
        functools.partial(el_voices.upload_elevenlabs_ivc, request_fn=fake_request),
    )
    monkeypatch.setattr(
        el_voices,
        "delete_elevenlabs_voice",
        functools.partial(el_voices.delete_elevenlabs_voice, request_fn=fake_request),
    )


def test_p0_voices_design_elevenlabs_flag_guards_and_provider_separation(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: `--provider` defaults to local-http; cross-provider flag guards and ElevenLabs char bounds
    # fail offline with exit 1 and 0 HTTP calls; local-http still accepts short prompt/text.
    calls: list[str] = []

    def fail_if_called(url: str, *args: Any, **kwargs: Any) -> tuple[str, bytes]:
        calls.append(url)
        raise AssertionError(f"unexpected HTTP call to {url}")

    _patch_el_transport(monkeypatch, fail_if_called)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-key")
    monkeypatch.setenv("SCENEVOICE_LOCAL_HTTP_URL", "http://127.0.0.1:8000")

    out_dir = tmp_path / "out-dir"
    out_dir.mkdir()

    guard_cases = [
        # local-http rejects --out-dir and --save-remote
        ["voices", "design", "slug-a", "--prompt", "Warm", "--out-dir", str(out_dir)],
        ["voices", "design", "slug-a", "--prompt", "Warm", "--save-remote"],
        # elevenlabs rejects --out
        ["voices", "design", "--provider", "elevenlabs", "--out", str(tmp_path / "p.wav"), "--prompt", _VALID_EL_PROMPT],
        # elevenlabs requires SLUG or --out-dir, not both and not neither
        ["voices", "design", "--provider", "elevenlabs", "--prompt", _VALID_EL_PROMPT],
        ["voices", "design", "slug-a", "--provider", "elevenlabs", "--out-dir", str(out_dir), "--prompt", _VALID_EL_PROMPT],
        # elevenlabs rejects --name, --force, --save-remote with --out-dir
        ["voices", "design", "--provider", "elevenlabs", "--out-dir", str(out_dir), "--prompt", _VALID_EL_PROMPT, "--name", "N"],
        ["voices", "design", "--provider", "elevenlabs", "--out-dir", str(out_dir), "--prompt", _VALID_EL_PROMPT, "--force"],
        ["voices", "design", "--provider", "elevenlabs", "--out-dir", str(out_dir), "--prompt", _VALID_EL_PROMPT, "--save-remote"],
        # elevenlabs prompt/text bounds enforced offline (<20, >1000 prompt; <100, >1000 text)
        ["voices", "design", "slug-a", "--provider", "elevenlabs", "--prompt", "Too short"],
        ["voices", "design", "slug-a", "--provider", "elevenlabs", "--prompt", "a" * 1001],
        ["voices", "design", "slug-a", "--provider", "elevenlabs", "--prompt", _VALID_EL_PROMPT, "--text", "Too short sample text."],
        ["voices", "design", "slug-a", "--provider", "elevenlabs", "--prompt", _VALID_EL_PROMPT, "--text", "b" * 1001],
    ]

    for argv in guard_cases:
        rc = main(argv)
        captured = capsys.readouterr()
        assert rc == 1, f"expected exit 1 for {argv!r}, got {rc}"
        assert captured.out == ""
        assert captured.err.startswith("scenevoice voices: FAIL "), (
            f"expected FAIL prefix for {argv!r}, got {captured.err!r}"
        )

    assert calls == []


def test_security_write_outside_workspace_voices_design_elevenlabs_out_dir_preflight(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Security (write outside workspace / symlink / key file): `--out-dir` preflight rejects blank,
    # missing, symlinked dir, key-file overlap, Voice Library overlap in either direction,
    # symlinked/non-regular design.json, and existing symlinked/non-regular preview-<digits>.wav
    # offline before any network call.
    calls: list[str] = []

    def fail_if_called(url: str, *args: Any, **kwargs: Any) -> tuple[str, bytes]:
        calls.append(url)
        raise AssertionError(f"unexpected HTTP call to {url}")

    _patch_el_transport(monkeypatch, fail_if_called)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-key")

    voices_env.mkdir(parents=True, exist_ok=True)
    voices_child = voices_env / "nested"
    voices_child.mkdir()

    key_dir = tmp_path / "keys-dir"
    key_dir.mkdir()
    key_file = key_dir / "keys.env"
    key_file.write_text("ELEVENLABS_API_KEY=el-test-key\n", encoding="utf-8")
    xdg_key_dir = tmp_path / "xdg-cfg" / "scenevoice"
    xdg_key_dir.mkdir(parents=True, exist_ok=True)
    xdg_key_file = xdg_key_dir / "keys.env"
    xdg_key_file.write_text("ELEVENLABS_API_KEY=el-test-key\n", encoding="utf-8")
    monkeypatch.setenv("SCENEVOICE_KEYS_FILE", str(xdg_key_file))

    sym_dir = tmp_path / "sym-dir"
    real_dir = tmp_path / "real-dir"
    real_dir.mkdir()
    sym_dir.symlink_to(real_dir)

    dir_with_sym_manifest = tmp_path / "sym-manifest-dir"
    dir_with_sym_manifest.mkdir()
    (dir_with_sym_manifest / "design.json").symlink_to(tmp_path / "elsewhere.json")

    dir_with_dir_manifest = tmp_path / "dir-manifest-dir"
    dir_with_dir_manifest.mkdir()
    (dir_with_dir_manifest / "design.json").mkdir()

    dir_with_sym_preview = tmp_path / "sym-preview-dir"
    dir_with_sym_preview.mkdir()
    (dir_with_sym_preview / "preview-2.wav").symlink_to(tmp_path / "elsewhere.wav")

    dir_with_dir_preview = tmp_path / "dir-preview-dir"
    dir_with_dir_preview.mkdir()
    (dir_with_dir_preview / "preview-1.wav").mkdir()

    bad_dirs = [
        "   ",
        str(tmp_path / "does-not-exist"),
        str(sym_dir),
        str(xdg_key_dir),
        str(tmp_path / "xdg-cfg"),
        str(voices_env),
        str(voices_child),
        str(tmp_path),  # parent of voices_env (voices_root.is_relative_to(dir_resolved))
        str(dir_with_sym_manifest),
        str(dir_with_dir_manifest),
        str(dir_with_sym_preview),
        str(dir_with_dir_preview),
    ]

    for bad in bad_dirs:
        rc = main(
            [
                "voices",
                "design",
                "--provider",
                "elevenlabs",
                "--out-dir",
                bad,
                "--prompt",
                _VALID_EL_PROMPT,
            ]
        )
        captured = capsys.readouterr()
        assert rc == 1, f"expected exit 1 for --out-dir {bad!r}, got {rc}"
        assert captured.out == ""
        assert captured.err.startswith("scenevoice voices: FAIL "), (
            f"expected FAIL prefix for --out-dir {bad!r}, got {captured.err!r}"
        )

    assert calls == []


def test_p0_voices_design_elevenlabs_out_dir_writes_manifest_and_previews(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: `voices design --provider elevenlabs --out-dir DIR` sends auto_generate_text=true when
    # --text is omitted, writes atomic preview-{i}.wav + design.json, and prints structured JSON.
    seen_payloads: list[dict[str, Any]] = []
    pcm1 = _make_pcm16_b64(freq=440.0)
    pcm2 = _make_pcm16_b64(freq=660.0)

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        assert url.endswith("/v1/text-to-voice/design?output_format=pcm_24000")
        assert body is not None
        seen_payloads.append(json.loads(body.decode("utf-8")))
        resp = {
            "previews": [
                {"generated_voice_id": "gen_1", "audio_base_64": pcm1},
                {"generated_voice_id": "gen_2", "audio_base_64": pcm2},
            ],
            "text": "Auto generated ElevenLabs sample sentence with plenty of words for previewing.",
        }
        return "application/json", json.dumps(resp).encode("utf-8")

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-key")

    out_dir = tmp_path / "design-out"
    out_dir.mkdir()

    rc = main(
        [
            "voices",
            "design",
            "--provider",
            "elevenlabs",
            "--out-dir",
            str(out_dir),
            "--prompt",
            f"  {_VALID_EL_PROMPT}  ",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    assert seen_payloads[0]["auto_generate_text"] is True
    assert "text" not in seen_payloads[0]

    stdout_doc = json.loads(captured.out)
    manifest = json.loads((out_dir / "design.json").read_text(encoding="utf-8"))
    assert manifest["provider"] == "elevenlabs"
    assert manifest["design_prompt"] == _VALID_EL_PROMPT
    assert manifest["transcript"] == "Auto generated ElevenLabs sample sentence with plenty of words for previewing."
    assert len(manifest["previews"]) == 2
    assert [p["index"] for p in manifest["previews"]] == [1, 2]
    assert [p["file"] for p in manifest["previews"]] == ["preview-1.wav", "preview-2.wav"]
    assert [p["generated_voice_id"] for p in manifest["previews"]] == ["gen_1", "gen_2"]
    for item in manifest["previews"]:
        wav_bytes = (out_dir / item["file"]).read_bytes()
        assert hashlib.sha256(wav_bytes).hexdigest() == item["sha256"]
        assert item["duration_s"] > 1.5
    assert stdout_doc["provider"] == "elevenlabs"
    assert stdout_doc["previews"] == manifest["previews"]
    assert not [p for p in out_dir.iterdir() if p.name.endswith(".tmp")]


def test_p0_voices_design_elevenlabs_slug_local_and_save_remote(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: `voices design SLUG --provider elevenlabs` saves preview 1 locally (preserving existing
    # link on --force without --save-remote); `--save-remote` creates remote voice and stores
    # elevenlabs link; refuses `--save-remote --force` on already-linked SLUG with 0 HTTP calls.
    calls: list[str] = []
    pcm1 = _make_pcm16_b64(freq=440.0)
    pcm2 = _make_pcm16_b64(freq=550.0)

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        calls.append(url)
        if url.endswith("/v1/text-to-voice/design?output_format=pcm_24000"):
            resp = {
                "previews": [
                    {"generated_voice_id": "gen_first", "audio_base_64": pcm1 if len(calls) == 1 else pcm2},
                ],
                "text": _VALID_EL_TEXT,
            }
            return "application/json", json.dumps(resp).encode("utf-8")
        if url.endswith("/v1/text-to-voice"):
            return "application/json", json.dumps({"voice_id": "el_created_1"}).encode("utf-8")
        raise AssertionError(f"unexpected URL {url}")

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-key")

    # 1. --save-remote creates remote voice and links it.
    rc = main(
        [
            "voices",
            "design",
            "host-el",
            "--provider",
            "elevenlabs",
            "--prompt",
            _VALID_EL_PROMPT,
            "--text",
            _VALID_EL_TEXT,
            "--name",
            "Host EL",
            "--save-remote",
        ]
    )
    cap = capsys.readouterr()
    assert rc == 0 and cap.err == ""
    rec = json.loads(cap.out)
    assert rec["slug"] == "host-el"
    assert rec["name"] == "Host EL"
    assert rec["source"] == "design"
    assert rec["elevenlabs"] == {"voice_id": "el_created_1", "ref_sha256": rec["sha256"]}

    # 2. Refuses --save-remote --force on already-linked SLUG offline (0 HTTP calls).
    calls_before = len(calls)
    rc_refuse = main(
        [
            "voices",
            "design",
            "host-el",
            "--provider",
            "elevenlabs",
            "--prompt",
            _VALID_EL_PROMPT,
            "--save-remote",
            "--force",
        ]
    )
    cap_refuse = capsys.readouterr()
    assert rc_refuse == 1 and cap_refuse.out == ""
    assert cap_refuse.err.startswith("scenevoice voices: FAIL ")
    assert "unlink" in cap_refuse.err
    assert len(calls) == calls_before

    # 3. Local-only --force without --save-remote preserves existing elevenlabs link.
    rc_local = main(
        [
            "voices",
            "design",
            "host-el",
            "--provider",
            "elevenlabs",
            "--prompt",
            _VALID_EL_PROMPT,
            "--force",
        ]
    )
    cap_local = capsys.readouterr()
    assert rc_local == 0 and cap_local.err == ""
    rec2 = json.loads(cap_local.out)
    assert rec2["elevenlabs"]["voice_id"] == "el_created_1"
    assert rec2["elevenlabs"]["ref_sha256"] == rec["sha256"]


def test_p0_voices_save_design_verifies_manifest_and_wav_before_remote_create(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0 / Security (read outside workspace / symlink): `save-design` verifies manifest, refuses
    # traversal / symlinked manifest or WAV / swapped or modified preview WAV / already-linked SLUG
    # offline with 0 HTTP calls; on valid preview creates remote voice and stores exact verified bytes.
    calls: list[str] = []
    pcm1 = _make_pcm16_b64(freq=440.0)
    pcm2 = _make_pcm16_b64(freq=660.0)

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        calls.append(url)
        if url.endswith("/v1/text-to-voice/design?output_format=pcm_24000"):
            resp = {
                "previews": [
                    {"generated_voice_id": "gen_p1", "audio_base_64": pcm1},
                    {"generated_voice_id": "gen_p2", "audio_base_64": pcm2},
                ],
                "text": _VALID_EL_TEXT,
            }
            return "application/json", json.dumps(resp).encode("utf-8")
        if url.endswith("/v1/text-to-voice"):
            assert body is not None
            payload = json.loads(body.decode("utf-8"))
            assert payload["generated_voice_id"] == "gen_p2"
            assert payload["voice_description"] == _VALID_EL_PROMPT
            assert payload["voice_name"] == "Picked Host"
            return "application/json", json.dumps({"voice_id": "el_saved_2"}).encode("utf-8")
        raise AssertionError(f"unexpected URL {url}")

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test-key")

    design_dir = tmp_path / "d-out"
    design_dir.mkdir()
    assert (
        main(
            [
                "voices",
                "design",
                "--provider",
                "elevenlabs",
                "--out-dir",
                str(design_dir),
                "--prompt",
                _VALID_EL_PROMPT,
            ]
        )
        == 0
    )
    capsys.readouterr()
    calls.clear()

    # Positive path (explicit --provider elevenlabs).
    p2_bytes = (design_dir / "preview-2.wav").read_bytes()
    p2_sha = hashlib.sha256(p2_bytes).hexdigest()
    rc = main(
        [
            "voices",
            "save-design",
            "picked-voice",
            str(design_dir),
            "--pick",
            "2",
            "--provider",
            "elevenlabs",
            "--name",
            "Picked Host",
        ]
    )
    cap = capsys.readouterr()
    assert rc == 0 and cap.err == ""
    rec = json.loads(cap.out)
    assert rec["slug"] == "picked-voice"
    assert rec["source"] == "design"
    assert rec["sha256"] == p2_sha
    assert rec["elevenlabs"] == {"voice_id": "el_saved_2", "ref_sha256": p2_sha}
    assert (voices_env / "picked-voice" / "reference.wav").read_bytes() == p2_bytes
    assert len(calls) == 1
    calls.clear()

    # Refuses already-linked SLUG even with --force (0 HTTP calls, omitted --provider default).
    rc_linked = main(["voices", "save-design", "picked-voice", str(design_dir), "--pick", "2", "--force"])
    cap_linked = capsys.readouterr()
    assert rc_linked == 1 and cap_linked.out == "" and cap_linked.err.startswith("scenevoice voices: FAIL ")
    assert calls == []

    # Swapped/modified preview WAV -> offline FAIL with 0 HTTP calls.
    (design_dir / "preview-1.wav").write_bytes(p2_bytes)
    rc_swap = main(["voices", "save-design", "swapped-slug", str(design_dir), "--pick", "1"])
    cap_swap = capsys.readouterr()
    assert rc_swap == 1 and cap_swap.out == "" and cap_swap.err.startswith("scenevoice voices: FAIL ")
    assert "sha256" in cap_swap.err.lower()
    assert calls == []

    # Path traversal in manifest `file` -> offline FAIL with 0 HTTP calls.
    bad_dir = tmp_path / "bad-manifest"
    bad_dir.mkdir()
    manifest = json.loads((design_dir / "design.json").read_text(encoding="utf-8"))
    manifest["previews"][0]["file"] = "../d-out/preview-2.wav"
    (bad_dir / "design.json").write_text(json.dumps(manifest), encoding="utf-8")
    rc_trav = main(["voices", "save-design", "trav-slug", str(bad_dir), "--pick", "1"])
    cap_trav = capsys.readouterr()
    assert rc_trav == 1 and cap_trav.out == "" and cap_trav.err.startswith("scenevoice voices: FAIL ")
    assert calls == []

    # Symlinked preview WAV -> offline FAIL with 0 HTTP calls.
    sym_dir = tmp_path / "sym-wav-dir"
    sym_dir.mkdir()
    orig_manifest = json.loads((design_dir / "design.json").read_text(encoding="utf-8"))
    (sym_dir / "design.json").write_text(json.dumps(orig_manifest), encoding="utf-8")
    (sym_dir / "preview-2.wav").symlink_to(design_dir / "preview-2.wav")
    rc_sym = main(["voices", "save-design", "sym-slug", str(sym_dir), "--pick", "2"])
    cap_sym = capsys.readouterr()
    assert rc_sym == 1 and cap_sym.out == "" and cap_sym.err.startswith("scenevoice voices: FAIL ")
    assert calls == []

    # Symlinked design.json -> offline FAIL with 0 HTTP calls (including when O_NOFOLLOW is absent, as on Windows).
    sym_manifest_dir = tmp_path / "sym-manifest-dir"
    sym_manifest_dir.mkdir()
    (sym_manifest_dir / "design.json").symlink_to(design_dir / "design.json")
    (sym_manifest_dir / "preview-2.wav").write_bytes(p2_bytes)
    rc_sym_m = main(["voices", "save-design", "sym-m-slug", str(sym_manifest_dir), "--pick", "2"])
    cap_sym_m = capsys.readouterr()
    assert rc_sym_m == 1 and cap_sym_m.out == "" and cap_sym_m.err.startswith("scenevoice voices: FAIL ")
    assert calls == []

    with monkeypatch.context() as mp:
        mp.delattr(os, "O_NOFOLLOW", raising=False)
        rc_sym_win = main(["voices", "save-design", "sym-win-slug", str(sym_manifest_dir), "--pick", "2"])
        cap_sym_win = capsys.readouterr()
        assert rc_sym_win == 1 and cap_sym_win.out == "" and cap_sym_win.err.startswith("scenevoice voices: FAIL ")
        assert calls == []


def test_p0_voices_upload_verifies_wav_links_and_handles_notes_and_free_tier(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0 / Security (key leak): `voices upload` validates --name, checks live reference.wav sha256
    # offline before HTTP, sends description=record.design_prompt + remove_background_noise,
    # emits stderr NOTE on requires_verification, refuses already-linked SLUG, and surfaces Free-tier
    # refusal cleanly without leaking key.
    calls: list[bytes] = []
    secret = "  el-upload-secret-key-999  "

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        assert url.endswith("/v1/voices/add")
        assert body is not None
        calls.append(body)
        if len(calls) == 1:
            return "application/json", json.dumps({"voice_id": "el_ivc_1", "requires_verification": True}).encode("utf-8")
        raise ProviderError(
            f"ElevenLabs HTTP 400: can_not_use_instant_voice_cloning key={secret}",
            status=400,
            transport=False,
            kind="invalid_input",
            error_code="can_not_use_instant_voice_cloning",
        )

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.setenv("ELEVENLABS_API_KEY", secret)

    wav = _write_pcm16_wav(tmp_path / "src.wav")
    assert (
        main(
            [
                "voices",
                "add",
                "narrator",
                str(wav),
                "--name",
                "Narrator",
                "--design-prompt",
                "Warm studio narrator",
            ]
        )
        == 0
    )
    capsys.readouterr()

    # Blank --name fails offline (0 HTTP calls).
    rc_bad_name = main(["voices", "upload", "narrator", "--name", "   "])
    cap_bad_name = capsys.readouterr()
    assert rc_bad_name == 1 and cap_bad_name.out == "" and cap_bad_name.err.startswith("scenevoice voices: FAIL ")
    assert calls == []

    # Happy upload (default --provider elevenlabs) with requires_verification=True.
    rc = main(["voices", "upload", "narrator", "--remove-background-noise"])
    cap = capsys.readouterr()
    assert rc == 0
    assert "scenevoice voices: NOTE " in cap.err
    assert "el-upload-secret-key-999" not in cap.err
    rec = json.loads(cap.out)
    assert rec["elevenlabs"] == {"voice_id": "el_ivc_1", "ref_sha256": rec["sha256"]}
    assert b"Warm studio narrator" in calls[0]
    assert b'name="remove_background_noise"\r\n\r\ntrue' in calls[0]

    # Refuses already-linked SLUG offline (0 new HTTP calls).
    rc_dup = main(["voices", "upload", "narrator", "--provider", "elevenlabs"])
    cap_dup = capsys.readouterr()
    assert rc_dup == 1 and cap_dup.out == "" and "unlink" in cap_dup.err
    assert len(calls) == 1

    # Modified reference.wav on disk fails closed offline (0 new HTTP calls).
    assert main(["voices", "add", "drifted", str(wav)]) == 0
    capsys.readouterr()
    (voices_env / "drifted" / "reference.wav").write_bytes(_make_pcm16_wav_bytes(rate=24000, freq=660.0))
    rc_drift = main(["voices", "upload", "drifted"])
    cap_drift = capsys.readouterr()
    assert rc_drift == 1 and cap_drift.out == "" and cap_drift.err.startswith("scenevoice voices: FAIL ")
    assert len(calls) == 1

    # Free-tier IVC refusal surfaces cleanly without leaking secret.
    assert main(["voices", "add", "free-tier", str(wav)]) == 0
    capsys.readouterr()
    rc_free = main(["voices", "upload", "free-tier"])
    cap_free = capsys.readouterr()
    assert rc_free == 1 and cap_free.out == ""
    assert "can_not_use_instant_voice_cloning" in cap_free.err
    assert "el-upload-secret-key-999" not in cap_free.err


def test_p0_remote_create_partial_success_retains_remote_voice_across_commands(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0 / Security (key leak): If local persistence fails after remote creation returns voice_id
    # across upload, save-design, and design --save-remote, never auto-delete remotely; exit 1,
    # empty stdout, redacted stderr FAIL with retained voice_id and reconciliation guidance.
    import scenevoice.cli.voices_elevenlabs as voices_el

    secret = "  el-partial-secret-777  "
    methods: list[str] = []
    pcm = _make_pcm16_b64(freq=440.0)

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        method = kwargs.get("method", "POST")
        methods.append(method)
        if url.endswith("/v1/text-to-voice/design?output_format=pcm_24000"):
            return "application/json", json.dumps(
                {"previews": [{"generated_voice_id": "gen_x", "audio_base_64": pcm}], "text": _VALID_EL_TEXT}
            ).encode("utf-8")
        if url.endswith("/v1/text-to-voice"):
            return "application/json", json.dumps({"voice_id": "el_retained_design"}).encode("utf-8")
        if url.endswith("/v1/voices/add"):
            return "application/json", json.dumps({"voice_id": "el_retained_ivc", "requires_verification": False}).encode("utf-8")
        raise AssertionError(f"unexpected {method} {url}")

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.setenv("ELEVENLABS_API_KEY", secret)

    # Seed voice for upload + design dir for save-design.
    wav = _write_pcm16_wav(tmp_path / "src.wav")
    assert main(["voices", "add", "up-fail", str(wav)]) == 0
    design_dir = tmp_path / "d-dir"
    design_dir.mkdir()
    assert main(["voices", "design", "--provider", "elevenlabs", "--out-dir", str(design_dir), "--prompt", _VALID_EL_PROMPT]) == 0
    capsys.readouterr()
    methods.clear()

    def boom_set(*args: Any, **kwargs: Any) -> Any:
        raise OSError(f"disk full while saving key={secret}")

    def boom_add(*args: Any, **kwargs: Any) -> Any:
        raise VoiceLibraryError(f"library write failed key={secret}")

    monkeypatch.setattr(voices_el, "set_voice_elevenlabs", boom_set, raising=False)
    monkeypatch.setattr(voices_el, "add_normalized_voice_bytes", boom_add, raising=False)

    cases = [
        (["voices", "upload", "up-fail"], "el_retained_ivc"),
        (["voices", "save-design", "sd-fail", str(design_dir), "--pick", "1"], "el_retained_design"),
        (["voices", "design", "ds-fail", "--provider", "elevenlabs", "--prompt", _VALID_EL_PROMPT, "--save-remote"], "el_retained_design"),
    ]
    for argv, expected_id in cases:
        rc = main(argv)
        cap = capsys.readouterr()
        assert rc == 1, f"expected exit 1 for {argv!r}, got {rc}"
        assert cap.out == ""
        assert cap.err.startswith("scenevoice voices: FAIL ")
        assert expected_id in cap.err
        assert "el-partial-secret-777" not in cap.err

    assert "DELETE" not in methods


def test_p0_voices_unlink_local_and_delete_remote(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: `voices unlink` refuses unlinked; local-only clears without network/key; `--delete-remote`
    # calls DELETE first, keeps local link on remote failure, and clears locally only on success.
    delete_calls: list[str] = []
    should_fail = [True]

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        assert kwargs.get("method") == "DELETE"
        delete_calls.append(url)
        if should_fail[0]:
            raise ProviderError("ElevenLabs HTTP 500: server error", status=500, transport=False)
        return "application/json", b'{"status":"ok"}'

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)

    wav = _write_pcm16_wav(tmp_path / "src.wav")
    assert main(["voices", "add", "v-unlinked", str(wav)]) == 0
    assert main(["voices", "add", "v-local", str(wav)]) == 0
    assert main(["voices", "add", "v-remote", str(wav)]) == 0
    capsys.readouterr()

    rec_local = get_voice("v-local", os.environ)
    set_voice_elevenlabs("v-local", ElevenLabsVoiceLink("el_loc_1", rec_local.sha256), os.environ)
    rec_remote = get_voice("v-remote", os.environ)
    set_voice_elevenlabs("v-remote", ElevenLabsVoiceLink("el_rem_1", rec_remote.sha256), os.environ)

    # Unlinked fails without key/network.
    rc_unlinked = main(["voices", "unlink", "v-unlinked"])
    cap_u = capsys.readouterr()
    assert rc_unlinked == 1 and cap_u.out == "" and cap_u.err.startswith("scenevoice voices: FAIL ")

    # Local-only unlink works without key/network.
    rc_loc = main(["voices", "unlink", "v-local"])
    cap_loc = capsys.readouterr()
    assert rc_loc == 0 and cap_loc.err == ""
    assert json.loads(cap_loc.out)["elevenlabs"] is None
    assert get_voice("v-local", os.environ).elevenlabs is None
    assert delete_calls == []

    # --delete-remote fails -> local link stays intact.
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-unlink-key")
    rc_fail = main(["voices", "unlink", "v-remote", "--provider", "elevenlabs", "--delete-remote"])
    cap_fail = capsys.readouterr()
    assert rc_fail == 1 and cap_fail.out == "" and cap_fail.err.startswith("scenevoice voices: FAIL ")
    assert get_voice("v-remote", os.environ).elevenlabs is not None
    assert len(delete_calls) == 1

    # --delete-remote succeeds -> local link cleared and updated VoiceRecord printed.
    should_fail[0] = False
    rc_ok = main(["voices", "unlink", "v-remote", "--delete-remote"])
    cap_ok = capsys.readouterr()
    assert rc_ok == 0 and cap_ok.err == ""
    assert json.loads(cap_ok.out)["elevenlabs"] is None
    assert get_voice("v-remote", os.environ).elevenlabs is None
    assert len(delete_calls) == 2


def test_p0_voices_remove_delete_remote_preflights_and_never_deletes_local_on_remote_failure(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: `voices remove --delete-remote` runs check_remove_voice BEFORE calling DELETE (refusing
    # unlinked slug or unexpected sibling file with 0 HTTP calls), leaves local files intact on
    # remote DELETE failure, and removes locally only after remote DELETE succeeds.
    delete_calls: list[str] = []
    should_fail = [True]

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        assert kwargs.get("method") == "DELETE"
        delete_calls.append(url)
        if should_fail[0]:
            raise ProviderError("ElevenLabs HTTP 500: server error", status=500, transport=False)
        return "application/json", b'{"status":"ok"}'

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-rem-key")

    wav = _write_pcm16_wav(tmp_path / "src.wav")
    assert main(["voices", "add", "rm-unlinked", str(wav)]) == 0
    assert main(["voices", "add", "rm-dirty", str(wav)]) == 0
    assert main(["voices", "add", "rm-ok", str(wav)]) == 0
    capsys.readouterr()

    for slug, vid in (("rm-dirty", "el_dirty"), ("rm-ok", "el_ok")):
        rec = get_voice(slug, os.environ)
        set_voice_elevenlabs(slug, ElevenLabsVoiceLink(vid, rec.sha256), os.environ)

    # Unlinked slug -> fails offline with 0 HTTP calls.
    rc_unlinked = main(["voices", "remove", "rm-unlinked", "--delete-remote"])
    cap_u = capsys.readouterr()
    assert rc_unlinked == 1 and cap_u.out == "" and cap_u.err.startswith("scenevoice voices: FAIL ")
    assert delete_calls == []
    assert (voices_env / "rm-unlinked").is_dir()

    # Unexpected sibling file -> check_remove_voice refuses BEFORE remote DELETE (0 HTTP calls).
    (voices_env / "rm-dirty" / "extra.txt").write_text("stray", encoding="utf-8")
    rc_dirty = main(["voices", "remove", "rm-dirty", "--delete-remote"])
    cap_d = capsys.readouterr()
    assert rc_dirty == 1 and cap_d.out == "" and cap_d.err.startswith("scenevoice voices: FAIL ")
    assert delete_calls == []
    assert (voices_env / "rm-dirty").is_dir()

    # Remote DELETE fails -> local files remain intact.
    rc_fail = main(["voices", "remove", "rm-ok", "--delete-remote"])
    cap_f = capsys.readouterr()
    assert rc_fail == 1 and cap_f.out == "" and cap_f.err.startswith("scenevoice voices: FAIL ")
    assert len(delete_calls) == 1
    assert (voices_env / "rm-ok" / "reference.wav").is_file()
    assert (voices_env / "rm-ok" / "voice.json").is_file()

    # Remote DELETE succeeds -> local files removed.
    should_fail[0] = False
    rc_ok = main(["voices", "remove", "rm-ok", "--delete-remote"])
    cap_o = capsys.readouterr()
    assert rc_ok == 0 and cap_o.out == ""
    assert cap_o.err == "scenevoice voices: removed rm-ok\n"
    assert not (voices_env / "rm-ok").exists()


def test_security_key_leak_elevenlabs_voices_key_resolution_warn_and_redaction(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Security (key leak): loose-permission keys.env emits `scenevoice voices: NOTE ...`,
    # malformed .env does not spam dotenv.main stderr, missing key uses missing_key_message,
    # raw & stripped key are redacted on every stderr line, and `voices add` stays 100% offline.
    secret = "  el-super-secret-token-42  "

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        raise ProviderError(f"boom {secret} and {secret.strip()}", status=500, transport=False)

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    kf = tmp_path / "xdg" / "scenevoice" / "keys.env"
    monkeypatch.setenv("SCENEVOICE_KEYS_FILE", str(kf))

    # Malformed .env line + voices add stays 100% offline (even with unreadable binary .env).
    (tmp_path / ".env").write_bytes(b"\xff\xfeMALFORMED_LINE_NO_EQUALS\n")
    wav = _write_pcm16_wav(tmp_path / "src.wav")
    assert main(["voices", "add", "offline-voice", str(wav)]) == 0
    assert capsys.readouterr().err == ""

    # Valid UTF-8 malformed .env line -> dotenv.main silenced; missing key -> missing_key_message.
    (tmp_path / ".env").write_text("NOT_A_VALID_DOTENV_LINE\n", encoding="utf-8")
    rc_missing = main(["voices", "upload", "offline-voice"])
    cap_m = capsys.readouterr()
    assert rc_missing == 1 and cap_m.out == ""
    assert "ELEVENLABS_API_KEY" in cap_m.err
    assert "scenevoice keys set ELEVENLABS_API_KEY" in cap_m.err
    assert "python-dotenv" not in cap_m.err

    # Loose-permission keys.env -> NOTE warning forwarded (POSIX only) + key redacted on error.
    kf.parent.mkdir(parents=True, exist_ok=True)
    kf.write_text(f'ELEVENLABS_API_KEY="{secret}"\n', encoding="utf-8")
    if sys.platform != "win32":
        os.chmod(kf, 0o644)
    rc_err = main(["voices", "upload", "offline-voice"])
    cap_e = capsys.readouterr()
    assert rc_err == 1 and cap_e.out == ""
    if sys.platform != "win32":
        assert "scenevoice voices: NOTE " in cap_e.err
    assert "scenevoice voices: FAIL " in cap_e.err
    assert "el-super-secret-token-42" not in cap_e.err
    assert "[redacted]" in cap_e.err


def _parse_json_stderr_lines(stderr: str) -> list[dict[str, Any]]:
    lines = [line for line in stderr.splitlines() if line]
    assert lines, f"expected at least one JSON stderr line, got {stderr!r}"
    return [json.loads(line) for line in lines]


def test_p0_voices_progress_json_key_resolution_missing_corrupt_and_perm_note(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0 / Security (key leak): Under --progress json, _resolve_elevenlabs_key emits kind="missing_key"
    # when absent, kind="invalid_input" on corrupt keys.env (Violation), and JSON note events for
    # loose-permission keys.env while redacting raw and stripped keys.
    secret = "  el-json-perm-secret-88  "

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        raise ProviderError(f"upstream failed {secret} / {secret.strip()}", status=502, transport=False)

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    kf = tmp_path / "xdg" / "scenevoice" / "keys.env"
    monkeypatch.setenv("SCENEVOICE_KEYS_FILE", str(kf))

    wav = _write_pcm16_wav(tmp_path / "src.wav")
    assert main(["voices", "add", "k-voice", str(wav)]) == 0
    capsys.readouterr()

    # 1. Missing key -> kind="missing_key".
    rc_missing = main(["voices", "upload", "k-voice", "--progress", "json"])
    cap_m = capsys.readouterr()
    assert rc_missing == 1 and cap_m.out == ""
    events_m = _parse_json_stderr_lines(cap_m.err)
    assert len(events_m) == 1
    assert events_m[0]["command"] == "voices"
    assert events_m[0]["event"] == "fail"
    assert events_m[0]["kind"] == "missing_key"
    assert events_m[0]["status"] is None

    # 2. Corrupt/unreadable keys.env (Violation) -> kind="invalid_input".
    kf.parent.mkdir(parents=True, exist_ok=True)
    kf.write_bytes(b"\xff\xfeINVALID_UTF8\n")
    rc_corrupt = main(["voices", "upload", "k-voice", "--progress", "json"])
    cap_c = capsys.readouterr()
    assert rc_corrupt == 1 and cap_c.out == ""
    events_c = _parse_json_stderr_lines(cap_c.err)
    assert len(events_c) == 1
    assert events_c[0]["command"] == "voices"
    assert events_c[0]["event"] == "fail"
    assert events_c[0]["kind"] == "invalid_input"

    # 3. Loose-permission keys.env -> pure JSON note (POSIX only) + fail lines, key redacted.
    kf.write_text(f'ELEVENLABS_API_KEY="{secret}"\n', encoding="utf-8")
    if sys.platform != "win32":
        os.chmod(kf, 0o644)
    rc_perm = main(["voices", "upload", "k-voice", "--progress", "json"])
    cap_p = capsys.readouterr()
    assert rc_perm == 1 and cap_p.out == ""
    events_p = _parse_json_stderr_lines(cap_p.err)
    expected_events = ["note", "fail"] if sys.platform != "win32" else ["fail"]
    assert [e["event"] for e in events_p] == expected_events
    assert all(e["command"] == "voices" for e in events_p)
    fail_ev = events_p[-1]
    assert fail_ev["kind"] == "provider_down"
    assert fail_ev["status"] == 502
    assert "el-json-perm-secret-88" not in cap_p.err
    assert "[redacted]" in fail_ev["message"]


def test_p0_voices_progress_json_provider_error_and_key_redaction(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0 / Security (key leak): ProviderError under --progress json emits single-line redacted JSON fail
    # with exc.kind (or failure_kind fallback) and exc.status across design, upload, and unlink.
    secret = "  el-prov-secret-55  "
    monkeypatch.setenv("ELEVENLABS_API_KEY", secret)

    wav = _write_pcm16_wav(tmp_path / "src.wav")
    assert main(["voices", "add", "p-voice", str(wav)]) == 0
    assert main(["voices", "add", "p-linked", str(wav)]) == 0
    capsys.readouterr()
    rec_linked = get_voice("p-linked", os.environ)
    set_voice_elevenlabs("p-linked", ElevenLabsVoiceLink("el_p1", rec_linked.sha256), os.environ)

    errors = iter(
        [
            ProviderError(
                f"HTTP 403 feature_unavailable\nkey={secret}",
                status=403,
                transport=False,
                kind="bad_key",
                error_code="feature_unavailable",
            ),
            ProviderError(
                f"line1\nline2 {secret.strip()}",
                status=500,
                transport=False,
                kind=None,
            ),
            ProviderError(
                f"unauthorized {secret}",
                status=401,
                transport=False,
                kind=None,
            ),
        ]
    )

    def fake_request(*args: Any, **kwargs: Any) -> tuple[str, bytes]:
        raise next(errors)

    _patch_el_transport(monkeypatch, fake_request)

    out_dir = tmp_path / "d-err"
    out_dir.mkdir()
    cases = [
        (
            ["voices", "design", "--provider", "elevenlabs", "--out-dir", str(out_dir), "--prompt", _VALID_EL_PROMPT, "--progress", "json"],
            "invalid_input",
            403,
        ),
        (
            ["voices", "upload", "p-voice", "--progress", "json"],
            "provider_down",
            500,
        ),
        (
            ["voices", "unlink", "p-linked", "--delete-remote", "--progress", "json"],
            "bad_key",
            401,
        ),
    ]
    for argv, expected_kind, expected_status in cases:
        rc = main(argv)
        cap = capsys.readouterr()
        assert rc == 1 and cap.out == ""
        events = _parse_json_stderr_lines(cap.err)
        assert len(events) == 1
        ev = events[0]
        assert ev["command"] == "voices"
        assert ev["event"] == "fail"
        assert ev["kind"] == expected_kind
        assert ev["status"] == expected_status
        assert "\n" not in ev["message"]
        assert "el-prov-secret-55" not in cap.err


def test_p0_voices_progress_json_local_http_design_error_kinds(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: `voices design --provider local-http --progress json` maps unreachable/5xx LocalHttpError to
    # kind="provider_down", 4xx LocalHttpError to kind="invalid_input", and validation errors to kind="invalid_input".
    replies = iter(
        [
            (500, {}, b"server boom"),
            (404, {}, b"model missing"),
        ]
    )

    def handler(path, headers, body):
        return next(replies)

    with _design_http_stub(handler) as port:
        monkeypatch.setenv("SCENEVOICE_LOCAL_HTTP_URL", f"http://127.0.0.1:{port}")

        rc_500 = main(["voices", "design", "lh-500", "--prompt", "Warm", "--progress", "json"])
        cap_500 = capsys.readouterr()
        assert rc_500 == 1 and cap_500.out == ""
        ev_500 = _parse_json_stderr_lines(cap_500.err)[0]
        assert ev_500["command"] == "voices" and ev_500["event"] == "fail"
        assert ev_500["kind"] == "provider_down" and ev_500["status"] == 500

        rc_404 = main(["voices", "design", "lh-404", "--prompt", "Warm", "--progress", "json"])
        cap_404 = capsys.readouterr()
        assert rc_404 == 1 and cap_404.out == ""
        ev_404 = _parse_json_stderr_lines(cap_404.err)[0]
        assert ev_404["command"] == "voices" and ev_404["event"] == "fail"
        assert ev_404["kind"] == "invalid_input" and ev_404["status"] == 404

        rc_val = main(["voices", "design", "lh-val", "--prompt", "   ", "--progress", "json"])
        cap_val = capsys.readouterr()
        assert rc_val == 1 and cap_val.out == ""
        ev_val = _parse_json_stderr_lines(cap_val.err)[0]
        assert ev_val["command"] == "voices" and ev_val["event"] == "fail"
        assert ev_val["kind"] == "invalid_input" and ev_val["status"] is None

    # Closed port (unreachable) -> kind="provider_down", status=None.
    rc_down = main(["voices", "design", "lh-down", "--prompt", "Warm", "--progress", "json"])
    cap_down = capsys.readouterr()
    assert rc_down == 1 and cap_down.out == ""
    ev_down = _parse_json_stderr_lines(cap_down.err)[0]
    assert ev_down["command"] == "voices" and ev_down["event"] == "fail"
    assert ev_down["kind"] == "provider_down" and ev_down["status"] is None


def test_p0_voices_progress_json_validation_and_voice_library_errors(
    tmp_path: Path,
    voices_env: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: Validation, preflight, and VoiceLibraryError emit kind="invalid_input" JSON fail events
    # across save-design, unlink, and remove under --progress json.
    cases = [
        ["voices", "save-design", "sd-bad", str(tmp_path / "missing-dir"), "--pick", "1", "--progress", "json"],
        ["voices", "unlink", "no-such-voice", "--progress", "json"],
        ["voices", "remove", "no-such-voice", "--progress", "json"],
        ["voices", "remove", "no-such-voice", "--delete-remote", "--progress", "json"],
    ]
    for argv in cases:
        rc = main(argv)
        cap = capsys.readouterr()
        assert rc == 1 and cap.out == ""
        events = _parse_json_stderr_lines(cap.err)
        assert len(events) == 1
        assert events[0]["command"] == "voices"
        assert events[0]["event"] == "fail"
        assert events[0]["kind"] == "invalid_input"
        assert events[0]["status"] is None


def test_p0_voices_progress_json_partial_success_remote_create_and_post_delete(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0 / Security (key leak): Partial-success local failures after remote create or remote DELETE
    # emit kind="other" with exact required message prefixes and redacted secret under --progress json.
    import scenevoice.cli.voices_elevenlabs as voices_el

    secret = "  el-part-json-secret-33  "
    pcm = _make_pcm16_b64(freq=440.0)

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        if kwargs.get("method") == "DELETE":
            return "application/json", b'{"status":"ok"}'
        if url.endswith("/v1/text-to-voice/design?output_format=pcm_24000"):
            return "application/json", json.dumps(
                {"previews": [{"generated_voice_id": "gen_p", "audio_base_64": pcm}], "text": _VALID_EL_TEXT}
            ).encode("utf-8")
        if url.endswith("/v1/text-to-voice"):
            return "application/json", json.dumps({"voice_id": "el_part_design"}).encode("utf-8")
        if url.endswith("/v1/voices/add"):
            return "application/json", json.dumps({"voice_id": "el_part_ivc", "requires_verification": False}).encode("utf-8")
        raise AssertionError(f"unexpected {url}")

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.setenv("ELEVENLABS_API_KEY", secret)

    wav = _write_pcm16_wav(tmp_path / "src.wav")
    for slug in ("up-p", "un-p", "rm-p"):
        assert main(["voices", "add", slug, str(wav)]) == 0
    for slug, vid in (("un-p", "el_del_un"), ("rm-p", "el_del_rm")):
        rec = get_voice(slug, os.environ)
        set_voice_elevenlabs(slug, ElevenLabsVoiceLink(vid, rec.sha256), os.environ)
    design_dir = tmp_path / "d-part"
    design_dir.mkdir()
    assert main(["voices", "design", "--provider", "elevenlabs", "--out-dir", str(design_dir), "--prompt", _VALID_EL_PROMPT]) == 0
    capsys.readouterr()

    monkeypatch.setattr(voices_el, "set_voice_elevenlabs", lambda *a, **kw: (_ for _ in ()).throw(OSError(f"disk full {secret}")))
    monkeypatch.setattr(voices_el, "add_normalized_voice_bytes", lambda *a, **kw: (_ for _ in ()).throw(VoiceLibraryError(f"write err {secret}")))
    monkeypatch.setattr(voices_el, "clear_voice_elevenlabs", lambda *a, **kw: (_ for _ in ()).throw(OSError(f"unlink err {secret}")))
    monkeypatch.setattr(voices_el, "remove_voice", lambda *a, **kw: (_ for _ in ()).throw(VoiceLibraryError(f"remove err {secret}")))

    cases = [
        (["voices", "upload", "up-p", "--progress", "json"], "created ElevenLabs voice "),
        (["voices", "save-design", "sd-p", str(design_dir), "--pick", "1", "--progress", "json"], "created ElevenLabs voice "),
        (["voices", "design", "ds-p", "--provider", "elevenlabs", "--prompt", _VALID_EL_PROMPT, "--save-remote", "--progress", "json"], "created ElevenLabs voice "),
        (["voices", "unlink", "un-p", "--delete-remote", "--progress", "json"], "deleted ElevenLabs voice el_del_un remotely, but "),
        (["voices", "remove", "rm-p", "--delete-remote", "--progress", "json"], "deleted ElevenLabs voice el_del_rm remotely, but "),
    ]
    for argv, expected_prefix in cases:
        rc = main(argv)
        cap = capsys.readouterr()
        assert rc == 1 and cap.out == ""
        events = _parse_json_stderr_lines(cap.err)
        assert len(events) == 1
        assert events[0]["command"] == "voices"
        assert events[0]["event"] == "fail"
        assert events[0]["kind"] == "other"
        assert events[0]["message"].startswith(expected_prefix), events[0]["message"]
        assert "el-part-json-secret-33" not in cap.err


def test_p0_voices_progress_json_success_upload_note_remove_ok_and_stdout_purity(
    tmp_path: Path,
    voices_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_sockets: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # P0: Under --progress json on success, stdout stays pure JSON (or empty on remove),
    # `voices upload` emits JSON note `requires_verification` on stderr when flagged,
    # and `voices remove` (local and --delete-remote) emits JSON ok `removed <slug>` on stderr.
    pcm = _make_pcm16_b64(freq=440.0)

    def fake_request(url: str, headers: dict[str, str], body: bytes | None, timeout: float, **kwargs: Any) -> tuple[str, bytes]:
        if kwargs.get("method") == "DELETE":
            return "application/json", b'{"status":"ok"}'
        if url.endswith("/v1/text-to-voice/design?output_format=pcm_24000"):
            return "application/json", json.dumps(
                {"previews": [{"generated_voice_id": "gen_ok", "audio_base_64": pcm}], "text": _VALID_EL_TEXT}
            ).encode("utf-8")
        if url.endswith("/v1/text-to-voice"):
            return "application/json", json.dumps({"voice_id": "el_sd_ok"}).encode("utf-8")
        if url.endswith("/v1/voices/add"):
            return "application/json", json.dumps({"voice_id": "el_up_ok", "requires_verification": True}).encode("utf-8")
        raise AssertionError(f"unexpected {url}")

    _patch_el_transport(monkeypatch, fake_request)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-ok-key")

    wav = _write_pcm16_wav(tmp_path / "src.wav")
    assert main(["voices", "add", "up-ok", str(wav)]) == 0
    assert main(["voices", "add", "rm-loc", str(wav)]) == 0
    capsys.readouterr()

    # 1. upload --progress json with requires_verification=True.
    rc_up = main(["voices", "upload", "up-ok", "--progress", "json"])
    cap_up = capsys.readouterr()
    assert rc_up == 0
    rec_up = json.loads(cap_up.out)
    assert rec_up["elevenlabs"]["voice_id"] == "el_up_ok"
    up_events = _parse_json_stderr_lines(cap_up.err)
    assert up_events == [{"command": "voices", "event": "note", "message": "requires_verification"}]

    # 2. unlink --progress json (local) -> pure JSON stdout, empty stderr.
    rc_un = main(["voices", "unlink", "up-ok", "--progress", "json"])
    cap_un = capsys.readouterr()
    assert rc_un == 0 and cap_un.err == ""
    assert json.loads(cap_un.out)["elevenlabs"] is None

    # 3. design --out-dir --progress json + save-design --progress json -> pure JSON stdout, empty stderr.
    d_dir = tmp_path / "d-ok"
    d_dir.mkdir()
    rc_des = main(["voices", "design", "--provider", "elevenlabs", "--out-dir", str(d_dir), "--prompt", _VALID_EL_PROMPT, "--progress", "json"])
    cap_des = capsys.readouterr()
    assert rc_des == 0 and cap_des.err == ""
    assert json.loads(cap_des.out)["provider"] == "elevenlabs"

    rc_sd = main(["voices", "save-design", "sd-ok", str(d_dir), "--pick", "1", "--progress", "json"])
    cap_sd = capsys.readouterr()
    assert rc_sd == 0 and cap_sd.err == ""
    assert json.loads(cap_sd.out)["elevenlabs"]["voice_id"] == "el_sd_ok"

    # 4. remove --progress json (local) -> empty stdout, JSON ok event on stderr.
    rc_rm_loc = main(["voices", "remove", "rm-loc", "--progress", "json"])
    cap_rm_loc = capsys.readouterr()
    assert rc_rm_loc == 0 and cap_rm_loc.out == ""
    assert _parse_json_stderr_lines(cap_rm_loc.err) == [
        {"command": "voices", "event": "ok", "message": "removed rm-loc"}
    ]

    # 5. remove --delete-remote --progress json -> empty stdout, JSON ok event on stderr.
    rc_rm_rem = main(["voices", "remove", "sd-ok", "--delete-remote", "--progress", "json"])
    cap_rm_rem = capsys.readouterr()
    assert rc_rm_rem == 0 and cap_rm_rem.out == ""
    assert _parse_json_stderr_lines(cap_rm_rem.err) == [
        {"command": "voices", "event": "ok", "message": "removed sd-ok"}
    ]
