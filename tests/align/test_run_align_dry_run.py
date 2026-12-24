"""P0/P1 and security tests for `run_align(..., dry_run=True)` preflight JSON."""

from __future__ import annotations

import io
import json
import sys

import pytest
from align_run_helper import BODIES, KEY, NoTerminal, pack_dir
from record_helper import eleven_entry, local_http_entry, sha_of, write_record

from scenevoice.align.run_align import run_align
from scenevoice.tools.local_starter import LocalStarterProbe
from scenevoice.tools.settings import LOCAL_HTTP_ASR_URL


def _local_starter_entry(ordinal: int, wav: bytes) -> dict[str, object]:
    return {
        "ordinal": ordinal,
        "sha256": sha_of(wav),
        "voice": "af_heart",
        "model": "local-kokoro",
        "instruction": None,
        "alignment": None,
    }


def _poisoned_transcriber(key: str):
    raise AssertionError("paid call without confirm: transcriber_factory must never be called under dry_run")


def _poisoned_local_factory(environ, directory):
    raise AssertionError("zero-side-effect dry_run: local_aligner_factory must never be called under dry_run")


def _poison_resolve_env(monkeypatch):
    mod = sys.modules["scenevoice.align.run_align"]
    assert hasattr(mod, "resolve_env")  # positive control

    def no_resolve(*args, **kwargs):
        raise AssertionError("key-leak criterion: resolve_env must not be called when hosted_scenes is empty")

    monkeypatch.setattr(mod, "resolve_env", no_resolve)


def _poison_local_starter_server(monkeypatch):
    mod = sys.modules["scenevoice.align.local_aligner"]
    assert hasattr(mod, "LocalStarterServer")  # positive control

    class ForbiddenServer:
        def __init__(self, *args, **kwargs):
            raise AssertionError("zero-side-effect dry_run: LocalStarterServer must never be spawned")

    monkeypatch.setattr(mod, "LocalStarterServer", ForbiddenServer)


def _patch_starter_probe(monkeypatch, *, installed: bool, asr_ready: bool, message: str | None = None):
    mod = sys.modules["scenevoice.align.local_aligner"]
    assert hasattr(mod, "probe_local_starter")  # positive control
    probe = LocalStarterProbe(
        installed=installed,
        available=installed,
        binary_path="/fake/scenevoice-local" if installed else None,
        message=message,
        asr_ready=asr_ready,
    )
    monkeypatch.setattr(mod, "probe_local_starter", lambda environ: probe)


