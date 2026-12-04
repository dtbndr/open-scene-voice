"""Qwen usage errors at the CLI layer (WS54 B2): exit 2, argparse style."""

import pytest
from cli_usage_helper import run_usage

from scenevoice.cli.main import main

MODEL = "qwen3-tts-customvoice"


def error_line(captured):
    lines = [ln for ln in captured.err.splitlines() if "error:" in ln]
    assert len(lines) == 1
    return lines[0]


def argv(probes, *extra):
    return ["plan.json", "--out", str(probes.out), "--model", MODEL, *extra]


def test_voice_typo_fails_offline_listing_the_nine_voices(probes, capsys):
    # P1: a typo is refused before any I/O with the invalid-choice format.
    captured = run_usage(probes, argv(probes, "--voice", "bob"), capsys)
    assert error_line(captured).startswith("scenevoice synth: error: argument --voice: invalid choice: 'bob' (choose from serena, vivian, uncle_fu,")


def test_language_is_rejected_with_the_english_only_hint(probes, capsys):
    # P1: --language does nothing for Qwen, so it is refused, not ignored.
    captured = run_usage(probes, argv(probes, "--voice", "serena", "--language", "en-GB"), capsys)
    assert error_line(captured) == (
        "scenevoice synth: error: argument --language: not supported with a Qwen model "
        "(Qwen voices speak English in this release, because line markers use an English-only aligner)"
    )


def test_instruction_is_rejected(probes, capsys):
    # P1: --instruction is never passed to Qwen, so it is refused, not ignored.
    captured = run_usage(probes, argv(probes, "--voice", "serena", "--instruction", "calm"), capsys)
    assert error_line(captured) == "scenevoice synth: error: argument --instruction: not supported with a Qwen model"


def test_help_names_the_qwen_model_and_voices(capsys):
    # P1: the help is where a user learns the model string, the voices and the BYOLI setup.
    with pytest.raises(SystemExit):
        main(["synth", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "runs on this computer (no key; uses your installed mlx_audio.tts.generate and SCENEVOICE_QWEN_MODEL)" in text
    assert "with a Qwen model, one of the 9 Qwen voices (serena, vivian, uncle_fu, ryan, aiden, ono_anna, sohee, eric, dylan), exact match" in text
