"""CLI wiring tests for `scenevoice speak` (Slice A)."""

import io
import json
import sys

from wav_helper import make_wav

from scenevoice.cli.main import main
from scenevoice.synth import ProviderAudio

VALID_WAV = make_wav()
MODEL_OR = "google/gemini-3.8-flash-lite-tts"


def _fake_factory(env, model, **kwargs):
    return lambda request: ProviderAudio("audio/wav", VALID_WAV)


def test_p0_cli_speak_wiring_writes_wav_and_never_writes_stdout(clean_env, monkeypatch, capfd):
    # P0: CLI speak writes WAV to --out, returns 0, emits speak stderr line, and never writes stdout.
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-cli-test")
    out = clean_env / "out.wav"
    code = main(
        ["speak", "Hello from CLI", "--out", str(out), "--voice", "Leda", "--model", MODEL_OR],
        provider_factory=_fake_factory,
    )
    captured = capfd.readouterr()
    assert code == 0
    assert out.read_bytes() == VALID_WAV
    assert captured.out == ""
    assert "scenevoice speak: OK" in captured.err


def test_p0_cli_speak_blank_instruction_exits_1_with_json_invalid_input_not_argparse_2(
    clean_env, monkeypatch, capfd
):
    # P0: blank --instruction must NOT raise argparse SystemExit(2); it exits 1 with JSON fail invalid_input.
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-cli-test")
    out = clean_env / "out.wav"
    code = main(
        [
            "speak",
            "Hello",
            "--out",
            str(out),
            "--voice",
            "Leda",
            "--model",
            MODEL_OR,
            "--instruction",
            "   ",
            "--progress",
            "json",
        ],
        provider_factory=_fake_factory,
    )
    captured = capfd.readouterr()
    assert code == 1
    assert captured.out == ""
    assert not out.exists()
    event = json.loads(captured.err.strip())
    assert event["command"] == "speak"
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"


def test_p1_cli_speak_reads_utf8_from_stdin_and_suppresses_dotenv_warnings(
    clean_env, monkeypatch, capfd
):
    # P1: CLI speak reads '-' from stdin and suppresses raw python-dotenv stderr warnings.
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-cli-test")
    (clean_env / ".env").write_text("MALFORMED LINE WITHOUT EQUALS\n", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", io.StringIO("Piped line"))
    out = clean_env / "piped.wav"
    code = main(
        ["speak", "-", "--out", str(out), "--voice", "Leda", "--model", MODEL_OR, "--progress", "json"],
        provider_factory=_fake_factory,
    )
    captured = capfd.readouterr()
    assert code == 0
    assert out.read_bytes() == VALID_WAV
    lines = captured.err.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["command"] == "speak"
