"""Web backend tests for Deepgram TTS (WS72 slice B): catalog, keys, jobs/confirm, read_record, and child_env."""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
from pathlib import Path

import pytest
from detail_helper import passing
from job_runner_helper import wait_final
from keys_web_helper import call as call_keys_route
from keys_web_helper import routes_over
from post_job_helper import (
    BODIES,
    PLAN_JSON,
    SCRIPT,
    JobBed,
    confirm_for,
    synth_all,
    synth_scene,
)
from record_helper import sha_of, write_record

from scenevoice.synth import DEEPGRAM
from scenevoice.web import (
    JobContext,
    JobEvents,
    JobRunner,
    build_synth_argv,
    child_env,
    common_settings,
    post_job,
    read_record,
    register_keys_routes,
)
from scenevoice.web.cli_argv_prefix import cli_argv_prefix
from scenevoice.web.get_catalog import get_catalog
from scenevoice.web.request import Request


def test_p1_catalog_exposes_deepgram_schema_after_openrouter(tmp_path):
    # P1: GET /api/catalog exposes providers.deepgram right after openrouter with exact schema from ProviderSpec.
    env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"), "HOME": str(tmp_path)}
    response = get_catalog(env, tools_cache=None)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
    assert response.status == 200
    providers = json.loads(response.body)["providers"]
    provider_ids = list(providers)
    assert provider_ids.index("deepgram") == provider_ids.index("openrouter") + 1

    assert providers["deepgram"] == {
        "id": "deepgram",
        "models": ["deepgram-aura-2", "deepgram-flux"],
        "env_names": ["DEEPGRAM_API_KEY"],
        "voices": None,
        "accepts_custom_model": False,
        "accepts_instruction": False,
        "installed": None,
        "checking": False,
        "markup_by_model": {
            "deepgram-aura-2": {"native_pauses": False, "cues": [], "spans": []},
            "deepgram-flux": {"native_pauses": False, "cues": [], "spans": []},
        },
    }
    assert providers["deepgram"]["models"] == list(DEEPGRAM.models)


def test_security_key_leak_keys_api_deepgram_roundtrip_and_no_echo(stub_cli, tmp_path):
    # Named security criterion (key leak) + P1: GET/PUT/DELETE /api/keys saves and removes DEEPGRAM_API_KEY
    # with 0600 permissions, passes the value on stdin only, and never echoes key values in responses or errors.
    secret = "dg-secret-sentinel-777"
    key_file = tmp_path / "keys" / "keys.env"
    env = {**os.environ, "SCENEVOICE_KEYS_FILE": str(key_file)}
    routes = register_keys_routes(
        cwd=tmp_path,
        environ=env,
        ignored_environment=[],
        prefix=cli_argv_prefix(),
    )

    initial = call_keys_route(routes, "GET", "/api/keys")
    assert initial.status == 200
    assert json.loads(initial.body)["keys"]["DEEPGRAM_API_KEY"] == {"saved": False}

    saved = call_keys_route(routes, "PUT", "/api/keys/DEEPGRAM_API_KEY", {"value": secret})
    assert saved.status == 200
    assert json.loads(saved.body)["keys"]["DEEPGRAM_API_KEY"] == {"saved": True}
    assert secret.encode("utf-8") not in saved.body
    if sys.platform != "win32":
        assert stat.S_IMODE(key_file.stat().st_mode) == 0o600

    after_put = call_keys_route(routes, "GET", "/api/keys")
    assert after_put.status == 200
    assert json.loads(after_put.body)["keys"]["DEEPGRAM_API_KEY"] == {"saved": True}
    assert secret.encode("utf-8") not in after_put.body

    deleted = call_keys_route(routes, "DELETE", "/api/keys/DEEPGRAM_API_KEY")
    assert deleted.status == 200
    assert json.loads(deleted.body)["keys"]["DEEPGRAM_API_KEY"] == {"saved": False}
    assert secret.encode("utf-8") not in deleted.body

    # Error payload redaction & stdin-only transport: a FAIL message echoing the submitted secret is replaced.
    stub = stub_cli(exit_code=1, stderr_lines=[f"scenevoice keys: FAIL rejected {secret} in value"])
    stub_routes = routes_over(stub, tmp_path)
    failed = call_keys_route(stub_routes, "PUT", "/api/keys/DEEPGRAM_API_KEY", {"value": secret})
    assert failed.status == 400
    assert json.loads(failed.body)["error"] == {"kind": "bad_request", "message": "The key could not be saved."}
    assert secret.encode("utf-8") not in failed.body
    calls = stub.calls()
    assert len(calls) == 1
    assert calls[0]["argv"] == ["keys", "set", "DEEPGRAM_API_KEY"]
    assert calls[0]["stdin"] == secret.encode("utf-8")
    assert secret not in json.dumps(calls[0]["argv"])


