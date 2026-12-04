"""Kokoro usage errors at the CLI layer: the rejection texts a user sees (exit 2, argparse style)."""

import pytest
from cli_usage_helper import reaches_core, run_usage

from scenevoice.cli.main import main

MODEL = "kokoro"


def error_line(captured):
    lines = [ln for ln in captured.err.splitlines() if "error:" in ln]
    assert len(lines) == 1
    return lines[0]


def argv(probes, *extra):
    return ["plan.json", "--out", str(probes.out), "--model", MODEL, *extra]


def test_blank_voice_is_rejected_offline_and_nonblank_reaches_core(probes, capsys):
    # P1: blank --voice is refused at parse time (exit 2); non-blank voice reaches run_synth where check_ready/check_voice run.
    captured = run_usage(probes, argv(probes, "--voice", "  "), capsys)
    assert error_line(captured) == "scenevoice synth: error: argument --voice: must not be blank"
    core_cap = reaches_core(probes, argv(probes, "--voice", "af_heart"), capsys)
    assert core_cap.err.startswith("scenevoice synth: FAIL ")


def test_language_is_rejected_with_the_voice_accent_hint(probes, capsys):
    # P1: paid-equivalent misuse: --language does nothing for Kokoro, so it is refused, not ignored.
    captured = run_usage(probes, argv(probes, "--voice", "af_heart", "--language", "en-GB"), capsys)
    assert error_line(captured) == (
        "scenevoice synth: error: argument --language: not supported with a Kokoro model "
        "(the accent comes from the voice: af_ and am_ are US, bf_ and bm_ are UK)"
    )


def test_instruction_is_rejected(probes, capsys):
    # P1: --instruction does nothing for Kokoro, so it is refused, not ignored.
    captured = run_usage(probes, argv(probes, "--voice", "af_heart", "--instruction", "calm"), capsys)
    assert error_line(captured) == (
        "scenevoice synth: error: argument --instruction: not supported with a Kokoro model"
    )


def test_help_lists_the_kokoro_model_and_voices_and_scopes_the_flags(capsys):
    # P1: the help is where a user learns the flags do not apply to Kokoro.
    with pytest.raises(SystemExit):
        main(["synth", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "kokoro runs on this computer" in text
    assert "with a Kokoro model, an English voice name (af_*, am_*, bf_* or bm_*) cached for hexgrad/Kokoro-82M, exact match" in text
    assert "language code, Gemini models only" in text
    assert "delivery style instruction, Gemini models only" in text
