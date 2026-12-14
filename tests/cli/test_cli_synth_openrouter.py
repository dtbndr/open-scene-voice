"""CLI synth wiring for OpenRouter presets, custom author/slug models, and LOCAL_STARTER dynamic voice bypass (P0/P1)."""

from __future__ import annotations

import pytest
from cli_usage_helper import reaches_core, run_usage

from scenevoice.cli.main import main

GEMINI_FLASH = "google/gemini-3.8-flash-tts"
CUSTOM_MODEL = "openai/gpt-audio-mini"


def test_p0_cli_accepts_openrouter_preset_with_gemini_voice_and_instruction(probes, capsys):
    # P0: CLI accepts curated OpenRouter Gemini preset with valid Gemini voice and --instruction.
    reaches_core(
        probes,
        ["plan.json", "--out", str(probes.out), "--model", GEMINI_FLASH, "--voice", "Leda", "--instruction", "Calm"],
        capsys,
    )


def test_p0_cli_rejects_non_gemini_voice_for_openrouter_preset(probes, capsys):
    # P0: CLI rejects voice outside the 30 prebuilt Gemini voices for OpenRouter Gemini presets (exit 2).
    captured = run_usage(
        probes,
        ["plan.json", "--out", str(probes.out), "--model", GEMINI_FLASH, "--voice", "NotAVoice"],
        capsys,
    )
    assert "--voice" in captured.err and "Leda" in captured.err


def test_p0_cli_accepts_custom_openrouter_model_with_freeform_voice_and_instruction(probes, capsys):
    # P0: CLI accepts arbitrary single-slash OpenRouter author/slug model with free-form voice and --instruction.
    reaches_core(
        probes,
        ["plan.json", "--out", str(probes.out), "--model", CUSTOM_MODEL, "--voice", "alloy", "--instruction", "Warm"],
        capsys,
    )


@pytest.mark.parametrize("bad_model", ["../escape", "a/b/c", "gemini-3.8-flash-tts"])
def test_p0_cli_rejects_invalid_model_slug_with_exit_2(probes, capsys, bad_model):
    # P0: CLI rejects invalid or path-traversal model slugs with argparse exit 2.
    captured = run_usage(
        probes,
        ["plan.json", "--out", str(probes.out), "--model", bad_model, "--voice", "Leda"],
        capsys,
    )
    assert "--model" in captured.err


def test_p1_cli_rejects_control_char_in_freeform_voice(probes, capsys):
    # P1: CLI rejects control characters in free-form voice names with exit 2.
    captured = run_usage(
        probes,
        ["plan.json", "--out", str(probes.out), "--model", CUSTOM_MODEL, "--voice", "alloy\n"],
        capsys,
    )
    assert "--voice" in captured.err and "control" in captured.err


def test_p0_cli_preserves_local_starter_dynamic_voice_bypass(probes, capsys):
    # P0: LOCAL_STARTER keeps dynamic voice bypass in check_synth_args (never rejected statically).
    reaches_core(
        probes,
        ["plan.json", "--out", str(probes.out), "--model", "local-kokoro", "--voice", "af_heart"],
        capsys,
    )


def test_p1_cli_synth_help_mentions_openrouter_models(capsys):
    # P1: `scenevoice synth --help` documents OpenRouter presets and author/slug syntax.
    with pytest.raises(SystemExit) as exc:
        main(["synth", "--help"])
    assert exc.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    assert GEMINI_FLASH in out
    assert "google/gemini-3.8-flash-lite-tts" in out
    assert "OpenRouter" in out