@pytest.mark.parametrize(
    ("model", "voice"),
    [
        pytest.param("deepgram-aura-2", "aura-2-thalia-en", id="aura-2"),
        pytest.param("deepgram-flux", "flux-en", id="flux"),
    ],
)
def test_p1_post_job_accepts_deepgram_models_with_equals_argv(stub_cli, tmp_path, model, voice):
    # P1: POST /api/projects/{id}/jobs accepts deepgram-aura-2 and deepgram-flux with valid confirmation
    # and passes --model= and --voice= in equals form via build_synth_argv.
    bed = JobBed(stub_cli(stdout=PLAN_JSON), tmp_path)
    bed.save_script()
    body = synth_all(
        model=model,
        voice=voice,
        confirm=confirm_for(SCRIPT, model=model),
    )

    response, parsed = bed.post(body)
    assert response.status == 202
    assert parsed["job"]["kind"] == "synth"
    assert wait_final(bed.runner).state == "done"

    argv = bed.children()[-1]["argv"]
    assert argv == build_synth_argv(
        Path(argv[1]),
        bed.project,
        voice=voice,
        model=model,
        instruction=None,
        scene=None,
    )
    assert f"--model={model}" in argv
    assert f"--voice={voice}" in argv
    assert not any(arg.startswith("--instruction=") for arg in argv)


@pytest.mark.parametrize(
    ("kind", "model", "bad_confirm", "expected_status", "expected_kind"),
    [
        pytest.param("synth", "deepgram-aura-2", None, 400, "bad_request", id="missing-confirm"),
        pytest.param(
            "synth",
            "deepgram-flux",
            {"scenes": 2, "model": "deepgram-flux"},
            400,
            "bad_request",
            id="malformed-confirm",
        ),
        pytest.param(
            "synth",
            "deepgram-aura-2",
            {**confirm_for(SCRIPT, model="deepgram-flux")},
            409,
            "changed",
            id="mismatched-model",
        ),
        pytest.param(
            "synth",
            "deepgram-flux",
            {**confirm_for(SCRIPT, model="deepgram-flux"), "scenes": 99},
            409,
            "changed",
            id="mismatched-scenes",
        ),
        pytest.param(
            "synth",
            "deepgram-aura-2",
            {**confirm_for(SCRIPT, model="deepgram-aura-2"), "revision": "0" * 64},
            409,
            "changed",
            id="stale-revision",
        ),
        pytest.param(
            "synth-scene",
            "deepgram-aura-2",
            {**confirm_for(SCRIPT, bodies=[BODIES[1]], model="deepgram-flux")},
            409,
            "changed",
            id="synth-scene-mismatched-model",
        ),
    ],
)
def test_paid_call_without_confirm_deepgram_synth_and_synth_scene_refused(
    stub_cli, tmp_path, kind, model, bad_confirm, expected_status, expected_kind
):
    # Paid call without confirm (P0 named security criterion): Deepgram synth and synth-scene jobs are refused
    # with 400 bad_request (missing/malformed confirm) or 409 changed (stale/mismatched confirm) and start no child.
    bed = JobBed(stub_cli(stdout=PLAN_JSON), tmp_path)
    bed.save_script()
    if kind == "synth-scene":
        audio_dir = bed.project / "audio"
        audio_dir.mkdir()
        wav = b"wav-two"
        (audio_dir / "scene_002.wav").write_bytes(wav)
        write_record(
            bed.project,
            {
                "ordinal": 2,
                "sha256": sha_of(wav),
                "voice": "aura-2-thalia-en",
                "model": model,
                "instruction": None,
                "alignment": None,
            },
        )
        body = synth_scene(2, confirm=bad_confirm)
    else:
        body = synth_all(model=model, voice="aura-2-thalia-en" if model == "deepgram-aura-2" else "flux-en")
        if bad_confirm is None:
            body.pop("confirm", None)
        else:
            body["confirm"] = bad_confirm

    status, err_kind, _ = bed.error(body)
    assert (status, err_kind) == (expected_status, expected_kind)
    assert bed.children() == []


