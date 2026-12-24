"""CLI wiring tests for `scenevoice synth --dry-run` and `scenevoice speak --dry-run`."""

import io
import json
import sys

import pytest

from scenevoice.cli.main import main

MODEL_DG = "deepgram-aura-2"
VOICE_DG = "aura-2-thalia-en"


def _run_cli(argv: list[str], *, provider_factory) -> int:
    try:
        return main(argv, provider_factory=provider_factory)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1


def _forbidden_factory(calls: list[object]):
    def factory(env, model, **kwargs):
        calls.append((env, model, kwargs))
        raise AssertionError("provider_factory must never be called under --dry-run")

    return factory


def test_p0_cli_synth_dry_run_writes_utf8_json_to_stdout_with_empty_stderr_and_no_writes(
    clean_env, monkeypatch, capsys
):
    # P0: zero-write dry-run / paid call without confirm — CLI `synth --dry-run` writes one UTF-8 JSON object
    # to stdout.buffer even under ASCII stdout encoding (non-ASCII --out), leaves stderr empty, and makes zero
    # provider calls or filesystem writes.
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-cli-dry-run-key")
    plan = clean_env / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "scenes": [
                    {"ordinal": 1, "title": "Intro", "body": "Hello {{sigh}} {{pause:500ms}} world."},
                ]
            }
        ),
        encoding="utf-8",
    )
    out_dir = clean_env / "café-out"
    raw_out = io.BytesIO()
    ascii_stdout = io.TextIOWrapper(raw_out, encoding="ascii")
    monkeypatch.setattr(sys, "stdout", ascii_stdout)

    calls: list[object] = []
    code = _run_cli(
        [
            "synth",
            str(plan),
            "--out",
            str(out_dir),
            "--voice",
            VOICE_DG,
            "--model",
            MODEL_DG,
            "--dry-run",
        ],
        provider_factory=_forbidden_factory(calls),
    )
    err = capsys.readouterr().err

    assert code == 0, err
    assert err == ""
    assert calls == []
    assert not out_dir.exists()
    raw_bytes = raw_out.getvalue()
    assert raw_bytes.endswith(b"\n")
    payload = json.loads(raw_bytes.decode("utf-8"))
    assert payload["command"] == "synth"
    assert payload["dry_run"] is True
    assert payload["provider"] == "deepgram"
    assert payload["model"] == MODEL_DG
    assert payload["voice"] == VOICE_DG
    assert payload["mode"] == "full"
    assert payload["hosted"] is True
    assert payload["requests"] == 2
    assert payload["hosted_requests"] == 2
    assert payload["total_scenes"] == 1
    assert payload["target_scenes"] == [1]
    assert payload["characters"] == len("Hello world.")
    assert payload["unsupported_markup"] == {"1": ["sigh"]}
    assert payload["out_dir"] == str(out_dir)
    assert len(payload["notes"]) == 2


def test_p0_cli_synth_dry_run_invalid_args_exits_2_with_empty_stdout(clean_env, capsys):
    # P0: strict exit-on-fail parity — invalid CLI arguments with --dry-run exit 2 on stderr with empty stdout.
    plan = clean_env / "plan.json"
    plan.write_text(json.dumps({"scenes": [{"ordinal": 1, "title": "t", "body": "Hi."}]}), encoding="utf-8")
    calls: list[object] = []
    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "synth",
                str(plan),
                "--out",
                str(clean_env / "out"),
                "--voice",
                VOICE_DG,
                "--model",
                "not-a-real-model",
                "--dry-run",
            ],
            provider_factory=_forbidden_factory(calls),
        )
    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert captured.out == ""
    assert captured.err != ""
    assert calls == []


def test_p0_cli_speak_dry_run_writes_utf8_json_to_stdout_with_empty_stderr_and_no_writes(
    clean_env, monkeypatch, capsys
):
    # P0: zero-write dry-run / paid call without confirm — CLI `speak --dry-run` writes one UTF-8 JSON object
    # to stdout.buffer even under ASCII stdout encoding (non-ASCII --out), leaves stderr empty, and makes zero
    # provider calls or WAV writes.
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-cli-dry-run-key")
    out_path = clean_env / "café.wav"
    raw_out = io.BytesIO()
    ascii_stdout = io.TextIOWrapper(raw_out, encoding="ascii")
    monkeypatch.setattr(sys, "stdout", ascii_stdout)

    calls: list[object] = []
    code = _run_cli(
        [
            "speak",
            "Hello {{sigh}} {{pause:500ms}} world.",
            "--out",
            str(out_path),
            "--voice",
            VOICE_DG,
            "--model",
            MODEL_DG,
            "--dry-run",
        ],
        provider_factory=_forbidden_factory(calls),
    )
    err = capsys.readouterr().err

    assert code == 0, err
    assert err == ""
    assert calls == []
    assert not out_path.exists()
    raw_bytes = raw_out.getvalue()
    assert raw_bytes.endswith(b"\n")
    payload = json.loads(raw_bytes.decode("utf-8"))
    assert payload["command"] == "speak"
    assert payload["dry_run"] is True
    assert payload["provider"] == "deepgram"
    assert payload["model"] == MODEL_DG
    assert payload["voice"] == VOICE_DG
    assert payload["hosted"] is True
    assert payload["requests"] == 2
    assert payload["hosted_requests"] == 2
    assert payload["characters"] == len("Hello world.")
    assert payload["unsupported_markup"] == ["sigh"]
    assert payload["out_path"] == str(out_path)
    assert len(payload["notes"]) == 2


def test_p0_cli_speak_dry_run_invalid_args_exits_2_with_empty_stdout(clean_env, capsys):
    # P0: strict exit-on-fail parity — missing required CLI argument with --dry-run exits 2 with empty stdout.
    calls: list[object] = []
    with pytest.raises(SystemExit) as exc_info:
        main(
            ["speak", "Hello", "--voice", VOICE_DG, "--model", MODEL_DG, "--dry-run"],
            provider_factory=_forbidden_factory(calls),
        )
    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert captured.out == ""
    assert captured.err != ""
    assert calls == []