@pytest.mark.parametrize(
    "case",
    [
        # P0: paid call without confirm / JSON preflight contract — no record, bare align -> all hosted
        {
            "id": "no_record_hosted",
            "record": "none",
            "aligner": None,
            "env": {"OPENROUTER_API_KEY": KEY},
            "poison_env": False,
            "starter_ready": False,
            "expected": {
                "aligner": None,
                "hosted": True,
                "hosted_requests": 2,
                "record_scenes": [],
                "local_scenes": [],
                "hosted_scenes": [1, 2],
                "local_aligner": None,
                "notes": ["no synth_record.json, all scenes transcribed"],
            },
        },
        # P0: zero-key local-http path — no record, --aligner local-http -> all local-http, zero resolve_env
        {
            "id": "no_record_local_http",
            "record": "none",
            "aligner": "local-http",
            "env": {LOCAL_HTTP_ASR_URL: "http://127.0.0.1:8000"},
            "poison_env": True,
            "starter_ready": False,
            "expected": {
                "aligner": "local-http",
                "hosted": False,
                "hosted_requests": 0,
                "record_scenes": [],
                "local_scenes": [1, 2],
                "hosted_scenes": [],
                "local_aligner": "local-http",
                "notes": ["no synth_record.json, all scenes aligned locally"],
            },
        },
        # P0: boundary — all scenes from synth_record.json with explicit --aligner local -> local_aligner is None, zero key/readiness
        {
            "id": "all_record_explicit_local",
            "record": "eleven_match",
            "aligner": "local",
            "env": {},
            "poison_env": True,
            "starter_ready": False,
            "expected": {
                "aligner": "local",
                "hosted": False,
                "hosted_requests": 0,
                "record_scenes": [1, 2],
                "local_scenes": [],
                "hosted_scenes": [],
                "local_aligner": None,
                "notes": [],
            },
        },
        # P0: local starter pack implicit routing -> local_aligner="local", zero resolve_env, no server spawn
        {
            "id": "local_starter_implicit",
            "record": "local_starter",
            "aligner": None,
            "env": {},
            "poison_env": True,
            "starter_ready": True,
            "expected": {
                "aligner": None,
                "hosted": False,
                "hosted_requests": 0,
                "record_scenes": [],
                "local_scenes": [1, 2],
                "hosted_scenes": [],
                "local_aligner": "local",
                "notes": [],
            },
        },
        # P0: explicit --aligner openrouter overrides local starter pack -> all hosted
        {
            "id": "local_starter_openrouter_override",
            "record": "local_starter",
            "aligner": "openrouter",
            "env": {"OPENROUTER_API_KEY": KEY},
            "poison_env": False,
            "starter_ready": False,
            "expected": {
                "aligner": "openrouter",
                "hosted": True,
                "hosted_requests": 2,
                "record_scenes": [],
                "local_scenes": [],
                "hosted_scenes": [1, 2],
                "local_aligner": None,
                "notes": [],
            },
        },
        # P0: mixed record + mismatched scene with --aligner openrouter -> plan-order partition + mismatch note
        {
            "id": "mixed_record_and_mismatched_openrouter",
            "record": "eleven_mismatch_scene2",
            "aligner": "openrouter",
            "env": {"OPENROUTER_API_KEY": KEY},
            "poison_env": False,
            "starter_ready": False,
            "expected": {
                "aligner": "openrouter",
                "hosted": True,
                "hosted_requests": 1,
                "record_scenes": [1],
                "local_scenes": [],
                "hosted_scenes": [2],
                "local_aligner": None,
                "notes": ["scene 2: alignment text differs from plan body, transcribed"],
            },
        },
    ],
    ids=lambda c: c["id"],
)
def test_p0_align_dry_run_scene_partition_zero_writes_and_zero_calls(tmp_path, monkeypatch, case):
    # P0: zero-write dry-run / paid call without confirm / key-leak criterion — partitions scenes in plan order,
    # emits pinned JSON to stdout with empty stderr, writes no line_timings.json, never spawns servers or calls factories.
    _poison_local_starter_server(monkeypatch)
    if case["poison_env"]:
        _poison_resolve_env(monkeypatch)
    if case["starter_ready"]:
        _patch_starter_probe(monkeypatch, installed=True, asr_ready=True)

    plan, out, wavs = pack_dir(tmp_path, BODIES)
    if case["record"] == "eleven_match":
        write_record(out, eleven_entry(1, wavs[0], BODIES[0]), eleven_entry(2, wavs[1], BODIES[1]))
    elif case["record"] == "eleven_mismatch_scene2":
        write_record(out, eleven_entry(1, wavs[0], BODIES[0]), eleven_entry(2, wavs[1], "Stale text."))
    elif case["record"] == "local_starter":
        write_record(out, _local_starter_entry(1, wavs[0]), _local_starter_entry(2, wavs[1]))

    stdout = io.StringIO()
    stderr = io.StringIO()
    env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"), **case["env"]}
    code = run_align(
        plan,
        NoTerminal(),
        env,
        tmp_path / "no.env",
        out,
        _poisoned_transcriber,
        stderr,
        key_file_path=tmp_path / "keys.env",
        aligner=case["aligner"],
        local_aligner_factory=_poisoned_local_factory,
        dry_run=True,
        stdout=stdout,
    )

    assert code == 0, stderr.getvalue()
    assert stderr.getvalue() == ""
    assert not (out / "line_timings.json").exists()
    payload = json.loads(stdout.getvalue())
    assert payload == {
        "command": "align",
        "dry_run": True,
        "total_scenes": 2,
        "dir": str(out),
        **case["expected"],
    }


