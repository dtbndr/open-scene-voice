"""Piper usage errors at the CLI layer: the rejection texts a user sees (exit 2, argparse style)."""

import pytest
from cli_usage_helper import reaches_core, run_usage

from scenevoice.cli.main import main

MODEL = "piper"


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
    core_cap = reaches_core(probes, argv(probes, "--voice", "en_US-bob"), capsys)
    assert core_cap.err.startswith("scenevoice synth: FAIL ")


def test_language_is_rejected_with_the_voice_accent_hint(probes, capsys):
    # P1: --language does nothing for Piper, so it is refused, not ignored.
    captured = run_usage(probes, argv(probes, "--voice", "en_US-lessac-medium", "--language", "en-GB"), capsys)
    assert error_line(captured) == (
        "scenevoice synth: error: argument --language: not supported with a Piper model "
        "(the accent comes from the voice: en_US- voices are US, en_GB- voices are UK)"
    )


def test_instruction_is_rejected(probes, capsys):
    # P1: --instruction does nothing for Piper, so it is refused, not ignored.
    captured = run_usage(probes, argv(probes, "--voice", "en_US-lessac-medium", "--instruction", "calm"), capsys)
    assert error_line(captured) == "scenevoice synth: error: argument --instruction: not supported with a Piper model"


def test_help_lists_the_piper_model_and_voices(capsys):
    # P1: the help is where a user learns the model string, the voice names and the fetch step.
    with pytest.raises(SystemExit):
        main(["synth", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "piper runs on this computer (no key; uses your installed piper and SCENEVOICE_PIPER_VOICES_DIR)" in text
    assert "with a Piper model, an English voice name (en_*) from SCENEVOICE_PIPER_VOICES_DIR, exact match" in text