def _run_real_synth_job(tmp_path: Path, key_file_text: str, body: dict[str, object]) -> tuple[Path, str, dict[str, object]]:
    key_file = tmp_path / "keys.env"
    key_file.write_text(key_file_text, encoding="utf-8")
    workspace = tmp_path / "ws"
    project = workspace / "p"
    project.mkdir(parents=True)
    (project / "script.md").write_bytes(SCRIPT)
    launch_dir = tmp_path / "launch"
    launch_dir.mkdir(parents=True)

    env = child_env(os.environ)
    env["SCENEVOICE_KEYS_FILE"] = str(key_file)
    runner = JobRunner(cwd=tmp_path, env=env, prefix=cli_argv_prefix())
    events = JobEvents()
    try:
        ctx = JobContext(
            lambda: workspace,
            passing(BODIES),
            key_file,
            launch_dir,
            threading.Lock(),
            threading.Lock(),
            runner,
            events,
        )
        resp = post_job(ctx, "p")(Request("POST", "/api/projects/p/jobs", json_body=body))
        assert resp.status == 202
        final = wait_final(runner)
        lookup = runner.lookup(final.run)
        assert lookup is not None and lookup.failure is not None
        return project, final.state, lookup.failure
    finally:
        runner.shutdown()


def test_p1_deepgram_job_with_instruction_writes_no_audio_when_cli_fails(tmp_path):
    # P1: Web routes stay thin (docs/architecture.md:26); a Deepgram job submitted with instruction
    # fails in the spawned CLI child and writes no audio files.
    model = "deepgram-aura-2"
    body = synth_all(
        model=model,
        voice="aura-2-thalia-en",
        instruction="Warm narrator",
        confirm=confirm_for(SCRIPT, model=model),
    )
    project, state, _failure = _run_real_synth_job(tmp_path, "DEEPGRAM_API_KEY=dg-unused-preflight\n", body)
    assert state == "failed"
    audio_dir = project / "audio"
    assert not audio_dir.exists() or list(audio_dir.iterdir()) == []


def test_security_key_leak_child_env_strips_deepgram_and_missing_key_never_leaks_other_key(tmp_path):
    # Named security criterion (key leak) + P1: child_env strips DEEPGRAM_API_KEY (including case-insensitive
    # variants) so keyless/local providers never receive it, and a missing DEEPGRAM_API_KEY surfaces
    # failure kind "missing_key" without leaking another saved key.
    sentinel = "sk-or-secret-sentinel-888"
    original = {
        "DEEPGRAM_API_KEY": "dg-env-leak-upper",
        "deepgram_api_key": "dg-env-leak-lower",
        "Deepgram_Api_Key": "dg-env-leak-mixed",
        "OPENROUTER_API_KEY": sentinel,
        "PATH": "/usr/bin",
    }
    stripped = child_env(original)
    assert "DEEPGRAM_API_KEY" not in stripped
    assert "deepgram_api_key" not in stripped
    assert "Deepgram_Api_Key" not in stripped
    assert "OPENROUTER_API_KEY" not in stripped
    assert stripped["PATH"] == "/usr/bin"
    assert "DEEPGRAM_API_KEY" in original  # input mapping is not mutated

    model = "deepgram-aura-2"
    body = synth_all(model=model, voice="aura-2-thalia-en", confirm=confirm_for(SCRIPT, model=model))
    _project, state, failure = _run_real_synth_job(tmp_path, f"OPENROUTER_API_KEY={sentinel}\n", body)
    assert state == "failed"
    assert failure["kind"] == "missing_key"
    assert sentinel not in str(failure.get("message", ""))


@pytest.mark.parametrize(
    ("model", "voice"),
    [
        pytest.param("deepgram-aura-2", "aura-2-thalia-en", id="aura-2"),
        pytest.param("deepgram-flux", "flux-en", id="flux"),
    ],
)
def test_p1_read_record_and_common_settings_support_deepgram_models(tmp_path, model, voice):
    # P1: read_record and common_settings accept 6-field synth_record.json for deepgram-aura-2 and deepgram-flux.
    wav = b"wav-bytes"
    write_record(
        tmp_path,
        {
            "ordinal": 1,
            "sha256": sha_of(wav),
            "voice": voice,
            "model": model,
            "instruction": None,
            "alignment": None,
        },
    )
    got = read_record(tmp_path, None)
    assert got.state == "ok"
    assert len(got.items) == 1
    assert got.items[0].model == model
    assert got.items[0].voice == voice
    assert got.items[0].instruction is None
    assert common_settings(got.items) == {
        "voice": voice,
        "model": model,
        "instruction": None,
    }