def test_p0_align_dry_run_redacts_both_process_and_resolved_secrets_from_notes(tmp_path, monkeypatch):
    # P0: key-leak security criterion — buffered resolve_env warnings in `notes` are redacted iteratively
    # across both process_env and resolve_env-resolved OPENROUTER_API_KEY values before JSON emission.
    process_secret = "or-process-secret-999"
    resolved_secret = "or-resolved-secret-777"
    mod = sys.modules["scenevoice.align.run_align"]
    assert hasattr(mod, "resolve_env")  # positive control

    def fake_resolve_env(process_env, dotenv_path, names, *, key_file=None, warn=None):
        if warn is not None:
            warn(f"warning echoing {process_secret} and {resolved_secret}")
        return {"OPENROUTER_API_KEY": resolved_secret}

    monkeypatch.setattr(mod, "resolve_env", fake_resolve_env)

    plan, out, _ = pack_dir(tmp_path, BODIES)
    stdout = io.StringIO()
    stderr = io.StringIO()
    code = run_align(
        plan,
        NoTerminal(),
        {"OPENROUTER_API_KEY": process_secret},
        tmp_path / "no.env",
        out,
        _poisoned_transcriber,
        stderr,
        key_file_path=tmp_path / "keys.env",
        dry_run=True,
        stdout=stdout,
    )

    assert code == 0, stderr.getvalue()
    assert stderr.getvalue() == ""
    raw_out = stdout.getvalue()
    assert process_secret not in raw_out
    assert resolved_secret not in raw_out
    payload = json.loads(raw_out)
    assert payload["notes"] == [
        "warning echoing [redacted] and [redacted]",
        "no synth_record.json, all scenes transcribed",
    ]


@pytest.mark.parametrize(
    "case",
    [
        # P0: strict exit-on-fail parity — missing hosted key when hosted_scenes non-empty
        {
            "id": "missing_hosted_key",
            "record": "none",
            "aligner": None,
            "starter_ready": False,
            "expected_kind": "missing_key",
            "expected_substring": "OPENROUTER_API_KEY",
        },
        # P0: paid call without confirm — bare align with mismatched ElevenLabs record stops
        {
            "id": "bare_align_record_mismatch",
            "record": "eleven_mismatch",
            "aligner": None,
            "starter_ready": False,
            "expected_kind": "invalid_input",
            "expected_substring": "alignment text differs from plan body",
        },
        # P0: strict exit-on-fail parity — explicit --aligner local when ASR model not ready -> kind="other"
        {
            "id": "unready_local_starter_explicit",
            "record": "none",
            "aligner": "local",
            "starter_ready": False,
            "expected_kind": "other",
            "expected_substring": "Local starter ASR model is not ready",
        },
        # P0: strict exit-on-fail parity — implicit local-http pack unready wraps _LOCAL_VOICE_NOT_READY with kind="other"
        {
            "id": "unready_local_http_implicit",
            "record": "local_http",
            "aligner": None,
            "starter_ready": False,
            "expected_kind": "other",
            "expected_substring": "This pack uses Local HTTP, so line markers are found on your computer, and ",
        },
    ],
    ids=lambda c: c["id"],
)
def test_p0_align_dry_run_failure_parity_exits_1_with_empty_stdout(tmp_path, monkeypatch, case):
    # P0: strict exit-on-fail parity — preflight failures under dry_run exit 1, emit FAIL on stderr
    # respecting --progress json `kind`, leave stdout empty, and never write line_timings.json.
    _poison_local_starter_server(monkeypatch)
    if case["aligner"] == "local":
        _patch_starter_probe(monkeypatch, installed=True, asr_ready=case["starter_ready"])

    plan, out, wavs = pack_dir(tmp_path, BODIES)
    if case["record"] == "eleven_mismatch":
        write_record(out, eleven_entry(1, wavs[0], BODIES[0]), eleven_entry(2, wavs[1], "Different text."))
    elif case["record"] == "local_http":
        write_record(out, local_http_entry(1, wavs[0]), local_http_entry(2, wavs[1]))

    stdout = io.StringIO()
    stderr = io.StringIO()
    code = run_align(
        plan,
        NoTerminal(),
        {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")},
        tmp_path / "no.env",
        out,
        _poisoned_transcriber,
        stderr,
        key_file_path=tmp_path / "keys.env",
        progress_mode="json",
        aligner=case["aligner"],
        local_aligner_factory=_poisoned_local_factory,
        dry_run=True,
        stdout=stdout,
    )

    assert code == 1
    assert stdout.getvalue() == ""
    assert not (out / "line_timings.json").exists()
    events = [json.loads(line) for line in stderr.getvalue().splitlines()]
    assert len(events) == 1
    assert events[0]["event"] == "fail"
    assert events[0]["kind"] == case["expected_kind"]
    assert case["expected_substring"] in events[0]["message"]
