"""CLI synth wiring for Deepgram models, voice family validation, and --instruction refusal (P0/P1)."""

from __future__ import annotations

import pytest
from cli_usage_helper import reaches_core, run_usage

from scenevoice.cli.main import main

AURA_2 = "deepgram-aura-2"
FLUX = "deepgram-flux"


@pytest.mark.parametrize(
    ("model", "voice"),
    [
        (AURA_2, "aura-2-thalia-en"),
        (FLUX, "flux-haley-en"),
    ],
)
def test_p0_cli_accepts_deepgram_models_with_matching_family_voice(probes, capsys, model, voice):
    # P0: CLI accepts deepgram-aura-2 and deepgram-flux with matching family-prefixed voice slugs.
    reaches_core(
        probes,
        ["plan.json", "--out", str(probes.out), "--model", model, "--voice", voice],
        capsys,
    )


@pytest.mark.parametrize(
    ("model", "bad_voice"),
    [
        (AURA_2, "flux-haley-en"),
        (FLUX, "aura-2-thalia-en"),
        (AURA_2, "aura-2-thalia&container=wav"),
        (AURA_2, "aura-2-thalia-en\n"),
    ],
)
def test_p0_cli_rejects_invalid_deepgram_voice_with_exit_2(probes, capsys, model, bad_voice):
    # P0: CLI rejects wrong-family or malformed Deepgram voice slugs at argparse (exit 2) with clean --voice error.
    captured = run_usage(
        probes,
        ["plan.json", "--out", str(probes.out), "--model", model, "--voice", bad_voice],
        capsys,
    )
    assert "argument --voice:" in captured.err
    assert "argument --voice: voice " not in captured.err


def test_p0_cli_rejects_instruction_for_deepgram_with_exit_2(probes, capsys):
    # P0: CLI rejects --instruction for Deepgram models at argparse (exit 2).
    captured = run_usage(
        probes,
        [
            "plan.json",
            "--out",
            str(probes.out),
            "--model",
            AURA_2,
            "--voice",
            "aura-2-thalia-en",
            "--instruction",
            "Warm",
        ],
        capsys,
    )
    assert "--instruction" in captured.err and "Deepgram" in captured.err


def test_p1_cli_synth_help_mentions_deepgram_models(capsys):
    # P1: `scenevoice synth --help` documents deepgram-aura-2, deepgram-flux, and DEEPGRAM_API_KEY.
    with pytest.raises(SystemExit) as exc:
        main(["synth", "--help"])
    assert exc.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    assert AURA_2 in out
    assert FLUX in out
    assert "DEEPGRAM_API_KEY" in out
